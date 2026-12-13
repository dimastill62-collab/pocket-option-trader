# NOVA — Pocket Option OTC Auto Trader

NOVA is an independent Pocket Option OTC terminal with a guarded, demo-only automatic trading agent.

## Market connection
- Uses the authenticated Pocket Option browser session through `BinaryOptionsToolsV2.PocketOption`.
- Reads `POCKET_OPTION_SSID` only from Render's private environment.
- Reads the broker's active OTC catalogue, candles and live candle stream.
- Does not use OTCFeed, Binance, Yahoo Finance or TradingView prices as a substitute for OTC quotes.
- Only broker symbols marked OTC by the authenticated account are shown.

## Configure the private session
1. Log in to your own Pocket Option DEMO account.
2. In Pocket Option, open Developer Tools (F12) → Application → Storage → Cookies → the Pocket Option site.
3. Find the cookie named `ssid` and copy its VALUE. The Network → WS message beginning with `42["auth",{"sessionToken":...}]` is not the SSID required by BinaryOptionsToolsV2; do not use it.
4. In Render → `nova-pocketoption` → Environment, set `POCKET_OPTION_SSID` to the `ssid` cookie value. Treat it as a password: never paste it into chat, screenshots or GitHub.
5. Save and wait for the service to redeploy. If the broker invalidates the session, update the value with a fresh AUTH message.

## Enable the auto-agent controls
Set a private `NOVA_AGENT_CONTROL_KEY` environment variable in Render. Use a long random value (at least 32 characters). Enter the same value in the password field on the NOVA dashboard. Do not share either secret in chat or commit it to GitHub.

The agent refuses to start unless the broker connection is live and `client.is_demo()` explicitly returns `True`. A non-demo or unknown session is blocked. Every order is re-checked against demo mode immediately before submission.

## Demo agent rules
- Fixed stake: 1 account unit per trade.
- One open trade at a time.
- Maximum 10 trades per agent session.
- Stop after 5 units of session losses or 3 consecutive losses.
- 60-second cooldown between entries.
- Requires a BUY/SELL signal with confidence score at least 74.
- Uses the selected OTC asset and selected timeframe; trade expiry matches that timeframe.
- Stops on connection loss, ambiguous trade result, or any broker/API exception.
- The worker runs in the web service process. On Render Free, service sleep/restarts stop the worker; it is not a guaranteed 24/7 process.
- Trade history and limits are in-memory for the current agent session; a service restart resets the session counters.

## Analysis
EMA 9/21/50, RSI 14, MACD and candle direction produce BUY / SELL / WAIT observations. The signal score is a rule-based filter, not a calibrated probability or guarantee.

## API
- `GET /api/agent/status` — connection, demo confirmation, status and session history.
- `POST /api/agent/start` — start for selected `asset` and `timeframe`; requires `X-NOVA-Agent-Key`.
- `POST /api/agent/stop` — stop the worker; requires `X-NOVA-Agent-Key`.

## Deploy and run locally
Render deploys this repository using `render.yaml`. For local use, install `requirements.txt`, set both environment variables, then run `python app.py`.

## Important
This is an unofficial integration and is not affiliated with Pocket Option. Automated orders are deliberately restricted to a broker-confirmed DEMO account. Technical signals and demo results do not guarantee future outcomes.
