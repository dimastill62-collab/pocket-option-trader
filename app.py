import os, time, math
from datetime import datetime, timezone
import requests
import numpy as np
import pandas as pd
from flask import Flask, jsonify, render_template, request

app = Flask(__name__)
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "PocketOptionAI/1.0"})
CRYPTO = {"BTCUSDT":"Bitcoin","ETHUSDT":"Ethereum","BNBUSDT":"BNB","SOLUSDT":"Solana","XRPUSDT":"XRP","DOGEUSDT":"Dogecoin","ADAUSDT":"Cardano","LTCUSDT":"Litecoin"}
FX = {"EURUSD=X":"EUR/USD","GBPUSD=X":"GBP/USD","USDJPY=X":"USD/JPY","AUDUSD=X":"AUD/USD","USDCAD=X":"USD/CAD"}
INTERVALS = {"1m":("1m","1m"),"5m":("5m","5m"),"15m":("15m","15m"),"1h":("1h","60m")}
def candles(symbol, interval="1m", limit=250):
    interval = interval if interval in INTERVALS else "1m"
    if symbol in CRYPTO:
        r=SESSION.get("https://api.binance.com/api/v3/klines",params={"symbol":symbol,"interval":interval,"limit":min(limit,1000)},timeout=12)
        r.raise_for_status()
        raw=r.json()
        df=pd.DataFrame(raw,columns=["time","open","high","low","close","volume","close_time","q","n","tb","tq","i"])
        df["time"]=pd.to_datetime(df["time"],unit="ms",utc=True)
        for c in ["open","high","low","close","volume"]: df[c]=pd.to_numeric(df[c],errors="coerce")
        return df[["time","open","high","low","close","volume"]]
    if symbol in FX:
        range_={"1m":"1d","5m":"5d","15m":"1mo","1h":"3mo"}[interval]
        iv={"1m":"1m","5m":"5m","15m":"15m","1h":"60m"}[interval]
        url=f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        r=SESSION.get(url,params={"range":range_,"interval":iv},timeout=12); r.raise_for_status()
        obj=r.json()["chart"]["result"][0]
        q=obj["indicators"]["quote"][0]
        df=pd.DataFrame({"time":pd.to_datetime(obj["timestamp"],unit="s",utc=True),"open":q["open"],"high":q["high"],"low":q["low"],"close":q["close"],"volume":q.get("volume")})
        return df.dropna(subset=["open","high","low","close"]).tail(limit).reset_index(drop=True)
    raise ValueError("Unsupported instrument. Choose a listed market symbol.")
def indicators(df):
    d=df.copy()
    c=d.close
    d["ema9"]=c.ewm(span=9,adjust=False).mean()
    d["ema21"]=c.ewm(span=21,adjust=False).mean()
    d["ema50"]=c.ewm(span=50,adjust=False).mean()
    delta=c.diff()
    gain=delta.clip(lower=0).ewm(alpha=1/14,adjust=False).mean()
    loss=(-delta.clip(upper=0)).ewm(alpha=1/14,adjust=False).mean()
    d["rsi"]=100-(100/(1+gain/loss.replace(0,np.nan)))
    fast=c.ewm(span=12,adjust=False).mean(); slow=c.ewm(span=26,adjust=False).mean()
    d["macd"]=fast-slow; d["macd_signal"]=d.macd.ewm(span=9,adjust=False).mean()
    prev=c.shift()
    tr=pd.concat([(d.high-d.low),(d.high-prev).abs(),(d.low-prev).abs()],axis=1).max(axis=1)
    d["atr"]=tr.ewm(alpha=1/14,adjust=False).mean()
    up=d.high.diff(); down=-d.low.diff()
    plus=np.where((up>down)&(up>0),up,0.0); minus=np.where((down>up)&(down>0),down,0.0)
    pdi=100*pd.Series(plus,index=d.index).ewm(alpha=1/14,adjust=False).mean()/d.atr.replace(0,np.nan)
    mdi=100*pd.Series(minus,index=d.index).ewm(alpha=1/14,adjust=False).mean()/d.atr.replace(0,np.nan)
    dx=100*(pdi-mdi).abs()/(pdi+mdi).replace(0,np.nan)
    d["adx"]=dx.ewm(alpha=1/14,adjust=False).mean()
    return d.replace([np.inf,-np.inf],np.nan)
def analyze(df):
    d=indicators(df).dropna()
    if len(d)<55: raise ValueError("Not enough candle history to calculate indicators.")
    x=d.iloc[-1]; prev=d.iloc[-2]
    score=0; reasons=[]
    if x.ema9>x.ema21>x.ema50: score+=2; reasons.append("EMA trend bullish")
    elif x.ema9<x.ema21<x.ema50: score-=2; reasons.append("EMA trend bearish")
    else: reasons.append("EMA trend mixed")
    if x.rsi>=52 and x.rsi<=70: score+=1; reasons.append("RSI supports buyers")
    elif x.rsi<=48 and x.rsi>=30: score-=1; reasons.append("RSI supports sellers")
    else: reasons.append("RSI neutral / extended")
    if x.macd>x.macd_signal and x.macd>prev.macd: score+=1; reasons.append("MACD bullish")
    elif x.macd<x.macd_signal and x.macd<prev.macd: score-=1; reasons.append("MACD bearish")
    else: reasons.append("MACD mixed")
    if x.adx>=18:
        if score>0: score+=1
        elif score<0: score-=1
        reasons.append(f"Trend strength ADX {x.adx:.1f}")
    else: reasons.append(f"Weak trend ADX {x.adx:.1f}")
    side="BUY" if score>=3 else "SELL" if score<=-3 else "HOLD"
    confidence=min(90,round(50+abs(score)*7)) if side!="HOLD" else max(35,round(50+abs(score)*4))
    return {"signal":side,"score":score,"confidence":confidence,"price":float(x.close),"rsi":round(float(x.rsi),2),"adx":round(float(x.adx),2),"ema9":float(x.ema9),"ema21":float(x.ema21),"ema50":float(x.ema50),"macd":float(x.macd),"macdSignal":float(x.macd_signal),"atr":float(x.atr),"reasons":reasons,"candleTime":x.time.isoformat(),"expiryHint":"Следующая свеча выбранного интервала","dataSource":"Binance public market data" if request_symbol in CRYPTO else "Yahoo Finance chart data"}
request_symbol=""
@app.get("/")
def home(): return render_template("index.html")
@app.get("/api/health")
def health(): return jsonify({"status":"ok","service":"Pocket Option AI","time":datetime.now(timezone.utc).isoformat()})
@app.get("/api/markets")
def markets(): return jsonify({"crypto":[{"symbol":k,"name":v} for k,v in CRYPTO.items()],"forex":[{"symbol":k,"name":v} for k,v in FX.items()],"otcAvailable":False})
@app.get("/api/analyze")
def api_analyze():
    global request_symbol
    symbol=request.args.get("symbol","BTCUSDT").upper(); interval=request.args.get("interval","1m")
    try:
        request_symbol=symbol
        df=candles(symbol,interval)
        result=analyze(df)
        result.update({"symbol":symbol,"interval":interval,"candles":[{"time":r.time.isoformat(),"open":float(r.open),"high":float(r.high),"low":float(r.low),"close":float(r.close)} for r in df.tail(100).itertuples()]})
        return jsonify(result)
    except Exception as e: return jsonify({"error":str(e)}),400
@app.get("/api/backtest")
def backtest():
    symbol=request.args.get("symbol","BTCUSDT").upper(); interval=request.args.get("interval","1m")
    try:
        df=candles(symbol,interval,limit=500)
        d=indicators(df).dropna().reset_index(drop=True)
        wins=losses=draws=0; trades=[]
        for i in range(55,len(d)-1):
            # Score only information available at candle i; outcome is next candle close vs open.
            part=d.iloc[:i+1]
            x=part.iloc[-1]; score=0
            score+=2 if x.ema9>x.ema21>x.ema50 else -2 if x.ema9<x.ema21<x.ema50 else 0
            score+=1 if 52<=x.rsi<=70 else -1 if 30<=x.rsi<=48 else 0
            score+=1 if x.macd>x.macd_signal else -1 if x.macd<x.macd_signal else 0
            score+=(1 if score>0 else -1) if x.adx>=18 and score!=0 else 0
            side="BUY" if score>=3 else "SELL" if score<=-3 else None
            if not side: continue
            nxt=d.iloc[i+1]
            change=float(nxt.close-x.close)
            outcome="WIN" if (change>0 if side=="BUY" else change<0) else "LOSS" if change!=0 else "DRAW"
            wins+=outcome=="WIN"; losses+=outcome=="LOSS"; draws+=outcome=="DRAW"
            trades.append({"time":nxt.time.isoformat(),"side":side,"outcome":outcome})
        total=wins+losses
        return jsonify({"symbol":symbol,"interval":interval,"trades":len(trades),"wins":wins,"losses":losses,"draws":draws,"winRate":round(wins/total*100,1) if total else None,"method":"Chronological candle replay; signal at candle close, next candle close vs signal-candle close. No payout/fees/slippage modeled.","recent":trades[-30:]})
    except Exception as e: return jsonify({"error":str(e)}),400
if __name__=="__main__": app.run(host="0.0.0.0",port=int(os.environ.get("PORT",10000)))
