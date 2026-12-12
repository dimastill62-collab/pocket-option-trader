import os
import json
import urllib.parse
import urllib.request
import time
import threading
from datetime import datetime, timezone
from flask import Flask, jsonify, render_template, request, Response

app = Flask(__name__)

# Read-only Pocket Option OTC feed via OTCFeed. Only intervals actually supplied by this provider are enabled.
OTC_TF = {"3s":3,"5s":5,"10s":10,"15s":15,"30s":30,"1m":60,"2m":120,"3m":180,"5m":300,"10m":600,"15m":900,"30m":1800,"1h":3600}
OTCFEED_TF = {"1m":"1m"}
PO_CACHE = {}
PO_CACHE_LOCK = threading.Lock()
PO_MARKETS_CACHE = {"expires": 0, "symbols": []}
OTCFEED_BASE = "https://otcfeed.com"

def _otcfeed_get(path, params=None):
    query = urllib.parse.urlencode(params or {})
    url = OTCFEED_BASE + path + (("?" + query) if query else "")
    req = urllib.request.Request(url, headers={"Accept":"application/json","User-Agent":"PocketOptionAI/1.0"})
    with urllib.request.urlopen(req, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("ok") is False:
        raise ValueError(str(payload.get("error", "OTCFeed returned an invalid response"))[:250] if isinstance(payload, dict) else "Invalid OTCFeed response")
    return payload

def otc_markets(force=False):
    now = time.time()
    with PO_CACHE_LOCK:
        if not force and PO_MARKETS_CACHE["expires"] > now:
            return PO_MARKETS_CACHE["symbols"]
    payload = _otcfeed_get("/v1/symbols")
    symbols = []
    for item in payload.get("symbols", []):
        if not isinstance(item, dict):
            continue
        broker = str(item.get("broker") or "").lower().replace("_", "")
        symbol = str(item.get("symbol") or "").strip()
        # OTCFeed uses a po. prefix to distinguish Pocket Option quotes from Quotex.
        if broker not in ("pocketoption", "pocket-option") and not symbol.lower().startswith("po."):
            continue
        # The catalog also contains regular (non-OTC) Pocket Option instruments.
        # This terminal is explicitly OTC-only, so require the OTC suffix.
        if not symbol or not symbol.lower().endswith("_otc"):
            continue
        raw_payout = item.get("payout")
        if isinstance(raw_payout, dict):
            raw_payout = next((raw_payout.get(k) for k in ("value", "percentage", "percent", "payout", "rate") if raw_payout.get(k) is not None), None)
        elif isinstance(raw_payout, (list, tuple)):
            raw_payout = None
        if isinstance(raw_payout, (int, float)):
            payout = raw_payout
        elif isinstance(raw_payout, str):
            try:
                payout = float(raw_payout.replace("%", "").strip())
            except ValueError:
                payout = None
        else:
            payout = None
        symbols.append({
            "symbol": symbol,
            "name": str(item.get("name") or symbol),
            "open": bool(item.get("active", item.get("live", True))),
            "payout": payout,
            "assetType": "OTC"
        })
    symbols.sort(key=lambda x: (x["name"].casefold(), x["symbol"].casefold()))
    if not symbols:
        raise ValueError("OTCFeed не вернул инструменты Pocket Option OTC. Проверьте доступность каталога.")
    with PO_CACHE_LOCK:
        PO_MARKETS_CACHE.update({"expires": now + 300, "symbols": symbols})
    return symbols

def otc_candles(symbol, interval="1m", limit=500):
    if interval not in OTC_TF or OTC_TF[interval] < 60:
        raise ValueError("Для секундных интервалов используйте живой поток OTCFeed.")
    if not symbol or len(symbol) > 100:
        raise ValueError("Выберите OTC-инструмент из списка.")
    available = {x["symbol"] for x in otc_markets()}
    if symbol not in available:
        raise ValueError("Инструмент не найден в каталоге Pocket Option OTC. Обновите список.")
    key = (symbol, interval, min(max(int(limit), 60), 500))
    now = time.time()
    with PO_CACHE_LOCK:
        cached = PO_CACHE.get(key)
        if cached and cached[0] > now:
            return cached[1]
    try:
        # Build every minute-and-higher interval from the same real Pocket Option OTC 1m feed.
        payload = _otcfeed_get("/v1/candles", {"symbol":symbol, "tf":"1m", "limit":5000})
        minute_rows = []
        for candle in payload.get("candles", []):
            if not isinstance(candle, dict) or candle.get("complete") is False:
                continue
            stamp = int(float(candle["time"]))
            minute_rows.append({
                "stamp":stamp,
                "time":datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                "open":float(candle["open"]), "high":float(candle["high"]),
                "low":float(candle["low"]), "close":float(candle["close"]),
                "volume":float(candle.get("volume") or 0)
            })
        minute_rows.sort(key=lambda x:x["stamp"])
        seconds = OTC_TF[interval]
        if seconds == 60:
            rows = [{k:v for k,v in x.items() if k != "stamp"} for x in minute_rows[-key[2]:]]
        else:
            buckets = {}
            for x in minute_rows:
                bucket = (x["stamp"] // seconds) * seconds
                b = buckets.setdefault(bucket, {"stamp":bucket,"time":datetime.fromtimestamp(bucket, timezone.utc).isoformat(),"open":x["open"],"high":x["high"],"low":x["low"],"close":x["close"],"volume":0,"count":0,"last":None})
                if b["last"] is not None and x["stamp"] != b["last"] + 60:
                    b["count"] = -100000
                b["high"] = max(b["high"],x["high"]); b["low"] = min(b["low"],x["low"])
                b["close"] = x["close"]; b["volume"] += x["volume"]; b["count"] += 1; b["last"] = x["stamp"]
            expected = seconds // 60
            rows = []
            for b in buckets.values():
                if b["count"] == expected:
                    rows.append({k:b[k] for k in ("time","open","high","low","close","volume")})
            rows.sort(key=lambda x:x["time"])
            rows = rows[-key[2]:]
    except Exception as exc:
        raise ValueError("Не удалось получить реальные свечи Pocket Option OTC через OTCFeed: " + str(exc)[:300])
    if len(rows) < 60:
        raise ValueError(f"OTCFeed вернул только {len(rows)} завершённых свечей нужного интервала ({len(rows)}). Для анализа нужно минимум 60.")
    with PO_CACHE_LOCK:
        PO_CACHE[key] = (now + 5, rows)
    return rows

@app.get("/api/live-stream")
def api_live_stream():
    symbol=request.args.get("symbol","")
    available={x["symbol"] for x in otc_markets()}
    if symbol not in available:
        return jsonify({"error":"Инструмент не найден в каталоге Pocket Option OTC."}),400
    url=OTCFEED_BASE+"/v1/stream?"+urllib.parse.urlencode({"symbol":symbol})
    def generate():
        try:
            req=urllib.request.Request(url,headers={"Accept":"text/event-stream","Cache-Control":"no-cache","User-Agent":"PocketOptionAI/1.0"})
            with urllib.request.urlopen(req,timeout=75) as upstream:
                while True:
                    line=upstream.readline()
                    if not line:
                        break
                    yield line
        except Exception:
            yield b"event: feed_error\\ndata: {" + b'"error":"OTCFeed stream disconnected"' + b"}\\n\\n"
    return Response(generate(),mimetype="text/event-stream",headers={"Cache-Control":"no-cache","X-Accel-Buffering":"no"})

@app.post("/api/analyze-stream-bars")
def api_analyze_stream_bars():
    body=request.get_json(silent=True) or {}
    symbol=str(body.get("symbol") or "")
    interval=str(body.get("interval") or "")
    if symbol not in {x["symbol"] for x in otc_markets()}:
        return jsonify({"error":"Инструмент не найден в каталоге Pocket Option OTC."}),400
    if interval not in OTC_TF or OTC_TF[interval] >= 60:
        return jsonify({"error":"Неверный секундный таймфрейм."}),400
    source=body.get("candles")
    if not isinstance(source,list) or len(source)<60:
        return jsonify({"error":"Для расчёта накопите минимум 60 завершённых свечей этого интервала."}),400
    try:
        rows=[]
        for x in source[-500:]:
            rows.append({"time":datetime.fromtimestamp(float(x["time"]),timezone.utc).isoformat(),"open":float(x["open"]),"high":float(x["high"]),"low":float(x["low"]),"close":float(x["close"]),"volume":0.0})
        d=indicator_rows(rows)
        if len(d)<3:
            raise ValueError("Недостаточно данных для индикаторов.")
        result=signal_for(d,len(d)-1)
        result.update({"symbol":symbol,"interval":interval,"candles":rows[-100:],"dataSource":"Pocket Option OTC • OTCFeed live sampled stream","marketSource":"otc","payout":None})
        return jsonify(result)
    except Exception as exc:
        return jsonify({"error":"Не удалось рассчитать секундный сигнал: "+str(exc)[:250]}),400

def ema(values, period):
    out=[]
    alpha=2/(period+1)
    current=None
    for v in values:
        current=v if current is None else alpha*v+(1-alpha)*current
        out.append(current)
    return out

def wilder(values, period):
    out=[None]*len(values)
    if len(values)<period:
        return out
    current=sum(values[:period])/period
    out[period-1]=current
    for i in range(period,len(values)):
        current=(current*(period-1)+values[i])/period
        out[i]=current
    return out

def indicator_rows(rows):
    closes=[r["close"] for r in rows]
    e9,e21,e50=ema(closes,9),ema(closes,21),ema(closes,50)
    e12,e26=ema(closes,12),ema(closes,26)
    macd=[a-b for a,b in zip(e12,e26)]
    macd_signal=ema(macd,9)
    gains=[]; losses=[]; trs=[]; plus_dm=[]; minus_dm=[]
    for i,r in enumerate(rows):
        if i==0:
            gains.append(0.0); losses.append(0.0); trs.append(r["high"]-r["low"]); plus_dm.append(0.0); minus_dm.append(0.0)
            continue
        change=closes[i]-closes[i-1]
        gains.append(max(change,0.0)); losses.append(max(-change,0.0))
        prev=closes[i-1]
        trs.append(max(r["high"]-r["low"],abs(r["high"]-prev),abs(r["low"]-prev)))
        up=r["high"]-rows[i-1]["high"]; down=rows[i-1]["low"]-r["low"]
        plus_dm.append(up if up>down and up>0 else 0.0)
        minus_dm.append(down if down>up and down>0 else 0.0)
    avg_gain=wilder(gains,14); avg_loss=wilder(losses,14); atr=wilder(trs,14)
    avg_plus=wilder(plus_dm,14); avg_minus=wilder(minus_dm,14)
    rsi=[None]*len(rows); pdi=[None]*len(rows); mdi=[None]*len(rows); dx=[None]*len(rows)
    for i in range(len(rows)):
        if avg_gain[i] is not None and avg_loss[i] is not None:
            if avg_loss[i]==0 and avg_gain[i]==0:
                rsi[i]=50.0
            elif avg_loss[i]==0:
                rsi[i]=100.0
            else:
                rs=avg_gain[i]/avg_loss[i]
                rsi[i]=100-(100/(1+rs))
        if atr[i] not in (None,0) and avg_plus[i] is not None and avg_minus[i] is not None:
            pdi[i]=100*avg_plus[i]/atr[i]; mdi[i]=100*avg_minus[i]/atr[i]
            denom=pdi[i]+mdi[i]
            if denom:
                dx[i]=100*abs(pdi[i]-mdi[i])/denom
    adx=[None]*len(rows)
    valid_dx=[(i,v) for i,v in enumerate(dx) if v is not None]
    if len(valid_dx)>=14:
        seed_at=valid_dx[13][0]
        current=sum(v for _,v in valid_dx[:14])/14
        adx[seed_at]=current
        for i,v in valid_dx[14:]:
            current=(current*13+v)/14
            adx[i]=current
    result=[]
    for i,r in enumerate(rows):
        if None in (rsi[i],atr[i],adx[i],pdi[i],mdi[i]):
            continue
        result.append({**r,"ema9":e9[i],"ema21":e21[i],"ema50":e50[i],"rsi":rsi[i],"macd":macd[i],"macd_signal":macd_signal[i],"atr":atr[i],"adx":adx[i]})
    return result

# Conservative entry profile: fewer trades, stricter confirmations.
# These thresholds are a hypothesis to test, not a promise of 85% accuracy.
STRICT_SIGNAL_CONFIG = {"min_score":5, "min_adx":25, "min_body_atr":0.12, "max_ema_distance_atr":0.8}
MIN_VALIDATION_TRADES = 30
TARGET_WIN_RATE = 85.0

def signal_for(d, i):
    x=d[i]; prev=d[i-1]
    cfg=STRICT_SIGNAL_CONFIG
    score=0; reasons=[]
    if x["ema9"]>x["ema21"]>x["ema50"]:
        score+=2; reasons.append("EMA 9/21/50: восходящее выравнивание")
    elif x["ema9"]<x["ema21"]<x["ema50"]:
        score-=2; reasons.append("EMA 9/21/50: нисходящее выравнивание")
    else:
        reasons.append("EMA: нет полного трендового выравнивания")
    if 52<=x["rsi"]<=68 and x["rsi"]>=prev["rsi"]:
        score+=1; reasons.append("RSI подтверждает покупателей")
    elif 32<=x["rsi"]<=48 and x["rsi"]<=prev["rsi"]:
        score-=1; reasons.append("RSI подтверждает продавцов")
    else:
        reasons.append("RSI не подтверждает направление")
    hist=x["macd"]-x["macd_signal"]; prev_hist=prev["macd"]-prev["macd_signal"]
    if hist>0 and hist>prev_hist:
        score+=1; reasons.append("MACD: бычий импульс усиливается")
    elif hist<0 and hist<prev_hist:
        score-=1; reasons.append("MACD: медвежий импульс усиливается")
    else:
        reasons.append("MACD: импульс смешанный")
    trend_ok=x["adx"]>=cfg["min_adx"]
    reasons.append(f"ADX {x['adx']:.1f}: "+("строгий фильтр тренда пройден" if trend_ok else f"нужен ADX ≥ {cfg['min_adx']}"))
    body=x["close"]-x["open"]
    body_ok=abs(body)>=max(x["atr"]*cfg["min_body_atr"],1e-12)
    if body_ok and body>0:
        score+=1; reasons.append("Закрытая свеча бычья")
    elif body_ok and body<0:
        score-=1; reasons.append("Закрытая свеча медвежья")
    else:
        reasons.append("Тело свечи меньше строгого порога")
    distance=abs(x["close"]-x["ema9"])/max(x["atr"],1e-12)
    chase_ok=distance<=cfg["max_ema_distance_atr"]
    reasons.append("Цена близко к EMA" if chase_ok else "Цена слишком далеко от EMA — пропуск")
    side="BUY" if score>=cfg["min_score"] and trend_ok and body_ok and chase_ok else "SELL" if score<=-cfg["min_score"] and trend_ok and body_ok and chase_ok else "HOLD"
    # This is a rule-strength indicator, not a statistical probability of winning.
    confidence=min(95,round(50+abs(score)*5+(5 if trend_ok else 0)+(5 if body_ok else 0))) if side!="HOLD" else min(65,round(40+abs(score)*4))
    return {"signal":side,"score":score,"maxScore":5,"confidence":confidence,"price":x["close"],"rsi":round(x["rsi"],2),"adx":round(x["adx"],2),"ema9":x["ema9"],"ema21":x["ema21"],"ema50":x["ema50"],"macd":x["macd"],"macdSignal":x["macd_signal"],"atr":x["atr"],"reasons":reasons,"candleTime":x["time"],"expiryHint":"Следующая закрытая свеча выбранного интервала","strategy":"strict_85_target_not_guaranteed"}

@app.get("/")
def home():
    return render_template("index.html")

@app.get("/favicon.ico")
def favicon():
    return Response(status=204)

@app.get("/api/health")
def health():
    return jsonify({"status":"ok","service":"Pocket Option OTC AI","provider":"OTCFeed • Pocket Option OTC","time":datetime.now(timezone.utc).isoformat()})

@app.get("/api/markets")
@app.get("/api/otc/markets")
def api_otc_markets():
    try:
        symbols=otc_markets(force=request.args.get("refresh")=="1")
        return jsonify({"symbols":symbols,"count":len(symbols),"provider":"OTCFeed public evaluation access","venue":"Pocket Option OTC"})
    except Exception as e:
        return jsonify({"error":"Не удалось загрузить список Pocket Option OTC через OTCFeed: "+str(e)[:350]}),503

@app.get("/api/analyze")
def api_analyze():
    symbol=request.args.get("symbol","")
    interval=request.args.get("interval","1m")
    if interval not in OTC_TF or OTC_TF[interval] < 60:
        return jsonify({"error":"Секундные интервалы анализируются по живому потоку OTCFeed."}),400
    try:
        raw=otc_candles(symbol,interval,limit=500)
        d=indicator_rows(raw)
        if len(d)<3:
            raise ValueError("Недостаточно закрытых свечей для расчёта индикаторов.")
        result=signal_for(d,len(d)-1)
        result.update({"symbol":symbol,"interval":interval,"candles":raw[-100:],"dataSource":"Pocket Option OTC • OTCFeed","marketSource":"otc","targetWinRate":TARGET_WIN_RATE,"minValidationTrades":MIN_VALIDATION_TRADES})
        market=next((x for x in otc_markets() if x["symbol"]==symbol),None)
        result["payout"]=market.get("payout") if market else None
        return jsonify(result)
    except Exception as e:
        return jsonify({"error":str(e)}),400

@app.get("/api/backtest")
def backtest():
    symbol=request.args.get("symbol","")
    interval=request.args.get("interval","1m")
    if interval not in OTC_TF or OTC_TF[interval] < 60:
        return jsonify({"error":"OTCFeed исторический бэктест поддерживает интервалы от 1 минуты."}),400
    try:
        raw=otc_candles(symbol,interval,limit=500)
        d=indicator_rows(raw)
        wins=losses=draws=0; trades=[]
        start_index=max(2,int(len(d)*0.70))
        test_bars=max(0,len(d)-start_index-1)
        for i in range(start_index,len(d)-1):
            signal=signal_for(d,i)
            if signal["signal"]=="HOLD":
                continue
            move=d[i+1]["close"]-d[i]["close"]
            outcome="WIN" if (move>0 if signal["signal"]=="BUY" else move<0) else "LOSS" if move!=0 else "DRAW"
            if outcome=="WIN": wins+=1
            elif outcome=="LOSS": losses+=1
            else: draws+=1
            trades.append({"time":d[i+1]["time"],"side":signal["signal"],"outcome":outcome})
        resolved=wins+losses
        win_rate=round(wins/resolved*100,1) if resolved else None
        market=next((x for x in otc_markets() if x["symbol"]==symbol),None)
        payout=market.get("payout") if market else None
        payout_number=float(payout) if isinstance(payout,(int,float)) else None
        break_even=round(100/(1+payout_number/100),1) if payout_number and payout_number>0 else None
        enough=len(trades)>=MIN_VALIDATION_TRADES
        validated=bool(enough and win_rate is not None and win_rate>=TARGET_WIN_RATE and break_even is not None and win_rate>break_even)
        return jsonify({"symbol":symbol,"interval":interval,"marketSource":"otc","strategy":"strict_85_target_not_guaranteed","testSplit":"Последние 30% истории (хронологически)","testBars":test_bars,"trades":len(trades),"coverage":round(len(trades)/test_bars*100,1) if test_bars else 0,"wins":wins,"losses":losses,"draws":draws,"winRate":win_rate,"targetWinRate":TARGET_WIN_RATE,"minimumValidationTrades":MIN_VALIDATION_TRADES,"validationStatus":"VALIDATED_85_PLUS" if validated else "NOT_VALIDATED","payout":payout,"breakEvenWinRate":break_even,"positivePayoutEdge":bool(win_rate is not None and break_even is not None and win_rate>break_even),"method":"Строгий профиль: EMA 9/21/50, RSI, MACD, ADX ≥25, тело свечи ≥0.12 ATR, расстояние до EMA9 ≤0.8 ATR, score ±5/5. Последние 30% истории — хронологическая проверка на следующей закрытой свече. Для статуса 85%+ нужны не менее 30 разрешённых сделок и доступная выплата. Результат прошлой истории не гарантирует будущие исходы; реальные задержки и котировки брокера могут отличаться.","recent":trades[-30:]})
    except Exception as e:
        return jsonify({"error":str(e)}),400

@app.get("/")
def home():
    return render_template("index.html")

@app.get("/favicon.ico")
def favicon():
    return Response(status=204)

@app.get("/api/health")
def health():
    return jsonify({"status":"ok","service":"Pocket Option OTC AI","provider":"OTCFeed • Pocket Option OTC","time":datetime.now(timezone.utc).isoformat()})

@app.get("/api/markets")
@app.get("/api/otc/markets")
def api_otc_markets():
    try:
        symbols=otc_markets(force=request.args.get("refresh")=="1")
        return jsonify({"symbols":symbols,"count":len(symbols),"provider":"OTCFeed public evaluation access","venue":"Pocket Option OTC"})
    except Exception as e:
        return jsonify({"error":"Не удалось загрузить список Pocket Option OTC через OTCFeed: "+str(e)[:350]}),503

@app.get("/api/analyze")
def api_analyze():
    symbol=request.args.get("symbol","")
    interval=request.args.get("interval","1m")
    if interval not in OTC_TF or OTC_TF[interval] < 60:
        return jsonify({"error":"Секундные интервалы анализируются по живому потоку OTCFeed."}),400
    try:
        raw=otc_candles(symbol,interval,limit=500)
        d=indicator_rows(raw)
        if len(d)<3:
            raise ValueError("Недостаточно закрытых свечей для расчёта индикаторов.")
        result=signal_for(d,len(d)-1)
        result.update({"symbol":symbol,"interval":interval,"candles":raw[-100:],"dataSource":"Pocket Option OTC • OTCFeed","marketSource":"otc"})
        market=next((x for x in otc_markets() if x["symbol"]==symbol),None)
        result["payout"]=market.get("payout") if market else None
        return jsonify(result)
    except Exception as e:
        return jsonify({"error":str(e)}),400

@app.get("/api/backtest")
def backtest():
    symbol=request.args.get("symbol","")
    interval=request.args.get("interval","1m")
    if interval not in OTC_TF:
        return jsonify({"error":"OTCFeed поддерживает 1m, 5m, 15m, 30m и 1h."}),400
    try:
        raw=otc_candles(symbol,interval,limit=500)
        d=indicator_rows(raw)
        wins=losses=draws=0; trades=[]
        # Chronological holdout: evaluate only the final 30% of usable candles.
        # Indicator values are calculated causally; no future candles enter a signal.
        start_index=max(2, int(len(d)*0.70))
        test_bars=max(0, len(d)-start_index-1)
        for i in range(start_index,len(d)-1):
            signal=signal_for(d,i)
            if signal["signal"]=="HOLD":
                continue
            move=d[i+1]["close"]-d[i]["close"]
            outcome="WIN" if (move>0 if signal["signal"]=="BUY" else move<0) else "LOSS" if move!=0 else "DRAW"
            if outcome=="WIN": wins+=1
            elif outcome=="LOSS": losses+=1
            else: draws+=1
            trades.append({"time":d[i+1]["time"],"side":signal["signal"],"outcome":outcome})
        total=wins+losses
        return jsonify({"symbol":symbol,"interval":interval,"marketSource":"otc","testSplit":"Последние 30% истории (хронологически)","testBars":test_bars,"trades":len(trades),"coverage":round(len(trades)/test_bars*100,1) if test_bars else 0,"wins":wins,"losses":losses,"draws":draws,"winRate":round(wins/total*100,1) if total else None,"method":"Честный хронологический holdout: последние 30% пригодных свечей, сигнал оценивается по следующей закрытой свече. EMA 9/21/50, RSI, MACD, ADX ≥20, подтверждение тела свечи и ограничение удаления от EMA. Выплаты и проскальзывание не учитываются; малое число сделок не доказывает точность.","recent":trades[-30:]})
    except Exception as e:
        return jsonify({"error":str(e)}),400

if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT",10000)))
