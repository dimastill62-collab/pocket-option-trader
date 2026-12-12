# POCKET OPTION AI

Standalone web dashboard for analysis of Pocket Option OTC instruments.

## Features
- Loads the OTC instrument catalogue returned by Pocket Option's free guest demo session.
- Shows OTC instruments only; no Binance or Yahoo Finance markets.
- Conservative BUY / SELL / HOLD scoring: EMA, RSI, MACD, ATR, ADX ≥25, candle body ≥0.12 ATR, EMA distance ≤0.8 ATR, full score required.\n- 85% win-rate target is not guaranteed: backtest labels it validated only with at least 30 out-of-sample trades, measured win rate ≥85%, and a known payout above break-even.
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


## Signal dashboard
- White interface with soft blue/purple gradients.
- Full Pocket Option OTC scanner endpoint: `GET /api/scanner?interval=1m`; it analyzes each active OTC symbol, ranks BUY/SELL candidates, and reports HOLD/error counts.
- Manual workflow: select a scan result, review its chart and reasons, then open Pocket Option in a separate tab and place the trade yourself.
- Local signal history is stored in the browser via localStorage.
- Backtest is chronological and evaluates the next candle; its measured win rate is descriptive, not a promise or a guaranteed 85%.
- The scanner uses OTCFeed's public feed and can be slow or incomplete if the provider rate-limits or fails to return candles. No broker order is submitted.
