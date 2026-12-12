# POCKET OPTION AI

Standalone web dashboard for analysis of Pocket Option OTC instruments.

## Features
- Loads the OTC instrument catalogue returned by Pocket Option's free guest demo session.
- Shows OTC instruments only; no Binance or Yahoo Finance markets.
- EMA, RSI, MACD, ATR and ADX based BUY / SELL / HOLD signal scoring.
- Candlestick chart and historical candle replay/backtest for the selected OTC asset.
- Browser-based AUTO DEMO paper-trading simulator with virtual balance, configurable stake/payout assumptions, trade history and next-candle settlement. It does not send orders to Pocket Option.\n- No account login, credentials, or real-money order execution.

## Data source and limitations
The app uses the unofficial open-source `BinaryOptionsToolsV2` client to connect to Pocket Option's guest demo session. The OTC list contains all instruments flagged as OTC by the platform response. Availability and historical data depend on Pocket Option's guest demo service and can change or be temporarily unavailable. Guest-session quotes may not exactly match a user's logged-in account.

This is not an official Pocket Option integration. The AUTO DEMO panel is a local simulation: its payout percentage is a user-entered assumption, and simulated fills/outcomes are not broker executions. Signals are technical analysis, not a guarantee of results. Real-money automation is not implemented; use only a broker-authorized execution interface if one becomes available.

## Run locally
```bash
pip install -r requirements.txt
python app.py
```
Open http://localhost:10000

## Deploy
Create a Render Web Service from this repository. Render detects `render.yaml` automatically.
