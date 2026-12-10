import os
import asyncio
import time
import threading
from datetime import datetime, timezone
from flask import Flask, jsonify, render_template, request, Response

app = Flask(__name__)

# Pocket Option OTC only. No Binance, Yahoo Finance, or paid data vendor.
OTC_TF = {"1m": 60, "5m": 300}
PO_CACHE = {}
PO_CACHE_LOCK = threading.Lock()
PO_MARKETS_CACHE = {"expires": 0, "symbols": []}

def _po_run(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    raise RuntimeError("Внутренняя ошибка event loop.")

async def _po_markets_async():
    from BinaryOptionsToolsV2 import PocketOptionAsync
    async with await PocketOptionAsync.try_demo() as client:
        assets = await client.active_assets()
    result = []
    for item in assets:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol") or item.get("asset") or "").strip()
        is_otc = bool(item.get("is_otc")) or symbol.lower().endswith("_otc")
        if not is_otc or not symbol:
            continue
        result.append({
            "symbol": symbol,
            "name": str(item.get("name") or symbol),
            "open": bool(item.get("is_active", item.get("is_available", True))),
            "payout": item.get("payout"),
            "assetType": item.get("asset_type") or "OTC"
        })
    # Keep every OTC item returned by Pocket Option, including currently closed ones.
    result.sort(key=lambda x: (x["name"].casefold(), x["symbol"].casefold()))
    return result

async def _po_candles_async(symbol, period, count):
    from BinaryOptionsToolsV2 import PocketOptionAsync
    async with await PocketOptionAsync.try_demo() as client:
        return await client.candles(symbol, period, count=count)

def otc_markets(force=False):
    now = time.time()
    with PO_CACHE_LOCK:
        if not force and PO_MARKETS_CACHE["expires"] > now:
            return PO_MARKETS_CACHE["symbols"]
    symbols = _po_run(_po_markets_async())
    with PO_CACHE_LOCK:
        PO_MARKETS_CACHE.update({"expires": now + 300, "symbols": symbols})
    return symbols

def otc_candles(symbol, interval="1m", limit=500):
    if interval not in OTC_TF:
        raise ValueError("Доступны таймфреймы 1 минута и 5 минут.")
    if not symbol or len(symbol) > 100:
        raise ValueError("Выберите OTC-инструмент из списка Pocket Option.")
    available = {x["symbol"] for x in otc_markets()}
    if symbol not in available:
        raise ValueError("Этот инструмент не найден в актуальном списке OTC Pocket Option. Обновите список активов.")
    key = (symbol, interval, min(max(int(limit), 60), 500))
    now = time.time()
    with PO_CACHE_LOCK:
        cached = PO_CACHE.get(key)
        if cached and cached[0] > now:
            return cached[1]
    try:
        candles_data = _po_run(_po_candles_async(symbol, OTC_TF[interval], key[2]))
        rows = []
        for candle in candles_data:
            stamp = candle.get("time", candle.get("timestamp"))
            if stamp is None:
                continue
            if hasattr(stamp, "timestamp"):
                stamp = stamp.timestamp()
            elif isinstance(stamp, str):
                try:
                    stamp = float(stamp)
                except ValueError:
                    parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=timezone.utc)
                    stamp = parsed.timestamp()
            stamp = float(stamp)
            if stamp > 10_000_000_000:
                stamp /= 1000
            rows.append({
                "time": datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                "open": float(candle["open"]),
                "high": float(candle["high"]),
                "low": float(candle["low"]),
                "close": float(candle["close"]),
                "volume": float(candle.get("volume") or 0)
            })
        rows.sort(key=lambda x: x["time"])
    except Exception as exc:
        message = str(exc)
        raise ValueError("Не удалось получить свечи Pocket Option OTC через бесплатную гостевую демо-сессию. " + message[:300])
    if len(rows) < 60:
        raise ValueError(f"Pocket Option вернул только {len(rows)} закрытых свечей. Получено: {len(rows)}.")
    with PO_CACHE_LOCK:
        PO_CACHE[key] = (now + 5, rows)
    return rows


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

def signal_for(d, i):
    x=d[i]; prev=d[i-1]
    score=0; reasons=[]
    if x["ema9"]>x["ema21"]>x["ema50"]:
        score+=2; reasons.append("EMA trend bullish")
    elif x["ema9"]<x["ema21"]<x["ema50"]:
        score-=2; reasons.append("EMA trend bearish")
    else:
        reasons.append("EMA trend mixed")
    if 52<=x["rsi"]<=70:
        score+=1; reasons.append("RSI supports buyers")
    elif 30<=x["rsi"]<=48:
        score-=1; reasons.append("RSI supports sellers")
    else:
        reasons.append("RSI neutral / extended")
    if x["macd"]>x["macd_signal"] and x["macd"]>prev["macd"]:
        score+=1; reasons.append("MACD bullish")
    elif x["macd"]<x["macd_signal"] and x["macd"]<prev["macd"]:
        score-=1; reasons.append("MACD bearish")
    else:
        reasons.append("MACD mixed")
    if x["adx"]>=18:
        if score>0: score+=1
        elif score<0: score-=1
        reasons.append(f"Trend strength ADX {x['adx']:.1f}")
    else:
        reasons.append(f"Weak trend ADX {x['adx']:.1f}")
    side="BUY" if score>=3 else "SELL" if score<=-3 else "HOLD"
    confidence=min(90,round(50+abs(score)*7)) if side!="HOLD" else max(35,round(50+abs(score)*4))
    return {"signal":side,"score":score,"confidence":confidence,"price":x["close"],"rsi":round(x["rsi"],2),"adx":round(x["adx"],2),"ema9":x["ema9"],"ema21":x["ema21"],"ema50":x["ema50"],"macd":x["macd"],"macdSignal":x["macd_signal"],"atr":x["atr"],"reasons":reasons,"candleTime":x["time"],"expiryHint":"Следующая свеча выбранного интервала"}

@app.get("/")
def home():
    return render_template("index.html")

@app.get("/favicon.ico")
def favicon():
    return Response(status=204)

@app.get("/api/health")
def health():
    return jsonify({"status":"ok","service":"Pocket Option OTC AI","provider":"Pocket Option guest demo","time":datetime.now(timezone.utc).isoformat()})

@app.get("/api/markets")
@app.get("/api/otc/markets")
def api_otc_markets():
    try:
        symbols=otc_markets(force=request.args.get("refresh")=="1")
        return jsonify({"symbols":symbols,"count":len(symbols),"provider":"Pocket Option guest demo (free)","venue":"Pocket Option OTC"})
    except Exception as e:
        return jsonify({"error":"Не удалось загрузить список OTC-активов Pocket Option: "+str(e)[:350]}),503

@app.get("/api/analyze")
def api_analyze():
    symbol=request.args.get("symbol","")
    interval=request.args.get("interval","1m")
    if interval not in OTC_TF:
        return jsonify({"error":"Доступны таймфреймы 1m и 5m."}),400
    try:
        raw=otc_candles(symbol,interval,limit=500)
        d=indicator_rows(raw)
        if len(d)<3:
            raise ValueError("Недостаточно закрытых свечей для расчёта индикаторов.")
        result=signal_for(d,len(d)-1)
        result.update({"symbol":symbol,"interval":interval,"candles":raw[-100:],"dataSource":"Pocket Option OTC • бесплатная гостевая демо-сессия","marketSource":"otc"})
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
        return jsonify({"error":"Доступны таймфреймы 1m и 5m."}),400
    try:
        raw=otc_candles(symbol,interval,limit=500)
        d=indicator_rows(raw)
        wins=losses=draws=0; trades=[]
        for i in range(55,len(d)-1):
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
        return jsonify({"symbol":symbol,"interval":interval,"marketSource":"otc","trades":len(trades),"wins":wins,"losses":losses,"draws":draws,"winRate":round(wins/total*100,1) if total else None,"method":"Исторический тест OTC: сигнал на закрытии свечи, результат по следующей закрытой свече. Выплаты и проскальзывание не учитываются.","recent":trades[-30:]})
    except Exception as e:
        return jsonify({"error":str(e)}),400

if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.environ.get("PORT",10000)))
