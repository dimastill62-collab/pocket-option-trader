# POCKET OPTION AI — Market Intelligence Terminal

Independent, read-only analytics terminal for Pocket Option market data.

## Current capabilities
- Read-only Pocket Option Socket.IO market-data connector.
- Broker-provided active instrument catalogue and broker-native quotes/candles.
- Forex/OTC distinction; no OTC quote substitution with unrelated market feeds.
- 17 selectable chart timeframes from 5 seconds to 5 hours: 5s, 10s, 15s, 30s; 1m, 2m, 3m, 5m, 10m, 15m, 20m, 30m; 1h, 2h, 3h, 4h, 5h.
- Short candles are built only from real Pocket Option ticks or verified broker-native one-second candles. When the broker does not provide sufficient history, the UI/API reports insufficient data rather than fabricating candles.
- Larger timeframes are aggregated from broker-native lower-timeframe candles.
- 50-factor technical confluence engine; its strength score is not a win probability.
- Four user-facing analysis modes: Scalping, Trend, Safe, and Sniper. Each mode applies its own minimum signal-quality and available-factor thresholds; insufficient evidence returns WAIT.
- Process health check: `/healthz` (does not require broker credentials). Broker/feed readiness: `/api/health` (returns 503 until the Pocket Option feed is configured and connected). Read-only endpoints: `/api/health`, `/api/bootstrap`, `/api/candles`, `/api/stream`, `/api/analyze`, `/api/scan`, `/api/mtf`.
- The web terminal exposes read-only market-data and analysis routes only. The legacy demo-agent module is not instantiated or exposed by the web app; BUY/SELL/WAIT are analytical directions only.

## Pocket Option session configuration
The connector requires a private browser session from the user's own Pocket Option account. Never commit credentials or paste them into chat.

1. Sign in to Pocket Option.
2. Open browser Developer Tools → Network → WS and inspect the browser's AUTH frame.
3. In your hosting provider's Environment / Secrets settings, set `POCKET_OPTION_SSID` to the current AUTH frame or its `session` value.
4. If the raw session value is used, also set `POCKET_OPTION_UID` to the matching UID from that same AUTH payload.
5. Redeploy and check `/api/health`.

Do not substitute `ci_session`, `po_uiid`, a TradingView session, or another broker's credentials. A market feed may be available before the account AUTH acknowledgement arrives; the UI therefore keeps account mode marked unverified unless the broker explicitly confirms it.

## Deployment
- Render Blueprint configuration is in `render.yaml` (Frankfurt, Free plan). The currently connected Render workspace is billing-suspended, so that deployment path is blocked.
- A portable `Procfile` is included for Koyeb's GitHub buildpack deployment. Koyeb documents one free web service per organization with 512 MB RAM, 0.1 vCPU, 2 GB SSD, and scale-to-zero after one hour without traffic. It is suitable for a free preview, not guaranteed always-on production. Choose Frankfurt and the Free instance explicitly; never select a paid size.
- To deploy on Koyeb, connect the GitHub repository, choose branch `nova-pocketoption-rebuild`, select the buildpack builder and Free instance in Frankfurt, expose the `PORT` provided by Koyeb, and set `POCKET_OPTION_SSID` / `POCKET_OPTION_UID` as private environment secrets. The app uses the `Procfile` command. Keep Koyeb's default TCP health check; `/api/health` is a broker-feed readiness check and may return 503 until valid Pocket Option credentials and feed access are configured.
- Do not add a paid database, worker, domain, or other paid resource. If the free instance is unavailable or asks to enable paid usage, stop rather than incur a charge.

## Data integrity
- Pocket Option quotes are never relabeled as TradingView or another broker's quotes.
- Third-party public Forex catalogues are not used to invent broker availability.
- OTC is treated as a broker-specific market.
- No fake prices, synthetic history, fabricated signal outcomes, win rates, or profit statistics.
- Missing, stale, or insufficient data must result in WAIT / NO DATA.

## Disclaimer
This is an unofficial independent analytics tool and is not affiliated with Pocket Option. Market signals are informational and do not guarantee future results.
