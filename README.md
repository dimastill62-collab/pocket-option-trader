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
- Read-only endpoints: `/api/health`, `/api/bootstrap`, `/api/candles`, `/api/stream`, `/api/analyze`, `/api/scan`, `/api/mtf`.
- No automated order execution. BUY/SELL/WAIT are analytical directions only.

## Pocket Option session configuration
The connector requires a private browser session from the user's own Pocket Option account. Never commit credentials or paste them into chat.

1. Sign in to Pocket Option.
2. Open browser Developer Tools → Network → WS and inspect the browser's AUTH frame.
3. In Render → Environment, set `POCKET_OPTION_SSID` to the current AUTH frame or its `session` value.
4. If the raw session value is used, also set `POCKET_OPTION_UID` to the matching UID from that same AUTH payload.
5. Redeploy and check `/api/health`.

Do not substitute `ci_session`, `po_uiid`, a TradingView session, or another broker's credentials. The app must report disconnected when broker authentication is not confirmed.

## Deployment
Render Blueprint configuration is in `render.yaml`. It defines a Python web service in Frankfurt on the Free plan. The current Render workspace is billing-suspended, so deployment there is blocked. Do not enable paid services or incur costs; use a verified free host or wait for an explicitly authorized free deployment path.

## Data integrity
- Pocket Option quotes are never relabeled as TradingView or another broker's quotes.
- Third-party public Forex catalogues are not used to invent broker availability.
- OTC is treated as a broker-specific market.
- No fake prices, synthetic history, fabricated signal outcomes, win rates, or profit statistics.
- Missing, stale, or insufficient data must result in WAIT / NO DATA.

## Disclaimer
This is an unofficial independent analytics tool and is not affiliated with Pocket Option. Market signals are informational and do not guarantee future results.
