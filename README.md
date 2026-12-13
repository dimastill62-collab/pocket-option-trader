# NOVA — Pocket Option OTC Intelligence

NOVA is a read-only analytics terminal for Pocket Option OTC instruments.

## Data connection

- Connects to Pocket Option using the user's own authenticated browser session via `BinaryOptionsToolsV2.PocketOption(ssid)`.
- The SSID is read only from the private `POCKET_OPTION_SSID` environment variable.
- Guest `try_demo()` authentication is not used because the broker may reject locally generated guest sessions.
- Reads the broker's active OTC catalogue, candles and live candle stream.
- Does not use OTCFeed, Binance, Yahoo Finance or TradingView prices as a substitute for OTC quotes.
- Uses only symbols whose broker identifier ends in `_otc`.
- Does not expose account credentials in API responses and does not place trades.

## Configure the private SSID on Render

1. Log in to your own Pocket Option account in your browser.
2. Open browser Developer Tools → Network → WS, reload Pocket Option and inspect the authenticated WebSocket connection's AUTH message. The library expects the full Socket.IO auth string beginning with `42[` (not a cookie fragment or a sessionToken).
3. Treat this value as a password. Do not send it in chat, screenshots, GitHub issues, or commit it to the repository.
4. In Render, open the `nova-pocketoption` service → Environment → Add Environment Variable.
5. Set key `POCKET_OPTION_SSID` and paste the full AUTH string as its value. Save changes and redeploy/restart the service.
6. If Pocket Option invalidates the session, repeat the process with a fresh AUTH string.

Only configure a session for an account you own or are authorized to use. Prefer a demo account. The server stores the value in Render's private environment configuration; it is not returned by NOVA endpoints.

## Analysis

EMA 9/21/50, RSI 14, MACD and candle direction produce BUY / SELL / WAIT observations. These are technical indicators, not a guarantee of outcomes. The market scanner is rate-bounded to avoid excessive history requests.

## Deploy on Render

Connect this repository to Render as a Web Service. Render reads `render.yaml` and installs `BinaryOptionsToolsV2` from `requirements.txt`.

## Run locally

Set `POCKET_OPTION_SSID` as a local environment variable, then:

```bash
pip install -r requirements.txt
python app.py
```

Open `http://localhost:10000`.

## Important

This is an independent, unofficial integration and is not affiliated with Pocket Option. The project is read-only; there is no automatic order execution.
