import os
import json
import time
import threading
import hmac
import urllib.request
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

from flask import Flask, jsonify, render_template, request, Response

app = Flask(__name__)

# Pocket Option integration: read-only analytics plus guarded DEMO-only automatic execution.
TIMEFRAMES = {
    "5s": 5, "10s": 10, "15s": 15, "30s": 30, "45s": 45, "1m": 60, "2m": 120,
    "3m": 180, "5m": 300, "10m": 600, "15m": 900,
    "30m": 1800, "1h": 3600
}
CLIENT = None
CLIENT_LOCK = threading.RLock()
MARKETS_CACHE = {"until": 0, "items": []}
TV_FOREX_CACHE = {"until": 0, "items": {}}
TV_FOREX_LOCK = threading.Lock()
MARKETS_LOCK = threading.Lock()
CANDLE_CACHE = {}
CACHE_LOCK = threading.Lock()
BROKER_CLIENT = None
BROKER_CLIENT_LOCK = threading.RLock()


def get_client():
    """Create the read-only Socket.IO client using Pocket Option's browser AUTH format."""
    global CLIENT
    with CLIENT_LOCK:
        if CLIENT is not None:
            try:
                if CLIENT.is_connected() and CLIENT.is_responsive(90):
                    return CLIENT
                CLIENT.shutdown()
            except Exception:
                pass
            CLIENT = None

        credential = os.environ.get("POCKET_OPTION_SSID", "").strip()
        uid = os.environ.get("POCKET_OPTION_UID", "").strip()
        lang = os.environ.get("POCKET_OPTION_LANG", "ru").strip() or "ru"
        current_url = os.environ.get("POCKET_OPTION_CURRENT_URL", "cabinet").strip() or "cabinet"
        ws_url = os.environ.get("POCKET_OPTION_WS_URL", "").strip() or None
        if not credential:
            raise RuntimeError(
                "Добавь поле session из браузерного AUTH в Render → Environment → POCKET_OPTION_SSID. "
                "Сам токен не отправляй в чат."
            )
        # Accept either the complete current browser AUTH frame or the raw
        # session value. Never substitute po_uiid or ci_session.
        if credential.startswith("42["):
            try:
                packet = json.loads(credential[2:])
                if not isinstance(packet, list) or len(packet) < 2 or packet[0] != "auth":
                    raise ValueError()
                auth = packet[1]
                if not isinstance(auth, dict):
                    raise ValueError()
                session_value = auth.get("session") or auth.get("sessionToken")
                if not session_value:
                    raise ValueError()
                credential = str(session_value)
                uid = str(auth.get("uid", uid)).strip()
                if auth.get("platform") is not None:
                    os.environ["POCKET_OPTION_PLATFORM"] = str(auth["platform"])
                if auth.get("isDemo") is not None:
                    os.environ["POCKET_OPTION_IS_DEMO"] = str(auth["isDemo"])
                lang = str(auth.get("lang", lang)).strip() or lang
                current_url = str(auth.get("currentUrl", current_url)).strip() or current_url
            except Exception:
                raise RuntimeError("AUTH-пакет не распознан. Нужны поля session и uid (или старый sessionToken).") from None
        if not uid:
            raise RuntimeError(
                "Не задан POCKET_OPTION_UID. Укажи UID из того же браузерного AUTH; "
                "po_uiid и ci_session вместо UID не подходят."
            )
        try:
            from pocket_option_ws import PocketOptionWebSocketClient
            CLIENT = PocketOptionWebSocketClient(
                token=credential, uid=uid, lang=lang,
                current_url=current_url, ws_url=ws_url
            )
            if not CLIENT.is_connected():
                raise RuntimeError("Pocket Option не прислал активный каталог/поток рыночных данных.")
            return CLIENT
        except Exception as exc:
            CLIENT = None
            raise RuntimeError("Подключение Pocket Option не подтверждено: " + str(exc)[:220]) from None

def get_broker_client():
    """Create the official BinaryOptionsToolsV2 bridge for broker history and DEMO orders."""
    global BROKER_CLIENT
    with BROKER_CLIENT_LOCK:
        if BROKER_CLIENT is not None:
            try:
                if BROKER_CLIENT.is_connected() and BROKER_CLIENT.is_responsive(90):
                    return BROKER_CLIENT
                BROKER_CLIENT.close()
            except Exception:
                pass
            BROKER_CLIENT = None

        credential = os.environ.get("POCKET_OPTION_SSID", "").strip()
        if not credential:
            raise RuntimeError("Не задан POCKET_OPTION_SSID в Render Environment.")
        uid = os.environ.get("POCKET_OPTION_UID", "").strip()
        demo_flag = os.environ.get("POCKET_OPTION_IS_DEMO", "1").strip()
        platform = os.environ.get("POCKET_OPTION_PLATFORM", "2").strip()
        try:
            if credential.startswith("42["):
                packet = json.loads(credential[2:])
                if not isinstance(packet, list) or len(packet) < 2 or packet[0] != "auth":
                    raise ValueError()
                auth = packet[1]
                if not isinstance(auth, dict):
                    raise ValueError()
                session_value = str(auth.get("session") or auth.get("sessionToken") or "").strip()
                uid = str(auth.get("uid", uid)).strip()
                # Preserve the complete Socket.IO AUTH payload. The broker library
                # parses this JSON frame; passing only the session token causes
                # "Failed to parse ssid: JSON parsing error".
                auth_payload = dict(auth)
                auth_payload.pop("sessionToken", None)
                auth_payload["session"] = session_value
                if uid:
                    auth_payload["uid"] = int(uid) if uid.isdigit() else uid
                auth_payload.setdefault("isDemo", int(demo_flag or "1"))
                auth_payload.setdefault("platform", int(platform or "2"))
            else:
                # The read-only market socket accepts a raw session token, but the
                # broker bridge requires the full serialized Socket.IO AUTH frame.
                session_value = credential
                if not uid:
                    raise RuntimeError("Для DEMO-брокера нужен POCKET_OPTION_UID из того же AUTH.")
                auth_payload = {
                    "session": session_value,
                    "isDemo": int(demo_flag or "1"),
                    "uid": int(uid) if uid.isdigit() else uid,
                    "platform": int(platform or "2"),
                }
            if not session_value or not auth_payload.get("uid"):
                raise ValueError()
            credential = "42" + json.dumps(["auth", auth_payload], separators=(",", ":"))
        except RuntimeError:
            raise
        except Exception:
            raise RuntimeError("Не удалось собрать полный AUTH SSID для DEMO-брокера. Проверь session и UID.") from None

        try:
            from BinaryOptionsToolsV2.pocketoption import PocketOption
            BROKER_CLIENT = PocketOption(credential)

            # BinaryOptionsToolsV2 establishes its sync client on a background
            # loop. Give the handshake time to finish before checking status.
            deadline = time.monotonic() + 15
            connected = False
            ssid_valid = False
            while time.monotonic() < deadline:
                try:
                    connected = bool(BROKER_CLIENT.is_connected())
                    ssid_valid = bool(BROKER_CLIENT.is_ssid_valid())
                except Exception:
                    connected = False
                    ssid_valid = False
                if connected and ssid_valid:
                    break
                time.sleep(0.5)

            if not connected or not ssid_valid:
                raise RuntimeError(
                    "Pocket Option не подтвердил соединение/SSID за 15 секунд."
                )

            demo_confirmed = BROKER_CLIENT.is_demo() is True
            if not demo_confirmed:
                raise RuntimeError(
                    "Pocket Option не подтвердил DEMO-счёт. Брокерский клиент закрывается; ордера запрещены."
                )

            logger = app.logger
            logger.warning(
                "NOVA broker bridge ready: connected=%s ssid_valid=%s demo_confirmed=%s",
                connected, ssid_valid, demo_confirmed
            )
            return BROKER_CLIENT
        except Exception as exc:
            if BROKER_CLIENT is not None:
                try:
                    BROKER_CLIENT.close()
                except Exception:
                    pass
            BROKER_CLIENT = None
            raise RuntimeError("Брокерский коннектор не готов: " + str(exc)[:220]) from None


def normalize_assets(raw):
    """Keep active OTC instruments from Pocket Option and regular currency pairs."""
    result = []
    currencies = {
        "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD",
        "CNY", "HKD", "SGD", "TRY", "ZAR", "MXN", "NOK", "SEK",
        "PLN", "RUB", "THB", "HUF", "CZK", "ILS"
    }
    if isinstance(raw, dict):
        raw = raw.get("assets", raw.get("items", raw.get("data", [])))
    for item in raw or []:
        if isinstance(item, str):
            symbol, name, active, payout = item, item, True, None
        elif isinstance(item, dict):
            symbol = str(item.get("symbol") or item.get("asset") or item.get("code")
                         or item.get("ticker") or item.get("name") or "").strip()
            name = str(item.get("name") or item.get("title") or symbol).strip()
            active = item.get("is_active", item.get("active", item.get("enabled", item.get("isEnabled", True))))
            payout = item.get("payout", item.get("profitability"))
        elif isinstance(item, (list, tuple)) and len(item) >= 3:
            symbol = str(item[1] or "").strip()
            name = str(item[2] or symbol).strip()
            active = True
            payout = item[5] if len(item) > 5 else None
        else:
            continue
        if active is False or str(active).lower() in ("0", "false", "closed", "inactive"):
            continue
        # Preserve Pocket Option's exact OTC suffix casing (commonly _otc).
        # The websocket normalizer maps known OTC aliases to the broker's canonical key.
        raw_symbol = symbol.strip().replace("/", "")
        upper_symbol = raw_symbol.upper()
        is_otc = ("OTC" in upper_symbol or "OTC" in name.upper())
        compact = upper_symbol.replace("_", "").replace("#", "")
        if is_otc:
            normalized = raw_symbol.replace("#", "")
            if not normalized:
                continue
            asset_type = "OTC"
        else:
            normalized = compact
            if len(normalized) != 6 or normalized[:3] not in currencies or normalized[3:] not in currencies:
                continue
            asset_type = "FOREX"
        try:
            payout = int(float(payout)) if payout is not None else None
        except (TypeError, ValueError):
            payout = None
        result.append({"symbol": normalized, "name": name, "assetType": asset_type,
                       "open": True, "payout": payout})
    unique = {x["symbol"]: x for x in result}
    return sorted(unique.values(), key=lambda x: x["name"].casefold())



def tradingview_forex_catalog(force=False):
    """Read the public TradingView Forex screener and return its FX pair universe."""
    now = time.time()
    with TV_FOREX_LOCK:
        if not force and TV_FOREX_CACHE["until"] > now:
            return TV_FOREX_CACHE["items"]
    payload = {
        "filter": [],
        "options": {"lang": "en"},
        "symbols": {"query": {"types": []}},
        "columns": ["name", "description"],
        "sort": {"sortBy": "name", "sortOrder": "asc"},
        "range": [0, 1000]
    }
    request = urllib.request.Request(
        "https://scanner.tradingview.com/forex/scan",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 NOVA-Forex-Screener/1.0"
        },
        method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError("TradingView Forex screener недоступен: " + str(exc)[:180]) from None
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("TradingView не вернул список Forex-инструментов.")
    currencies = {
        "USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD",
        "CNY", "HKD", "SGD", "TRY", "ZAR", "MXN", "NOK", "SEK",
        "PLN", "RUB", "THB", "HUF", "CZK", "ILS"
    }
    catalog = {}
    for row in rows:
        try:
            tv_symbol = str(row.get("s") or "").strip()
            values = row.get("d") or []
            pair = str(values[0] or tv_symbol.split(":")[-1]).upper().replace("/", "")
            pair = pair.replace("_", "")
            if len(pair) != 6 or pair[:3] not in currencies or pair[3:] not in currencies:
                continue
            description = str(values[1] or pair)
            catalog.setdefault(pair, {
                "symbol": pair, "name": description, "assetType": "FOREX",
                "tradingviewSymbol": tv_symbol, "marketSource": "TradingView"
            })
        except (IndexError, TypeError, ValueError):
            continue
    if not catalog:
        raise RuntimeError("В ответе TradingView не найдено валютных пар Forex.")
    with TV_FOREX_LOCK:
        TV_FOREX_CACHE.update({"until": now + 600, "items": catalog})
    return catalog


def markets(force=False):
    """Combine TradingView Forex pairs with all active OTC instruments from Pocket Option."""
    now = time.time()
    with MARKETS_LOCK:
        if not force and MARKETS_CACHE["until"] > now:
            return MARKETS_CACHE["items"]
    broker_items = normalize_assets(get_client().active_assets())
    if not broker_items:
        raise RuntimeError("Pocket Option не вернул активные рынки Forex/OTC.")
    # OTC is a separate broker catalogue: a TradingView outage must not hide it.
    try:
        tv_catalog = tradingview_forex_catalog(force=force)
    except RuntimeError as exc:
        app.logger.warning("TradingView Forex catalogue unavailable; keeping Pocket Option OTC: %s", str(exc)[:180])
        tv_catalog = {}
    items = []
    for broker_item in broker_items:
        if broker_item["assetType"] == "OTC":
            items.append({
                **broker_item,
                "marketSource": "Pocket Option",
                "quoteSource": "Pocket Option"
            })
            continue
        tv_item = tv_catalog.get(broker_item["symbol"])
        if not tv_item:
            continue
        items.append({
            **broker_item,
            "name": tv_item["name"],
            "assetType": "FOREX",
            "tradingviewSymbol": tv_item["tradingviewSymbol"],
            "marketSource": "TradingView",
            "quoteSource": "Pocket Option"
        })
    if not items:
        raise RuntimeError("TradingView Forex-пары и OTC-каталог Pocket Option не дали доступных рынков.")
    items.sort(key=lambda x: (x["assetType"] != "FOREX", x["name"].casefold()))
    with MARKETS_LOCK:
        MARKETS_CACHE.update({"until": now + 90, "items": items})
    return items



def _timestamp(value):
    if isinstance(value, (int, float)):
        return int(value / 1000) if value > 10**12 else int(value)
    if isinstance(value, str):
        try:
            return int(float(value))
        except ValueError:
            return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    return int(time.time())


def normalize_candle(c):
    stamp = _timestamp(c.get("time", c.get("timestamp", 0)))
    return {
        "time": stamp,
        "open": float(c["open"]), "high": float(c["high"]),
        "low": float(c["low"]), "close": float(c["close"]),
        "volume": float(c.get("volume") or 0)
    }


def aggregate(rows, seconds):
    buckets = {}
    for c in rows:
        stamp = int(c["time"])
        start = (stamp // seconds) * seconds
        b = buckets.get(start)
        if b is None:
            buckets[start] = {
                "time": start, "open": c["open"], "high": c["high"],
                "low": c["low"], "close": c["close"],
                "volume": c.get("volume", 0), "_last": stamp
            }
        else:
            b["high"] = max(b["high"], c["high"])
            b["low"] = min(b["low"], c["low"])
            if stamp >= b["_last"]:
                b["close"] = c["close"]
                b["_last"] = stamp
            b["volume"] += c.get("volume", 0)
    out = []
    for b in sorted(buckets.values(), key=lambda x: x["time"]):
        b.pop("_last", None)
        out.append(b)
    return out


def get_candles(symbol, interval, count=240, deep=False):
    if interval not in TIMEFRAMES:
        raise ValueError("Неподдерживаемый таймфрейм.")
    available = {x["symbol"] for x in markets()}
    if symbol not in available:
        raise ValueError("Актив отсутствует в каталоге Forex/OTC Pocket Option.")
    seconds = TIMEFRAMES[interval]
    key = (symbol, interval, count, bool(deep))
    now = time.time()
    with CACHE_LOCK:
        cached = CANDLE_CACHE.get(key)
        if cached and cached[0] > now:
            return cached[1]
    client = get_client()
    if seconds < 60:
        # Build short-timeframe candles only from actual Pocket Option live ticks.
        # This is not a synthetic interpolation: each OHLC value is derived from
        # broker tick prices and timestamps. Historical short candles are not
        # available from this feed, so the scanner waits until enough real ticks
        # have accumulated instead of blocking on unsupported history requests.
        tick_rows = client.ticks(symbol, limit=5000)
        buckets = {}
        for tick in tick_rows or []:
            try:
                stamp, price = float(tick[0]), float(tick[1])
                if stamp > 10**12:
                    stamp /= 1000
                if stamp <= 0 or stamp > now + 2 or price <= 0:
                    continue
                bucket = int(stamp) // seconds * seconds
                item = buckets.get(bucket)
                if item is None:
                    buckets[bucket] = {
                        "time": bucket, "open": price, "high": price,
                        "low": price, "close": price, "volume": 1
                    }
                else:
                    item["high"] = max(item["high"], price)
                    item["low"] = min(item["low"], price)
                    item["close"] = price
                    item["volume"] += 1
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
        current_bucket = int(now) // seconds * seconds
        result = [buckets[k] for k in sorted(buckets) if k < current_bucket]
        result = result[-count:]
    else:
        # Use broker-native M1/M5 candles; larger intervals are aggregated from broker M1.
        base_period = 300 if seconds >= 300 and seconds % 300 == 0 else 60
        base_count = min(1500, max(count * (seconds // base_period + 3), 240))
        # Use the same authenticated, read-only Pocket Option market socket as
        # the live chart. The order-capable DEMO bridge may return only a single
        # candle on some broker history requests; it remains isolated to order execution.
        raw = get_client().candles(symbol, base_period, base_count, deep=deep)
        rows = [normalize_candle(c) for c in raw or []]
        rows.sort(key=lambda x: x["time"])
        result = rows if seconds == base_period else aggregate(rows, seconds)
    result = result[-count:]
    if len(result) < 30:
        raise RuntimeError(
            "Недостаточно реальных свечей от Pocket Option для анализа (" +
            str(len(result)) + "). Возможно, Forex-рынок закрыт или брокер ограничил историю."
        )
    with CACHE_LOCK:
        CANDLE_CACHE[key] = (now + (2 if seconds < 60 else 8), result)
    return result


def ema(values, period):
    alpha = 2 / (period + 1)
    out, current = [], None
    for value in values:
        current = value if current is None else alpha * value + (1 - alpha) * current
        out.append(current)
    return out


def rsi(values, period=14):
    out = [50.0] * len(values)
    if len(values) <= period:
        return out
    gains = [max(values[i] - values[i-1], 0) for i in range(1, len(values))]
    losses = [max(values[i-1] - values[i], 0) for i in range(1, len(values))]
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    for i in range(period, len(values)):
        if i > period:
            avg_g = (avg_g * (period - 1) + gains[i-1]) / period
            avg_l = (avg_l * (period - 1) + losses[i-1]) / period
        out[i] = 100 if avg_l == 0 and avg_g else 50 if avg_l == avg_g == 0 else 100 - 100 / (1 + avg_g / avg_l)
    return out


def analyze_rows(rows):
    """Use the same 50-factor confluence engine for terminal, scanner and auto-agent."""
    from nova_auto_agent import DemoAutoAgent

    result = DemoAutoAgent._quality_signal(rows)
    closes = [float(x["close"]) for x in rows]

    def ema_series(values, period):
        alpha = 2.0 / (period + 1.0)
        out, current = [], None
        for value in values:
            current = value if current is None else alpha * value + (1.0 - alpha) * current
            out.append(current)
        return out

    e9, e21, e50 = ema_series(closes, 9), ema_series(closes, 21), ema_series(closes, 50)
    e12, e26 = ema_series(closes, 12), ema_series(closes, 26)
    macd_series = [x-y for x, y in zip(e12, e26)]
    macd_signal = ema_series(macd_series, 9)[-1]
    votes = int(result.get("buy_votes", 0)) - int(result.get("sell_votes", 0))
    reasons = [result.get("reason", "Нет подтверждения.")]
    reasons.append(
        "Факторы: " + str(result.get("available_factors", 0)) + "/50 доступны; " +
        str(result.get("buy_votes", 0)) + " BUY / " +
        str(result.get("sell_votes", 0)) + " SELL."
    )
    return {
        "signal": result.get("signal", "WAIT"),
        "score": votes,
        "strength": int(result.get("quality_score", 0)),
        "quality_score": int(result.get("quality_score", 0)),
        "indicator_count": result.get("indicator_count", 50),
        "available_factors": result.get("available_factors", 0),
        "indicator_available": result.get("indicator_available", 0),
        "ta_available": result.get("ta_available", 0),
        "indicator_buy_votes": result.get("indicator_buy_votes", 0),
        "indicator_sell_votes": result.get("indicator_sell_votes", 0),
        "ta_buy_votes": result.get("ta_buy_votes", 0),
        "ta_sell_votes": result.get("ta_sell_votes", 0),
        "extension_atr": result.get("extension_atr"),
        "buy_votes": result.get("buy_votes", 0),
        "sell_votes": result.get("sell_votes", 0),
        "neutral_votes": result.get("neutral_votes", 0),
        "unavailable_factors": result.get("unavailable_factors", 50),
        "factors": result.get("factors", []),
        "price": closes[-1],
        "rsi": result.get("rsi"),
        "adx": result.get("adx"),
        "ema9": e9[-1], "ema21": e21[-1], "ema50": e50[-1],
        "macd": macd_series[-1], "macdSignal": macd_signal,
        "reasons": reasons,
        "candleTime": result.get("candleTime")
    }


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/api/health")
def health():
    try:
        client = get_client()
        return jsonify({
            "status": "connected" if client.is_connected() else "disconnected",
            "provider": "Pocket Option WebSocket • read-only market feed",
            "marketFeedReady": bool(client.is_connected()),
            "socketAuthAck": bool(getattr(client, "authenticated", False)),
            "accountDemoVerified": None,
            "venue": "TradingView Forex · Pocket Option tradable pairs",
            "time": datetime.now(timezone.utc).isoformat()
        })
    except Exception as exc:
        return jsonify({"status": "disconnected", "provider": "Pocket Option WebSocket", "error": str(exc)[:300]}), 503


@app.get("/api/bootstrap")
def bootstrap():
    try:
        items = markets(force=request.args.get("refresh") == "1")
        client = get_client()
        return jsonify({
            "status": "connected", "venue": "TradingView Forex + Pocket Option OTC",
            "provider": "TradingView Forex screener (when available) + Pocket Option Forex/OTC quotes",
            "marketListSource": "TradingView Forex + Pocket Option OTC", "quoteSource": "Pocket Option",
            "count": len(items), "forexCount": sum(x.get("assetType") == "FOREX" for x in items), "otcCount": sum(x.get("assetType") == "OTC" for x in items), "symbols": items,
            "timeframes": list(TIMEFRAMES.keys()),
            "serverTime": client.get_server_time()
        })
    except Exception as exc:
        app.logger.exception("NOVA bootstrap failed: %s", type(exc).__name__)
        return jsonify({"status": "disconnected", "error": str(exc)[:350]}), 503


@app.get("/api/candles")
def candles_api():
    try:
        symbol = request.args.get("symbol", "")
        interval = request.args.get("interval", "1m")
        requested_count = min(1500, max(60, int(request.args.get("count", 240))))
        deep = request.args.get("deep", "0").strip().lower() in ("1", "true", "yes")
        rows = get_candles(symbol, interval, requested_count, deep=deep)
        return jsonify({
            "symbol": symbol, "interval": interval, "candles": rows,
            "requestedCount": requested_count, "returnedCount": len(rows),
            "deepHistory": deep, "lastPrice": rows[-1]["close"],
            "provider": "Pocket Option WebSocket",
            "updatedAt": datetime.now(timezone.utc).isoformat()
        })
    except Exception as exc:
        return jsonify({"error": str(exc)[:350]}), 400


@app.get("/api/stream")
def stream_api():
    symbol = request.args.get("symbol", "")
    interval = request.args.get("interval", "1m")
    if interval not in TIMEFRAMES:
        return jsonify({"error": "Неподдерживаемый таймфрейм."}), 400
    market_info = next((x for x in markets() if x["symbol"] == symbol), None)
    if market_info is None:
        return jsonify({"error": "Актив отсутствует в каталоге Forex/OTC Pocket Option."}), 400

    def generate():
        try:
            seconds = TIMEFRAMES[interval]
            last_signature = None
            last_heartbeat = time.monotonic()
            # Use the same broker-native candle loader as analysis and the DEMO agent.
            # Keep the browser EventSource alive even when the current candle has not changed.
            while True:
                rows = get_candles(symbol, interval, 240)
                rows = sorted(
                    (normalize_candle(row) for row in (rows or [])),
                    key=lambda row: row["time"]
                )
                now = time.time()
                closed_rows = [row for row in rows if row["time"] + seconds <= now]
                live_row = rows[-1] if rows else None
                live_price = live_row["close"] if live_row else None
                chart_rows = rows[-100:]

                signature = (
                    len(rows),
                    live_row["time"] if live_row else None,
                    live_row["close"] if live_row else None
                )
                if signature != last_signature:
                    payload = {
                        "symbol": symbol, "interval": interval,
                        "price": live_price, "candles": chart_rows,
                        "provider": "Pocket Option broker-native candles",
                        "assetType": market_info.get("assetType", "OTC"),
                        "marketSource": market_info.get("marketSource", "Pocket Option"),
                        "quoteSource": "Pocket Option",
                        "updatedAt": datetime.now(timezone.utc).isoformat()
                    }
                    if len(closed_rows) >= 50:
                        payload.update(analyze_rows(closed_rows))
                        payload["price"] = live_price
                        payload["candles"] = chart_rows
                        payload["payout"] = None
                    else:
                        payload.update({
                            "signal": "WAIT", "strength": 0, "rsi": None,
                            "ema9": None, "ema21": None, "ema50": None,
                            "macd": None, "macdSignal": None,
                            "reasons": [
                                "Получаем закрытые свечи от брокера: " +
                                str(len(closed_rows)) + "/50."
                            ]
                        })
                    yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
                    last_signature = signature
                # SSE comments are ignored by EventSource but reset proxy idle timers.
                if time.monotonic() - last_heartbeat >= 10:
                    yield ": keep-alive\n\n"
                    last_heartbeat = time.monotonic()
                time.sleep(2)
        except GeneratorExit:
            raise
        except Exception as exc:
            message = {"error": str(exc)[:300], "provider": "Pocket Option broker-native candles"}
            yield "event: feed_error\ndata: " + json.dumps(message, ensure_ascii=False) + "\n\n"

    return Response(
        generate(), mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.get("/api/analyze")
def analyze_api():
    try:
        symbol = request.args.get("symbol", "")
        interval = request.args.get("interval", "1m")
        market_info = next((x for x in markets() if x["symbol"] == symbol), None)
        if market_info is None:
            raise ValueError("Актив отсутствует в каталоге Forex/OTC Pocket Option.")
        rows = get_candles(symbol, interval, 240)
        result = analyze_rows(rows)
        result.update({
            "symbol": symbol, "interval": interval, "candles": rows[-100:],
            "provider": "Pocket Option WebSocket",
            "assetType": market_info.get("assetType", "OTC"),
            "marketSource": market_info.get("marketSource", "Pocket Option"),
            "quoteSource": "Pocket Option"
        })
        try:
            result["payout"] = get_client().payout(symbol)
        except Exception:
            result["payout"] = None
        return jsonify(result)
    except Exception as exc:
        return jsonify({"error": str(exc)[:350]}), 400


@app.get("/api/scan")
def scan_api():
    try:
        interval = request.args.get("interval", "1m")
        if interval not in TIMEFRAMES:
            raise ValueError("Неподдерживаемый таймфрейм.")
        items = markets()
        # Process the TradingView Forex catalogue in small HTTP pages. A single 114-asset
        # request can exceed the platform request deadline even when WS is healthy.
        offset = max(0, int(request.args.get("offset", 0)))
        # Keep each HTTP page below the browser/proxy deadline. A broker history
        # request can consume up to 30 seconds; never retry it inside the same page.
        page_size = min(2, max(1, int(request.args.get("limit", 2))))
        seconds = TIMEFRAMES[interval]
        subset = items[offset:offset + page_size]
        results = []

        def scan_one(item):
            last_error = "Свечи брокера недоступны"
            try:
                rows = get_candles(item["symbol"], interval, 300)
                closed_rows = [
                    row for row in rows
                    if int(row["time"]) + seconds <= time.time()
                ]
                if len(closed_rows) < 120:
                    raise RuntimeError(
                        "Недостаточно закрытых свечей для 50-факторного анализа: " + str(len(closed_rows)) + "/120"
                    )
                last_closed = closed_rows[-1]
                age = max(0, time.time() - (int(last_closed["time"]) + seconds))
                max_age = max(90, seconds * 5)
                if age > max_age:
                    raise RuntimeError(
                        "Устаревшие котировки: последняя закрытая свеча старше " +
                        str(int(age)) + " сек."
                    )
                signal = analyze_rows(closed_rows)
                app.logger.info(
                    "NOVA scan asset=%s interval=%s signal=%s votes=%s/%s available=%s candles=%s age_s=%s",
                    item["symbol"], interval, signal.get("signal"),
                    signal.get("buy_votes"), signal.get("sell_votes"),
                    signal.get("available_factors"), len(closed_rows), int(age)
                )
                return {
                    "symbol": item["symbol"], "name": item["name"],
                    "signal": signal["signal"], "strength": signal["strength"],
                    "score": signal["score"], "price": signal["price"],
                    "buy_votes": signal.get("buy_votes"), "sell_votes": signal.get("sell_votes"),
                    "indicator_count": signal.get("indicator_count"),
                    "available_factors": signal.get("available_factors"),
                    "indicator_available": signal.get("indicator_available"),
                    "ta_available": signal.get("ta_available"),
                    "indicator_buy_votes": signal.get("indicator_buy_votes"),
                    "indicator_sell_votes": signal.get("indicator_sell_votes"),
                    "ta_buy_votes": signal.get("ta_buy_votes"),
                    "ta_sell_votes": signal.get("ta_sell_votes"),
                    "extension_atr": signal.get("extension_atr"),
                    "neutral_votes": signal.get("neutral_votes"),
                    "unavailable_factors": signal.get("unavailable_factors"),
                    "factors": signal.get("factors", []),
                    "payout": item.get("payout"),
                    "candle_time": signal["candleTime"],
                    "candle_age_seconds": round(age),
                    "candles": len(closed_rows),
                    "reasons": signal["reasons"]
                }
            except Exception as exc:
                last_error = str(exc)[:140]
                app.logger.warning(
                    "NOVA scan no_data asset=%s interval=%s error=%s",
                    item["symbol"], interval, last_error
                )
            return {
                "symbol": item["symbol"], "name": item["name"],
                "signal": "NO_DATA", "strength": 0, "error": last_error
            }

        # A failed asset is isolated as NO_DATA; it cannot abort the whole scan.
        workers = min(len(subset) or 1, 2)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(scan_one, item) for item in subset]
            for future in as_completed(futures):
                results.append(future.result())

        results.sort(key=lambda x: (
            x["signal"] not in ("BUY", "SELL"),
            -x.get("strength", 0),
            -x.get("score", 0)
        ))
        wait_rows = [x for x in results if x["signal"] == "WAIT"]
        no_data_rows = [x for x in results if x["signal"] == "NO_DATA"]
        score_distribution = {}
        for row in wait_rows:
            score_key = str(row.get("score", 0))
            score_distribution[score_key] = score_distribution.get(score_key, 0) + 1
        wait_examples = [{
            "symbol": x["symbol"], "score": x.get("score", 0),
            "strength": x.get("strength", 0), "reasons": x.get("reasons", [])
        } for x in sorted(wait_rows, key=lambda x: abs(x.get("score", 0)), reverse=True)[:8]]
        no_data_examples = [{
            "symbol": x["symbol"], "error": x.get("error", "Нет данных")
        } for x in no_data_rows[:8]]
        app.logger.info(
            "NOVA scan page interval=%s offset=%s returned=%s buy=%s sell=%s wait=%s no_data=%s total=%s",
            interval, offset, len(results),
            sum(x["signal"] == "BUY" for x in results),
            sum(x["signal"] == "SELL" for x in results),
            len(wait_rows), len(no_data_rows), len(items)
        )
        return jsonify({
            "scanned": len(results), "total": len(items),
            "buy": sum(x["signal"] == "BUY" for x in results),
            "sell": sum(x["signal"] == "SELL" for x in results),
            "wait": len(wait_rows), "no_data": len(no_data_rows),
            "signals": sum(x["signal"] in ("BUY", "SELL") for x in results),
            "score_distribution": score_distribution,
            "wait_examples": wait_examples, "no_data_examples": no_data_examples,
            "interval": interval, "freshness_checked": True,
            "offset": offset, "next_offset": offset + len(subset),
            "has_more": offset + len(subset) < len(items),
            "results": results, "provider": "Pocket Option WebSocket", "marketListSource": "TradingView Forex + Pocket Option OTC"
        })
    except Exception as exc:
        return jsonify({"error": str(exc)[:350]}), 503



# --- NOVA demo-only automatic execution ---
from nova_auto_agent import agent

agent.configure(get_broker_client, markets, get_candles, analyze_rows)

@app.get("/api/agent/status")
def agent_status():
    state = agent.snapshot()

    # Data feed and order-capable broker bridge are separate connections.
    # Report their states independently so the UI can identify the failing layer.
    data_client = CLIENT
    data_connected = False
    if data_client is not None:
        try:
            data_connected = bool(data_client.is_connected() and data_client.is_responsive(90))
        except Exception:
            data_connected = False
    state["market_data_connected"] = data_connected
    state["market_data_status"] = "CONNECTED" if data_connected else "DISCONNECTED"

    try:
        client = get_broker_client()
        state["broker_connected"] = bool(client.is_connected())
        state["demo_confirmed"] = client.is_demo() is True
        state["account_mode"] = "DEMO" if state["demo_confirmed"] else "NOT_DEMO"
        state["broker_status"] = "DEMO_CONFIRMED" if state["demo_confirmed"] else "CONNECTED_NOT_DEMO"
        state["connection_error"] = None
    except Exception as exc:
        state["broker_connected"] = False
        state["demo_confirmed"] = False
        state["account_mode"] = "UNAVAILABLE"
        state["broker_status"] = "BROKER_UNAVAILABLE"
        state["connection_error"] = str(exc)[:240]
        app.logger.warning("NOVA broker status unavailable: %s", str(exc)[:220])
    return jsonify(state)

@app.get("/api/agent/history.json")
def agent_history_export():
    # Export only settled DEMO trades; no credentials or broker session data.
    history = agent._stats_store.history(limit=5000)
    payload = json.dumps(history, ensure_ascii=False, indent=2)
    return Response(
        payload,
        mimetype="application/json",
        headers={"Content-Disposition": 'attachment; filename="nova-demo-trade-history.json"'}
    )

@app.post("/api/agent/start")
def agent_start():
    control_key = os.environ.get("NOVA_AGENT_CONTROL_KEY", "").strip()
    supplied_key = request.headers.get("X-NOVA-Agent-Key", "")
    if not control_key or not hmac.compare_digest(supplied_key, control_key):
        return jsonify({"ok": False, "error": "Укажи правильный ключ управления NOVA; он задаётся в Render Environment."}), 403
    body = request.get_json(silent=True) or {}
    try:
        state = agent.start(
            str(body.get("asset") or "AUTO"),
            str(body.get("timeframe") or "AUTO"),
            stake=body.get("stake", 1.0),
            auto_select=bool(body.get("auto_select", True)),
            max_trades=body.get("max_trades", 5),
            profit_target=body.get("profit_target", 5.0),
            selected_timeframes=body.get("selected_timeframes")
        )
        return jsonify({"ok": True, "agent": state})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)[:300], "agent": agent.snapshot()}), 400

@app.post("/api/agent/stop")
def agent_stop():
    control_key = os.environ.get("NOVA_AGENT_CONTROL_KEY", "").strip()
    supplied_key = request.headers.get("X-NOVA-Agent-Key", "")
    if not control_key or not hmac.compare_digest(supplied_key, control_key):
        return jsonify({"ok": False, "error": "Укажи правильный ключ управления NOVA."}), 403
    return jsonify({"ok": True, "agent": agent.stop("Остановлено пользователем.")})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
