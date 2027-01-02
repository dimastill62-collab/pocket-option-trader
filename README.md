# POCKET OPTION AI — Market Intelligence Terminal

Independent, read-only analytics terminal for Pocket Option market data.

## Current capabilities
- Read-only Pocket Option Socket.IO market-data connector.
- Broker-provided active instrument catalogue and broker-native quotes/candles.
- Forex/OTC distinction; no OTC quote substitution with unrelated market feeds.
- 18 selectable chart timeframes from 3 seconds to 5 hours: 3s, 5s, 10s, 15s, 30s; 1m, 2m, 3m, 5m, 10m, 15m, 20m, 30m; 1h, 2h, 3h, 4h, 5h.
- Short candles are built only from real Pocket Option ticks or verified broker-native one-second candles. When the broker does not provide sufficient history, the UI/API reports insufficient data rather than fabricating candles.
- Larger timeframes are aggregated from broker-native lower-timeframe candles. The 2h–5h views request a bounded paginated M5 history window; validation requests up to 1,600 bars per timeframe so the 50-closed-candle signal gate can be met when the broker supplies enough history.
- 50-factor technical confluence engine; its strength score is not a win probability.
- Four user-facing analysis modes: Scalping, Trend, Safe, and Sniper. Each mode applies its own minimum signal-quality and available-factor thresholds; insufficient evidence returns WAIT.
- Process health check: `/healthz` (does not require broker credentials). Broker socket readiness and actual quote freshness are reported separately by `/api/health`; a catalog/socket connection alone is not marked as a live quote stream. The SSE terminal shows FEED CONNECTED only after a fresh tick (30-second freshness window) for the selected symbol. Read-only endpoints: `/api/health`, `/api/bootstrap`, `/api/candles`, `/api/stream`, `/api/analyze`, `/api/scan`, `/api/mtf`.
- The web terminal exposes read-only market-data and analysis routes only. The legacy demo-agent module is not instantiated or exposed by the web app; BUY/SELL/WAIT are analytical directions only.


## Economic News Guard
- Free public ShowMyTrades economic calendar, fetched server-side and cached for 15 minutes.
- High-impact events block Forex BUY/SELL inside a five-minute window before and after the event.
- Stale, malformed, unavailable, or clock-skewed calendar data is UNKNOWN and fails closed for Forex directions.
- OTC and non-Forex instruments are marked NOT_APPLICABLE; this macro calendar does not claim coverage of OTC quotes.
- Provider data is best-effort and may be incomplete or change. Attribution: https://showmytrades.com/tools/economic-calendar

## Private single-owner access (free mode)
- The terminal has no email registration or user accounts. A single shared access password is required before the terminal or any API endpoint can be used.
- The password is stored only as a PBKDF2-HMAC-SHA256 hash in Render environment secrets (`SITE_ACCESS_PASSWORD_HASH`); it is not present in the repository or browser code.
- Login uses signed, HttpOnly, Secure, SameSite=Lax session cookies with a 12-hour lifetime. Failed attempts are rate-limited per source address.
- `APP_SECRET_KEY` is set in Render to keep session signatures stable across restarts and deploys.
- `/access` is the public password screen; `/healthz` remains public for hosting health checks. Market and analysis APIs require an authenticated session.
- Anyone who obtains the shared password can enter the terminal. Do not publish or reuse the password.
- The GitHub Actions live-audit workflow also needs the same password stored as the repository Actions secret `NOVA_ACCESS_PASSWORD`; the workflow submits it to `/access` and keeps the resulting session cookie in memory only. Do not put the password in workflow YAML or source files.

## Pocket Option session configuration
The connector requires a private browser session from the user's own Pocket Option account. Never commit credentials or paste them into chat.

1. Sign in to Pocket Option and open Developer Tools → Network → WS.
2. Find the outgoing `42["auth", {...}]` frame. In the legacy browser format, the credential field is named `sessionToken` (the connector also accepts `session`).
3. In hosting Environment / Secrets, set `POCKET_OPTION_SSID` to the **value only** of `sessionToken` (not the quotes, frame prefix, or surrounding JSON).
4. Set `POCKET_OPTION_UID` to the `uid` from that exact same AUTH frame.
   - If entering only the raw `sessionToken` value, also set `POCKET_OPTION_AUTH_FORMAT=sessionToken` and `POCKET_OPTION_IS_CHART=1`. When entering the complete AUTH frame in `POCKET_OPTION_SSID`, the app detects and preserves the `sessionToken` dialect automatically.
5. Optional: set `POCKET_OPTION_LANG` to the frame's `lang` value and `POCKET_OPTION_CURRENT_URL` to its `currentUrl` value. Keep `POCKET_OPTION_IS_DEMO=1` for the demo endpoint unless the connector configuration is deliberately changed.
6. Redeploy and check `/api/health`. A successful `auth/success` in the browser confirms that browser session, but the server feed is only verified after fresh `updateStream` ticks arrive.

Never paste session tokens, cookies, or AUTH payloads into chat or commit them to Git. Do not substitute `ci_session`, `po_uiid`, a TradingView session, or another broker's credentials. Treat the token as a password and rotate the session by signing out/in if it is exposed.

## Deployment (strictly $0, no payment method)

- The project is currently deployed as a Render Free web service in Frankfurt at https://pocket-option-ai-l7xh.onrender.com. The latest verified deployment is LIVE and `/healthz` returns HTTP 200. Free services can sleep after inactivity and can be restarted by the platform; availability is not guaranteed always-on.
- Keep the project at $0. Do not add a card, enable paid compute, or create paid resources. If Render becomes unavailable or requests a payment method, stop and assess a genuinely free alternative.
- The Koyeb free instance is **not an option** under the no-card rule: Koyeb's own pricing FAQ says a credit card is required for verification. Northflank Sandbox also requires a valid payment method. Do not use either.
- PythonAnywhere's free account has severe restrictions for this app: limited outbound HTTP access, 100 CPU-seconds/day, and the free web app expires after one month unless extended. It is not a suitable always-on Pocket Option feed host.
- No reliable provider has yet been verified that offers unlimited, always-on compute permanently for $0 and without a payment method. Do not represent any free quota as unlimited.
- The portable `Procfile` is retained for providers that support a standard Gunicorn web process. The Render Blueprint (`render.yaml`) uses the Free plan in Frankfurt and `/healthz` for process health; `/api/health` remains a broker-feed readiness check and may return 503 until Pocket Option credentials and feed access are configured.
- Never add a paid database, worker, domain, or other paid resource. If a provider asks for a payment method or paid usage, stop.


## Signal outcome measurement
- The tracker records only BUY/SELL signals calculated from completed Pocket Option broker candles.
- Evaluation is deliberately conservative: the entry is the next fully closed broker candle's actual open, and the exit is that same candle's actual close (one selected timeframe later).
- Flat candles are reported separately and excluded from win/loss calculations. Missing or malformed candles are never replaced with synthetic values.
- Historical walk-forward validation requires at least 30 resolved out-of-sample trades per mode/timeframe before reporting a PASS; smaller samples are `INSUFFICIENT_SAMPLE`. Do not treat aggregate results across symbols/timeframes as a single win rate.
- Results are in bounded process memory only and reset when the service restarts or redeploys. Missing contiguous candles are marked GAP and excluded from win/loss statistics.
- Historical validation endpoint: `/api/validate?symbol=EURUSD&interval=1m`. It evaluates all four UI modes with their actual quality/factor gates, a cached 50-factor calculation per historical decision, and chronological out-of-sample folds. The minimum resolved out-of-sample sample is 30 trades per mode/timeframe. The 2h–5h path requests up to 1,600 M5 candles per validation run so its validation window can contain enough closed bars; actual availability still depends on the broker.
- Historical validation rejects malformed/non-finite OHLC candles and never scores a trade across a missing candle. Entry is the next contiguous candle's real OPEN; exit is its real CLOSE.
- Tick-derived short candles explicitly carry zero volume. Tick count is not broker traded volume; volume-based factors remain unavailable unless actual positive broker volume exists.
- They are measurements of this exact candle-entry/exit rule, not guaranteed returns and not a promise of future accuracy.
- Read-only endpoint: `/api/outcomes?symbol=EURUSD&interval=1m`. The same summary is attached to stream/analyze payloads when enough closed candles exist.
- This is the base technical-engine direction, not a claim that every UI mode's additional quality gate or a real broker order would have the same outcome.

## Data integrity
- Pocket Option quotes are never relabeled as TradingView or another broker's quotes.
- Third-party public Forex catalogues are not used to invent broker availability.
- OTC is treated as a broker-specific market.
- No fake prices, synthetic history, fabricated signal outcomes, win rates, or profit statistics.
- Missing, stale, insufficient, malformed, or interrupted candle history must result in WAIT / NO DATA. Signal analysis and walk-forward validation restart their warm-up after a gap instead of calculating across missing broker candles.

## Disclaimer
This is an unofficial independent analytics tool and is not affiliated with Pocket Option. Market signals are informational and do not guarantee future results.


## Runtime memory controls
- Candle response cache is TTL-based and capped at 32 most-recent entries.
- Short-history retry bookkeeping expires after one hour and is capped at 256 symbols.
- The broker WebSocket keeps up to 12 recently used per-symbol tick buffers (5,000 real ticks each) and 8 per-symbol/period candle-history buffers (up to 12,000 candles each). Old inactive buffers are evicted first; the active symbol retains full tick resolution.
- Subscription bookkeeping is capped at 96 recent symbol/period entries.
- Historical tick rows are merged chronologically with live ticks; the bounded tick cache is explicitly initialized and does not rely on an unbounded per-symbol defaultdict.
- `/api/runtime` reports process RSS (when procfs is available) and cache occupancy without exposing credentials.
- The unused order-capable `BinaryOptionsToolsV2` package is not installed in the read-only web runtime; the app uses its dedicated read-only WebSocket client.
- These limits prevent unbounded growth, but actual RAM usage still needs measurement on the target host under live-feed load.

- Live stream signal calculations are reused while the completed-candle signature is unchanged; live price/chart updates continue, but the 50-factor engine is not needlessly rerun on every tick.
