# NOVA — Pocket Option OTC Auto Trader

NOVA is an independent Pocket Option OTC terminal with a guarded, demo-only automatic trading agent.

## Market connection
- Uses a read-only Socket.IO WebSocket connector for the current browser AUTH format: `session`, `isDemo`, `uid`, `platform`, `isFastHistory`, and `isOptimized`.
- Sends the browser AUTH event and waits for `auth/success` before marking the broker connected.
- Reads the broker's OTC asset updates, history responses and live tick updates.
- Does not use OTCFeed, Binance, Yahoo Finance or TradingView prices as a substitute for OTC quotes.
- The market-data connector is read-only. A separate order-capable connector is used only by the guarded auto-agent, and only after the broker explicitly confirms DEMO mode. No real-account orders are allowed.

## Configure the private browser session
1. Log in to your Pocket Option DEMO account in the browser.
2. Open Developer Tools (F12) → Network → WS and inspect the browser's outgoing AUTH event.
3. In Render → `nova-pocketoption` → Environment, set:
   - `POCKET_OPTION_SSID` — the value of `session` from the current `42["auth", {...}]` frame, or the complete AUTH frame. Do not use `ci_session` or `po_uiid`.
   - `POCKET_OPTION_UID` — the `uid` from the same AUTH payload (only needed when storing the raw `session` value).
   - `POCKET_OPTION_PLATFORM` — the exact numeric `platform` value from that AUTH payload (defaults to `2` only if omitted).
   - `POCKET_OPTION_IS_DEMO` — `1` for DEMO, `0` for REAL (defaults to `1`).
   - `POCKET_OPTION_LANG` and `POCKET_OPTION_CURRENT_URL` are legacy optional settings; the current AUTH dialect does not send them.
4. Optionally set `POCKET_OPTION_WS_URL` only if the browser confirms a different WebSocket endpoint.
5. Save and wait for Render to redeploy. Never paste the token or UID into chat, screenshots, logs, or GitHub.

Do not use `po_uiid`, `ci_session`, or an unverified cookie as the token. Never relabel one credential as another. The connector sends the `sessionToken` field unchanged and requires the matching UID.

## Enable the auto-agent controls
Set a private `NOVA_AGENT_CONTROL_KEY` environment variable in Render. Use a long random value (at least 32 characters). Enter the same value in the password field on the NOVA dashboard. Do not share either secret in chat or commit it to GitHub.

The agent refuses to start unless the broker connection is live and `client.is_demo()` explicitly returns `True`. A non-demo or unknown session is blocked. Every order is re-checked against demo mode immediately before submission.

## Demo agent rules
- User-selected stake: 1–100 account units per trade.
- One open trade at a time.
- User-selected limit: 1, 3, 5, 10, 15 or 20 trades per agent session.
- Stop after 5 stake units of session losses or 3 consecutive losses.
- 60-second cooldown between entries.
- First scan begins 10 seconds after start; a later signal is rechecked after a 10-second delay.
- Requires at least 30 directional votes, no more than 10 opposite votes, at least 18 indicator votes and 4 technical-analysis votes, at least 40 available factors (32 indicators + 8 technical-analysis factors), and a signal-strength score of at least 80/100.
- Uses current closed-candle indicator confluence only; historical win-rate / walk-forward validation is not an entry filter. Signal strength is a confluence score, not a win probability.
- Uses the selected OTC asset and selected timeframe; trade expiry matches that timeframe.
- Stops on connection loss, ambiguous trade result, or any broker/API exception.
- The worker runs in the web service process. On Render Free, service sleep/restarts stop the worker; it is not a guaranteed 24/7 process.
- Trade history and limits are in-memory for the current agent session; a service restart resets the session counters.

## Analysis
The signal engine evaluates 50 directional factors: 12 trend, 12 momentum, 8 volatility, 8 volume/money-flow and 10 structure/price-action factors. BUY/SELL requires at least 30 votes in one direction, no more than 10 opposite votes, at least 18 votes from the indicator group and 4 from technical-analysis structure, at least 40 available factors (32 indicators + 8 technical-analysis factors), and signal strength of at least 80/100. Ten volume-dependent factors (VWMA, MFI and the eight volume/money-flow factors) are unavailable when Pocket Option does not supply real positive volume; volume is never fabricated. A quality score is a confluence metric, not a calibrated probability or guarantee.

## API
- `GET /api/agent/status` — connection, demo confirmation, status and session history.
- `POST /api/agent/start` — start for selected `asset` and `timeframe`; requires `X-NOVA-Agent-Key`.
- `POST /api/agent/stop` — stop the worker; requires `X-NOVA-Agent-Key`.

## Deploy and run locally
Render deploys this repository using `render.yaml`. For local use, install `requirements.txt`, set both environment variables, then run `python app.py`.

## Important
This is an unofficial integration and is not affiliated with Pocket Option. Automated orders are deliberately restricted to a broker-confirmed DEMO account. Technical signals and demo results do not guarantee future outcomes.
