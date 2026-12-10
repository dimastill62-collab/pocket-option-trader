# POCKET OPTION AI

Standalone web dashboard for technical market analysis and BUY/SELL signals.

## Features
- Live public-market candles for supported crypto and FX symbols.
- EMA, RSI, MACD, ATR and ADX based signal scoring.
- BUY / SELL / HOLD output with confidence score and indicator breakdown.
- Signal history stored in browser local storage.
- Historical candle replay/backtest endpoint with transparent win/loss counts.
- No Pocket Option login, credentials, or automatic trade execution.

## Data limitations
This app does not connect to Pocket Option's private trading feed. Crypto prices are sourced from Binance public market data; FX data is requested from Yahoo Finance chart endpoints and may be unavailable or delayed. OTC instruments are intentionally not presented as live because a verified OTC feed is not configured. A signal is analysis, not a guarantee of outcome.

## Run locally
```bash
pip install -r requirements.txt
python app.py
``
Open http://localhost:10000

## Deploy
Create a Render Web Service from this repository. Render detects `render.yaml` automatically.
