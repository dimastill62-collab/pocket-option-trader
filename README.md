# NOVA — Pocket Option OTC Intelligence

NOVA is a read-only analytics terminal for Pocket Option OTC instruments.

## Data connection

- Connects to Pocket Option through the `BinaryOptionsToolsV2` guest demo WebSocket client.
- Reads the broker's active asset catalogue, OTC symbols, candles, ticks and payout metadata.
- Does not use OTCFeed, Binance, Yahoo Finance or TradingView prices as a substitute for OTC quotes.
- Uses only symbols whose broker identifier ends in `_otc`.
- Does not request account credentials and does not place trades.

The guest demo session is created by Pocket Option and may be temporary or rate-limited. Availability, historical depth and supported candle intervals depend on the broker. The terminal reports connection/data errors instead of fabricating prices.

## Analysis

EMA 9/21/50, RSI 14, MACD and candle direction produce BUY / SELL / WAIT observations. These are technical indicators, not a guarantee of outcomes. The market scanner is rate-bounded to avoid excessive history requests.

## Deploy on Render

Connect this repository to Render as a Web Service. Render reads `render.yaml` and installs `BinaryOptionsToolsV2` from `requirements.txt`.

## Run locally

```bash
pip install -r requirements.txt
python app.py
```

Open `http://localhost:10000`.

## Important

This is an independent, unofficial integration and is not affiliated with Pocket Option. The project is read-only; there is no automatic order execution.
