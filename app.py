import os
import re
import json
import math
import time
import threading
import urllib.request
from collections import OrderedDict
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

from flask import Flask, jsonify, render_template, request, Response

from signal_outcomes import SignalOutcomeTracker
from signal_accuracy import walk_forward_validate, attach_payout_metrics
from disk_maintenance import disk_usage_snapshot, maintain_disk
from news_guard import apply_news_guard, get_news_status

app = Flask(__name__)
_DISK_GUARD_LOCK = threading.Lock()
_LAST_DISK_GUARD_RUN = 0.0


@app.before_request
def periodic_disk_guard():
    """Check disk pressure at most once per 5 minutes per process."""
    # Keep the platform liveness endpoint independent of disk I/O. Render's
    # health-check budget is only a few seconds and must remain responsive
    # while historical validation or broker requests are using worker threads.
    if request.path == "/healthz":
        return None
    global _LAST_DISK_GUARD_RUN
    now = time.time()
    if now - _LAST_DISK_GUARD_RUN < 300:
        return None
    with _DISK_GUARD_LOCK:
        if now - _LAST_DISK_GUARD_RUN < 300:
            return None
        _LAST_DISK_GUARD_RUN = now
        try:
            result = maintain_disk()
            disk = result["disk"]
            if disk["warning"]:
                app.logger.warning(
                    "Disk usage warning: %.1f%% used; safe temp cleanup removed %s files.",
                    disk["used_percent"], result["cleanup"]["removed_files"]
                )
        except Exception as exc:
            app.logger.warning("Disk guard failed safely: %s", type(exc).__name__)
    return None


# Pocket Option integration: read-only market data and directional signals only.
TIMEFRAMES = {
    "3s": 3, "5s": 5, "10s": 10, "15s": 15, "30s": 30,
    "1m": 60, "2m": 120, "3m": 180, "5m": 300, "10m": 600,
    "15m": 900, "20m": 1200, "30m": 1800,
    "1h": 3600, "2h": 7200, "3h": 10800, "4h": 14400, "5h": 18000
}

def validation_history_limit(interval):
    """Request the deepest bounded broker history available for walk-forward validation."""
    seconds = TIMEFRAMES[interval]
    cooldown_bars = max(1, (seconds + 60 + seconds - 1) // seconds)
    if seconds >= 60:
        # The previous 218-candle floor left only ~98 OOS bars after warm-up,
        # making 30 resolved trades impossible for many modes. Request up to
        # 1600 real broker candles; get_candles still applies provider/page caps.
        return 1600
    # Sub-minute frames depend on the broker's real tick-history buffer.
    # Preserve the cooldown-aware request budget; never fabricate missing bars.
    return min(1600, max(218, cooldown_bars * 90))
CLIENT = None
CLIENT_LOCK = threading.RLock()
MARKETS_CACHE = {"until": 0, "items": []}
TV_FOREX_CACHE = {"until": 0, "items": {}}
TV_FOREX_LOCK = threading.Lock()
MARKETS_LOCK = threading.Lock()
# Keep recent chart responses only. This bounds memory even when users switch
# through many assets/timeframes during a long-running process.
CANDLE_CACHE_MAX_ITEMS = 32
CANDLE_CACHE = OrderedDict()
CACHE_LOCK = threading.Lock()
SHORT_HISTORY_LOCK = threading.Lock()
SHORT_HISTORY_REQUESTS = {}
SHORT_HISTORY_DEEP_REQUESTS = {}
SHORT_HISTORY_MAX_ITEMS = 256
SHORT_HISTORY_TTL_SECONDS = 3600
SHORT_HISTORY_DEEP_INTERVAL_SECONDS = 60
# Outcome snapshots use bounded local ephemeral storage; deploys may reset the file.
OUTCOME_TRACKER = SignalOutcomeTracker(os.environ.get("NOVA_OUTCOME_PATH", "/tmp/pocket_option_signal_outcomes.json"))

ANALYSIS_MODE_RULES = {
    # These are entry filters, not claims about win probability. Every mode still
    # uses the same causal 50-factor engine and must pass independent OOS validation.
    "scalping": {"quality": 50, "factors": 20, "min_adx": 0, "trend_alignment": False, "max_extension_atr": 2.5},
    "trend": {"quality": 65, "factors": 30, "min_adx": 18, "trend_alignment": True, "max_extension_atr": 2.25},
    "safe": {"quality": 85, "factors": 40, "min_adx": 22, "trend_alignment": True, "max_extension_atr": 2.0},
    "sniper": {"quality": 92, "factors": 40, "min_adx": 25, "trend_alignment": True, "max_extension_atr": 1.5},
}


def apply_analysis_mode(signal, mode):
    """Apply the selected UI mode consistently to scanner results."""
    mode = str(mode or "scalping").strip().lower()
    if mode not in ANALYSIS_MODE_RULES:
        raise ValueError("Неизвестный режим анализа.")
    result = dict(signal)
    rule = ANALYSIS_MODE_RULES[mode]
    quality_value = result.get("quality_score")
    if quality_value is None:
        quality_value = result.get("strength", 0)

    def safe_gate_integer(value, minimum, maximum):
        """Accept only finite, integral, in-range metadata; fail closed otherwise."""
        try:
            number = float(value or 0)
            if (not math.isfinite(number) or not number.is_integer()
                    or number < minimum or number > maximum):
                return 0
            return int(number)
        except (TypeError, ValueError, OverflowError):
            return 0

    quality = safe_gate_integer(quality_value, 0, 100)
    available = safe_gate_integer(result.get("available_factors"), 0, 50)
    result["mode"] = mode
    result["mode_rules"] = dict(rule)
    failures = []
    if result.get("signal") in ("BUY", "SELL"):
        if quality < rule["quality"] or available < rule["factors"]:
            failures.append(
                "качество " + str(quality) + "/100 (нужно " + str(rule["quality"]) +
                "), факторов " + str(available) + "/50 (нужно " + str(rule["factors"]) + ")"
            )

        def finite_metric(key):
            try:
                value = float(result.get(key))
                return value if math.isfinite(value) else None
            except (TypeError, ValueError, OverflowError):
                return None

        adx = finite_metric("adx")
        if adx is None or adx < rule["min_adx"]:
            failures.append("ADX " + (str(round(adx, 2)) if adx is not None else "недоступен") +
                            " (минимум " + str(rule["min_adx"]) + ")")
        extension = finite_metric("extension_atr")
        if extension is None or extension < 0 or extension > rule["max_extension_atr"]:
            failures.append("удаление от средней " +
                            (str(round(extension, 2)) if extension is not None else "недоступно") +
                            " ATR (максимум " + str(rule["max_extension_atr"]) + ")")
        if rule["trend_alignment"]:
            trend_state = str(result.get("trendState") or "").upper()
            expected = "UP" if result.get("signal") == "BUY" else "DOWN"
            if trend_state != expected:
                failures.append("тренд не подтверждает направление " + expected)

    if failures:
        result["signal"] = "WAIT"
        reason = "Фильтр режима " + mode + ": " + "; ".join(failures) + ". Сигнал заблокирован — WAIT."
        result["reasons"] = list(result.get("reasons") or []) + [reason]
        result["mode_guard_reason"] = reason
    else:
        result["mode_guard_reason"] = None
    return result


def _get_cached_candles(key, now):
    with CACHE_LOCK:
        expired = [cache_key for cache_key, (expires, _) in CANDLE_CACHE.items()
                   if expires <= now]
        for cache_key in expired:
            CANDLE_CACHE.pop(cache_key, None)
        cached = CANDLE_CACHE.get(key)
        if cached is None:
            return None
        CANDLE_CACHE.move_to_end(key)
        return cached[1]


def _store_cached_candles(key, rows, expires_at):
    with CACHE_LOCK:
        CANDLE_CACHE.pop(key, None)
        CANDLE_CACHE[key] = (expires_at, rows)
        while len(CANDLE_CACHE) > CANDLE_CACHE_MAX_ITEMS:
            CANDLE_CACHE.popitem(last=False)


def _prune_short_history_requests(now):
    for cache in (SHORT_HISTORY_REQUESTS, SHORT_HISTORY_DEEP_REQUESTS):
        expired = [symbol for symbol, requested_at in cache.items()
                   if now - requested_at >= SHORT_HISTORY_TTL_SECONDS]
        for symbol in expired:
            cache.pop(symbol, None)
        while len(cache) > SHORT_HISTORY_MAX_ITEMS:
            cache.pop(next(iter(cache)), None)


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
        current_url = os.environ.get("POCKET_OPTION_CURRENT_URL", "").strip() or None
        ws_url = os.environ.get("POCKET_OPTION_WS_URL", "").strip() or None
        if not credential:
            raise RuntimeError(
                "Добавь sessionToken (или session) из браузерного AUTH в POCKET_OPTION_SSID. "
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
                os.environ["POCKET_OPTION_AUTH_FORMAT"] = "sessionToken" if auth.get("sessionToken") and not auth.get("session") else "session"
                if auth.get("isChart") is not None:
                    os.environ["POCKET_OPTION_IS_CHART"] = str(auth["isChart"])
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
                raise RuntimeError("AUTH-пакет не распознан. Нужны поля sessionToken (или session) и uid.") from None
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

def broker_payout_for_market(symbol, market_info):
    """Prefer a live broker payout; fall back only to payout from PO's own catalogue."""
    try:
        payout = get_client().payout(symbol)
    except Exception:
        payout = None
    if payout is None and isinstance(market_info, dict):
        payout = market_info.get("payout")
    return payout


def _validated_live_quote(quote, max_age=30, now=None):
    """Defensively validate a broker quote even if a client adapter misbehaves."""
    if not isinstance(quote, dict):
        return None
    current = time.time() if now is None else float(now)
    try:
        stamp = float(quote.get("time"))
        price = float(quote.get("price"))
        age = current - stamp
        maximum_age = float(max_age)
    except (TypeError, ValueError, OverflowError):
        return None
    if (not math.isfinite(current) or not math.isfinite(stamp) or
            not math.isfinite(price) or not math.isfinite(age) or
            not math.isfinite(maximum_age) or stamp <= 0 or price <= 0 or
            maximum_age < 0 or age < -2 or age > maximum_age):
        return None
    return {
        "time": stamp, "price": price,
        "ageSeconds": round(max(0.0, age), 2), "stale": False,
    }


def get_fresh_quote(symbol, max_age=30, allow_stale=False):
    """Return a real Pocket Option tick only after a second freshness check."""
    client = get_client()
    if not hasattr(client, "latest_tick"):
        return None
    quote = _validated_live_quote(client.latest_tick(symbol, max_age=max_age), max_age=max_age)
    if quote is not None:
        return quote
    if hasattr(client, "ticks"):
        client.ticks(symbol, limit=1)
    quote = _validated_live_quote(client.latest_tick(symbol, max_age=max_age), max_age=max_age)
    if quote is not None:
        return quote
    if allow_stale and hasattr(client, "ticks_for"):
        buffered = client.ticks_for(symbol, limit=getattr(client, "TICK_BUFFER_MAX_PER_SYMBOL", 5000))
        valid = []
        now = time.time()
        for row in buffered or []:
            try:
                stamp, price = float(row[0]), float(row[1])
                if math.isfinite(stamp) and math.isfinite(price) and 0 < price and 0 < stamp <= now + 2:
                    valid.append((stamp, price))
            except (TypeError, ValueError, IndexError, OverflowError):
                continue
        if valid:
            stamp, price = max(valid, key=lambda row: row[0])
            age = max(0.0, now - stamp)
            return {"time": stamp, "price": price, "ageSeconds": round(age, 2), "stale": True}
    return None


def normalize_assets(raw):
    """Keep the complete active Pocket Option instrument catalogue."""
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
        elif len(compact) == 6 and compact[:3] in currencies and compact[3:] in currencies:
            normalized = compact
            asset_type = "FOREX"
        else:
            # Keep the broker's full instrument catalogue, not only FX and OTC.
            # These are still Pocket Option symbols and are quoted only from its feed.
            normalized = raw_symbol.replace("#", "")
            if not normalized:
                continue
            market_text = (upper_symbol + " " + name.upper()).replace("_", " ")
            if any(token in market_text for token in ("BTC", "ETH", "LTC", "XRP", "ADA", "DOGE", "SOL", "BNB", "CRYPTO", "BITCOIN", "ETHEREUM")):
                asset_type = "CRYPTO"
            elif any(token in market_text for token in ("INDEX", "INDICES", "NASDAQ", "DOW", "S&P", "DAX", "FTSE", "NIKKEI", "CAC", "D JONES")):
                asset_type = "INDICES"
            elif any(token in market_text for token in ("GOLD", "SILVER", "OIL", "BRENT", "CRUDE", "COMMODITY", "XAU", "XAG", "WTI")):
                asset_type = "COMMODITIES"
            else:
                asset_type = "STOCKS"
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
    """Combine the broker catalogue with TradingView descriptions for matching Forex pairs."""
    now = time.time()
    with MARKETS_LOCK:
        if not force and MARKETS_CACHE["until"] > now:
            return MARKETS_CACHE["items"]
    broker_items = normalize_assets(get_client().active_assets())
    if not broker_items:
        raise RuntimeError("Pocket Option не вернул активные инструменты.")
    # OTC is a separate broker catalogue: a TradingView outage must not hide it.
    try:
        tv_catalog = tradingview_forex_catalog(force=force)
    except RuntimeError as exc:
        app.logger.warning("TradingView Forex catalogue unavailable; keeping Pocket Option OTC: %s", str(exc)[:180])
        tv_catalog = {}
    items = []
    for broker_item in broker_items:
        if broker_item["assetType"] != "FOREX":
            items.append({
                **broker_item,
                "marketSource": "Pocket Option",
                "quoteSource": "Pocket Option"
            })
            continue
        tv_item = tv_catalog.get(broker_item["symbol"])
        # TradingView is optional metadata enrichment only. Never remove a
        # broker-listed Forex instrument just because the external screener
        # is unavailable or does not recognize that exact broker symbol.
        items.append({
            **broker_item,
            "name": tv_item["name"] if tv_item else broker_item["name"],
            "assetType": "FOREX",
            "tradingviewSymbol": tv_item.get("tradingviewSymbol") if tv_item else None,
            "marketSource": "TradingView" if tv_item else "Pocket Option",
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
    o, h, low, close = (float(c[key]) for key in ("open", "high", "low", "close"))
    volume = float(c.get("volume") or 0)
    if (stamp <= 0 or not all(math.isfinite(value) and value > 0 for value in (o, h, low, close))
            or not math.isfinite(volume) or volume < 0
            or h < max(o, close, low) or low > min(o, close, h)):
        raise ValueError("Broker returned malformed OHLCV candle.")
    return {
        "time": stamp, "open": o, "high": h, "low": low,
        "close": close, "volume": volume
    }


def aggregate(rows, seconds, expected_base_period=None):
    """Aggregate broker candles; optionally reject incomplete lower-timeframe buckets."""
    # De-duplicate and sort before OHLCV construction so late/out-of-order
    # packets cannot alter open/close or double-count broker volume.
    by_timestamp = {}
    for candle in rows:
        try:
            stamp = int(candle["time"])
            by_timestamp[stamp] = candle
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    buckets = {}
    for stamp, candle in sorted(by_timestamp.items()):
        start = (stamp // seconds) * seconds
        b = buckets.get(start)
        if b is None:
            buckets[start] = {
                "time": start, "open": candle["open"], "high": candle["high"],
                "low": candle["low"], "close": candle["close"],
                "volume": candle.get("volume", 0), "_last": stamp,
                "_stamps": [stamp],
            }
        else:
            b["high"] = max(b["high"], candle["high"])
            b["low"] = min(b["low"], candle["low"])
            if stamp >= b["_last"]:
                b["close"] = candle["close"]
                b["_last"] = stamp
            b["volume"] += candle.get("volume", 0)
            b["_stamps"].append(stamp)
    out = []
    for bucket in sorted(buckets.values(), key=lambda x: x["time"]):
        if expected_base_period is not None:
            base = int(expected_base_period)
            if base <= 0 or seconds % base:
                continue
            expected = list(range(bucket["time"], bucket["time"] + seconds, base))
            if bucket["_stamps"] != expected:
                continue
        bucket.pop("_last", None)
        bucket.pop("_stamps", None)
        out.append(bucket)
    return out


def _short_candles_from_ticks(tick_rows, seconds, now):
    """Build closed OHLC bars from actual broker tick timestamps and prices."""
    normalized_ticks = {}
    for tick in tick_rows or []:
        try:
            stamp, price = float(tick[0]), float(tick[1])
            if stamp > 10**12:
                stamp /= 1000
            if (not math.isfinite(stamp) or not math.isfinite(price)
                    or stamp <= 0 or stamp > now + 2 or price <= 0):
                continue
            normalized_ticks[stamp] = price
        except (TypeError, ValueError, IndexError, OverflowError):
            continue

    buckets = {}
    for stamp, price in sorted(normalized_ticks.items()):
        bucket = int(stamp) // seconds * seconds
        item = buckets.get(bucket)
        if item is None:
            buckets[bucket] = {
                "time": bucket, "open": price, "high": price,
                "low": price, "close": price, "volume": 0
            }
        else:
            item["high"] = max(item["high"], price)
            item["low"] = min(item["low"], price)
            item["close"] = price
    current_bucket = int(now) // seconds * seconds
    return [buckets[key] for key in sorted(buckets) if key < current_bucket]


def get_candles(symbol, interval, count=240, deep=False):
    if interval not in TIMEFRAMES:
        raise ValueError("Неподдерживаемый таймфрейм.")
    available = {x["symbol"] for x in markets()}
    if symbol not in available:
        raise ValueError("Актив отсутствует в каталоге Pocket Option.")
    seconds = TIMEFRAMES[interval]
    key = (symbol, interval, count, bool(deep))
    now = time.time()
    cached_rows = _get_cached_candles(key, now)
    if cached_rows is not None:
        return cached_rows
    client = get_client()
    if seconds < 60:
        # Short intervals are built only from real Pocket Option tick history.
        tick_limit = getattr(client, "TICK_BUFFER_MAX_PER_SYMBOL", 12000)
        tick_rows = client.ticks(symbol, limit=tick_limit)

        # A quick one-page probe helps the chart warm up without blocking.
        if len(tick_rows or []) < 2:
            request_history = False
            with SHORT_HISTORY_LOCK:
                _prune_short_history_requests(now)
                last_attempt = SHORT_HISTORY_REQUESTS.get(symbol, 0)
                if now - last_attempt >= 30:
                    SHORT_HISTORY_REQUESTS[symbol] = now
                    _prune_short_history_requests(now)
                    request_history = True
            if request_history:
                try:
                    client.candles(symbol, period=1, count=500, timeout=6)
                except Exception as history_exc:
                    app.logger.info(
                        "Short history unavailable: symbol=%s reason=%s",
                        symbol, str(history_exc)[:120]
                    )
                tick_rows = client.ticks_for(symbol, limit=tick_limit)

        result = _short_candles_from_ticks(tick_rows, seconds, now)

        # If the caller needs analysis history and the current tick window is
        # too short, backfill real broker tick history through paginated 1s
        # history. This is throttled per symbol and never interpolates prices.
        # Fetch the full bounded validation window, not merely the 123-candle
        # minimum. With the 55% chronological OOS split and 60-second cooldown,
        # a 122-bar cap can never produce the required 30 resolved trades.
        required_short_bars = min(max(1, int(count)), 1600)
        contiguous_before = contiguous_candle_suffix(result, seconds)
        if deep and len(contiguous_before) < required_short_bars:
            request_deep_history = False
            # A backfill for 3s does not satisfy the history-depth requirement
            # for 15s or 30s. Throttle independently per symbol AND timeframe;
            # otherwise the first timeframe scanned starves the remaining ones
            # for the full cooldown window.
            deep_request_key = (symbol, interval)
            with SHORT_HISTORY_LOCK:
                _prune_short_history_requests(now)
                last_deep_attempt = SHORT_HISTORY_DEEP_REQUESTS.get(deep_request_key, 0)
                if now - last_deep_attempt >= SHORT_HISTORY_DEEP_INTERVAL_SECONDS:
                    SHORT_HISTORY_DEEP_REQUESTS[deep_request_key] = now
                    _prune_short_history_requests(now)
                    request_deep_history = True
            if request_deep_history:
                try:
                    # Period=1 fast history is returned as real tick pairs,
                    # then folded into minute buckets by the socket decoder.
                    # Request only enough minute coverage for the requested
                    # short timeframe plus a small overlap, not 8,000 minutes.
                    required_history_minutes = (
                        required_short_bars * seconds + 59
                    ) // 60 + 3
                    client.candles(
                        symbol, period=1, count=required_history_minutes,
                        timeout=35, deep=True
                    )
                    now = time.time()
                    refreshed_ticks = client.ticks_for(symbol, limit=tick_limit)
                    deep_rows = _short_candles_from_ticks(refreshed_ticks, seconds, now)
                    contiguous_after = contiguous_candle_suffix(deep_rows, seconds)
                    normalized_tick_stamps = sorted({
                        float(stamp) / 1000.0 if float(stamp) > 10**12 else float(stamp)
                        for stamp, _ in refreshed_ticks
                        if math.isfinite(float(stamp))
                    })
                    tick_span = (
                        normalized_tick_stamps[-1] - normalized_tick_stamps[0]
                        if len(normalized_tick_stamps) > 1 else 0.0
                    )
                    max_tick_gap = max(
                        (b - a for a, b in zip(normalized_tick_stamps, normalized_tick_stamps[1:])),
                        default=0.0
                    )
                    app.logger.warning(
                        "Short tick history backfill: symbol=%s interval=%s ticks=%d tick_span=%.1f max_gap=%.1f raw_bars=%d bars_before=%d bars_after=%d",
                        symbol, interval, len(refreshed_ticks), tick_span, max_tick_gap,
                        len(deep_rows), len(contiguous_before), len(contiguous_after)
                    )
                    if len(contiguous_after) > len(contiguous_before):
                        result = deep_rows
                except Exception as history_exc:
                    app.logger.warning(
                        "Deep short history unavailable: symbol=%s interval=%s reason=%s",
                        symbol, interval, str(history_exc)[:160]
                    )

        # A broker-native period=1 cache is accepted only if its timestamps
        # are truly second-spaced; minute candles are never resampled as ticks.
        if not result:
            one_second_rows = client.candles_for(symbol, period=1, limit=tick_limit)
            stamps = [float(row["time"]) for row in one_second_rows]
            gaps = [b - a for a, b in zip(stamps, stamps[1:]) if math.isfinite(b - a) and b > a]
            if gaps and sorted(gaps)[len(gaps) // 2] <= 2:
                # A broker-native 1s cache may include the currently forming
                # timeframe bucket. Exclude it just like tick-built candles.
                # Signals and chart OHLC must use completed bars only.
                completed = aggregate(one_second_rows, seconds)
                current_bucket = int(now) // seconds * seconds
                result = [
                    row for row in completed
                    if int(row.get("time", 0)) < current_bucket
                ]
        result = result[-count:]
    else:
        # Use broker-native M1/M5 candles; larger intervals are aggregated from broker M1.
        base_period = 300 if seconds >= 300 and seconds % 300 == 0 else 60
        # 2h–5h frames share one bounded M5 history window. Fetching the same
        # broker history separately for each timeframe wastes requests and can
        # evict useful data from the websocket cache. A single 12k M5 snapshot
        # covers up to 200 complete 5h candles and is reused across H2–H5.
        fetch_deep = bool(deep or seconds >= 60)
        if deep and seconds >= 7200:
            base_count = 12000
        else:
            history_cap = 3200
            base_count = min(history_cap, max(count * (seconds // base_period) + 3, 240))
        base_cache_key = ("broker-base", symbol, base_period, base_count, fetch_deep)
        rows = _get_cached_candles(base_cache_key, now)
        if rows is None:
            # Use the same authenticated, read-only Pocket Option market socket
            # as the live chart. No synthetic prices or external quote source.
            raw = get_client().candles(symbol, base_period, base_count, deep=fetch_deep)
            rows = [normalize_candle(c) for c in raw or []]
            rows.sort(key=lambda x: x["time"])
            _store_cached_candles(base_cache_key, rows, time.time() + 60)
        # The broker may include the currently forming base candle in its
        # history response. Remove it before either displaying native bars or
        # aggregating larger timeframes, so charts and analysis share closed OHLC.
        now = time.time()
        closed_base_rows = [
            row for row in rows
            if int(row.get("time", 0)) + base_period <= now
        ]
        result = closed_base_rows if seconds == base_period else aggregate(
            closed_base_rows, seconds, expected_base_period=base_period
        )
    result = result[-count:]
    # Short intervals are built from real broker ticks. A chart must render
    # as soon as the first completed tick bucket exists; signal analysis
    # independently waits for 50 closed candles in stream_api/scan_api.
    minimum_rows = 1 if seconds < 60 or seconds >= 10800 else 30
    if len(result) < minimum_rows:
        raise RuntimeError(
            "Pocket Option пока не передал достаточно данных (" +
            str(len(result)) + " свечей). Ожидаем реальные котировки брокера."
        )
    _store_cached_candles(key, result, now + (2 if seconds < 60 else 8))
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


def contiguous_candle_suffix(rows, timeframe_seconds):
    """Return only the latest uninterrupted sequence of unique broker candles."""
    seconds = int(timeframe_seconds)
    if seconds <= 0 or not rows:
        return []
    by_timestamp = {}
    for row in rows:
        try:
            stamp = float(row["time"])
            if not math.isfinite(stamp):
                continue
            by_timestamp[stamp] = row
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    ordered = [by_timestamp[stamp] for stamp in sorted(by_timestamp)]
    if not ordered:
        return []
    start = len(ordered) - 1
    while start > 0:
        current = float(ordered[start]["time"])
        previous = float(ordered[start - 1]["time"])
        if not math.isclose(current - previous, seconds, rel_tol=0.0, abs_tol=1e-3):
            break
        start -= 1
    return ordered[start:]


def closed_candle_suffix(rows, timeframe_seconds, now=None):
    """Filter by exact candle-close time, then retain only the latest continuous suffix."""
    current = time.time() if now is None else float(now)
    seconds = float(timeframe_seconds)
    if not math.isfinite(current) or not math.isfinite(seconds) or seconds <= 0:
        return []
    closed = []
    for row in rows or []:
        try:
            stamp = float(row["time"])
            if math.isfinite(stamp) and stamp + seconds <= current:
                closed.append(row)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return contiguous_candle_suffix(closed, seconds)


def closed_candle_age_seconds(rows, timeframe_seconds, now=None):
    """Age of the most recent fully closed broker candle, never a live candle."""
    if not rows:
        return None
    current = time.time() if now is None else float(now)
    return max(0.0, current - (float(rows[-1]["time"]) + int(timeframe_seconds)))


def closed_candle_history_is_fresh(rows, timeframe_seconds, now=None):
    age = closed_candle_age_seconds(rows, timeframe_seconds, now=now)
    return age is not None and age <= max(15, int(timeframe_seconds) * 3), age


def candle_rows_are_valid(rows):
    """Validate OHLCV values before a feed probe reports history as usable."""
    previous_stamp = None
    for row in rows or []:
        if not isinstance(row, dict):
            return False
        try:
            stamp = float(row["time"])
            open_price, high, low, close = (
                float(row[key]) for key in ("open", "high", "low", "close")
            )
            volume_raw = row.get("volume", row.get("vol"))
            volume = None if volume_raw in (None, "") else float(volume_raw)
        except (KeyError, TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(stamp) or stamp <= 0:
            return False
        if not all(math.isfinite(value) and value > 0
                   for value in (open_price, high, low, close)):
            return False
        if high < max(open_price, close, low) or low > min(open_price, close, high):
            return False
        if previous_stamp is not None and stamp <= previous_stamp:
            return False
        if volume is not None and (not math.isfinite(volume) or volume < 0):
            return False
        previous_stamp = stamp
    return bool(rows)


def closed_candle_signature(rows):
    """Stable key for analysis based only on completed broker candles."""
    if not rows:
        return None
    return (
        len(rows),
        _timestamp(rows[0].get("time", 0)),
        _timestamp(rows[-1].get("time", 0)),
        float(rows[-1].get("close", 0))
    )


def analyze_rows(rows):
    """Use the same 50-factor engine, rejecting malformed candles before they can create a signal."""
    from nova_auto_agent import DemoAutoAgent

    rows = list(rows or [])
    if len(rows) < 50:
        return {
            "signal": "WAIT", "score": 0, "strength": 0, "quality_score": 0,
            "available_factors": 0, "indicator_count": 50, "buy_votes": 0,
            "sell_votes": 0, "neutral_votes": 0, "price": None,
            "reasons": ["Недостаточно закрытых свечей для анализа: " + str(len(rows)) + "/50."],
            "candleCount": len(rows), "historyReady": False,
        }

    previous_stamp = None
    closes = []
    for index, candle in enumerate(rows):
        if not isinstance(candle, dict):
            return {
                "signal": "WAIT", "score": 0, "strength": 0, "quality_score": 0,
                "available_factors": 0, "indicator_count": 50, "buy_votes": 0,
                "sell_votes": 0, "neutral_votes": 0, "price": None,
                "reasons": ["Некорректная свеча №" + str(index + 1) + "; сигнал заблокирован."],
                "candleCount": len(rows), "historyReady": False,
            }
        try:
            stamp = float(candle["time"])
            open_price, high, low, close = (
                float(candle[key]) for key in ("open", "high", "low", "close")
            )
            volume_raw = candle.get("volume", candle.get("vol"))
            volume = None if volume_raw in (None, "") else float(volume_raw)
        except (KeyError, TypeError, ValueError, OverflowError):
            stamp = open_price = high = low = close = float("nan")
            volume = None
        valid_prices = all(math.isfinite(value) and value > 0
                           for value in (open_price, high, low, close))
        valid_candle = (
            math.isfinite(stamp) and stamp > 0 and valid_prices
            and high >= max(open_price, close, low)
            and low <= min(open_price, close, high)
            and (previous_stamp is None or stamp > previous_stamp)
            and (volume is None or (math.isfinite(volume) and volume >= 0))
        )
        if not valid_candle:
            return {
                "signal": "WAIT", "score": 0, "strength": 0, "quality_score": 0,
                "available_factors": 0, "indicator_count": 50, "buy_votes": 0,
                "sell_votes": 0, "neutral_votes": 0, "price": None,
                "reasons": ["Обнаружена некорректная или несортированная свеча №" +
                            str(index + 1) + "; сигнал заблокирован."],
                "candleCount": len(rows), "historyReady": False,
            }
        previous_stamp = stamp
        closes.append(close)

    result = DemoAutoAgent._quality_signal(rows)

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
    true_ranges = []
    for index, candle in enumerate(rows):
        high, low = float(candle["high"]), float(candle["low"])
        previous_close = float(rows[index - 1]["close"]) if index else float(candle["close"])
        true_ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
    # Keep terminal volatility metrics consistent with the engine's Wilder ATR(14).
    if result.get("atr") is not None:
        atr14 = float(result["atr"])
    elif len(true_ranges) >= 14:
        atr14 = sum(true_ranges[:14]) / 14
        for tr_value in true_ranges[14:]:
            atr14 = (atr14 * 13 + tr_value) / 14
    else:
        atr14 = sum(true_ranges) / len(true_ranges) if true_ranges else None
    last_price = closes[-1]
    atr_percent = (atr14 / last_price * 100) if atr14 is not None and last_price else None
    trend_tolerance = max(abs(last_price) * 1e-8, 1e-12)
    trend_state = "UP" if e9[-1] > e21[-1] + trend_tolerance and last_price > e50[-1] + trend_tolerance else (
        "DOWN" if e9[-1] < e21[-1] - trend_tolerance and last_price < e50[-1] - trend_tolerance else "SIDEWAYS"
    )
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
        "atr14": atr14, "atrPercent": atr_percent,
        "trendState": trend_state, "candleCount": len(rows),
        "historyReady": True,
        "reasons": reasons,
        "candleTime": result.get("candleTime")
    }


@app.get("/")
def home():
    return render_template("index.html")


@app.get("/healthz")
def process_health():
    """Lightweight process check for hosting platforms; broker readiness is separate."""
    return jsonify({"status": "ok", "service": "pocket-option-ai"})


def _process_rss_mb():
    """Return current resident memory in MiB when the host exposes procfs."""
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as status_file:
            for line in status_file:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    return None


@app.get("/api/runtime")
def runtime_status():
    """Expose non-sensitive runtime/memory counters for capacity verification."""
    with CACHE_LOCK:
        candle_cache_items = len(CANDLE_CACHE)
    with SHORT_HISTORY_LOCK:
        short_history_symbols = len(SHORT_HISTORY_REQUESTS)
    client = CLIENT
    tick_symbols = tick_points = history_keys = history_candles = 0
    if client is not None:
        lock = getattr(client, "lock", None)
        if lock is not None:
            with lock:
                ticks = getattr(client, "_ticks", {})
                history = getattr(client, "history", {})
                tick_symbols = len(ticks)
                tick_points = sum(len(rows) for rows in ticks.values())
                history_keys = len(history)
                history_candles = sum(len(rows) for rows in history.values())
    disk_status = maintain_disk()
    return jsonify({
        "disk": disk_usage_snapshot(),
        "diskMaintenance": disk_status["cleanup"],
        "processRssMb": _process_rss_mb(),
        "candleCacheItems": candle_cache_items,
        "shortHistorySymbols": short_history_symbols,
        "tickBufferSymbols": tick_symbols,
        "tickBufferPoints": tick_points,
        "historyBufferKeys": history_keys,
        "historyBufferCandles": history_candles,
        "limits": {
            "candleCacheItems": CANDLE_CACHE_MAX_ITEMS,
            "tickBufferSymbols": getattr(client, "TICK_BUFFER_MAX_SYMBOLS", 12),
            "tickPointsPerSymbol": getattr(client, "TICK_BUFFER_MAX_PER_SYMBOL", 12000),
            "historyBufferKeys": getattr(client, "HISTORY_MAX_KEYS", 8),
            "historyCandlesPerKey": getattr(client, "HISTORY_MAX_CANDLES_PER_KEY", 3200)
        }
    })


@app.get("/api/health")
def health():
    try:
        client = get_client()
        quote_status = client.quote_status(max_age=30) if hasattr(client, "quote_status") else {"ready": False, "lastQuoteAt": None, "freshSymbols": 0}
        socket_ready = bool(client.is_connected())
        feed_ready = bool(quote_status.get("ready"))
        feed_state = "ready" if socket_ready and feed_ready else (
            "waiting" if socket_ready else "disconnected"
        )
        return jsonify({
            "status": feed_state,
            "socketStatus": "connected" if socket_ready else "disconnected",
            "feedState": feed_state,
            "provider": "Pocket Option WebSocket • read-only market feed",
            "socketConnected": socket_ready,
            "marketFeedReady": bool(socket_ready and feed_ready),
            "quoteStreamReady": bool(socket_ready and feed_ready),
            "lastQuoteAt": quote_status.get("lastQuoteAt"),
            "freshQuoteSymbols": int(quote_status.get("freshSymbols") or 0),
            "socketAuthAck": bool(getattr(client, "authenticated", False)),
            "accountDemoVerified": None,
            "venue": "Pocket Option Forex/OTC quotes",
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
            "status": "connected", "venue": "Pocket Option full instrument catalogue",
            "provider": "Pocket Option broker catalogue and read-only quotes; TradingView adds Forex display names when available",
            "marketListSource": "Pocket Option broker catalogue (TradingView Forex enrichment optional)", "quoteSource": "Pocket Option",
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
        return jsonify({"error": "Актив отсутствует в каталоге Pocket Option."}), 400

    def generate():
        try:
            seconds = TIMEFRAMES[interval]
            last_signature = None
            last_analysis_signature = None
            last_analysis = None
            last_heartbeat = time.monotonic()
            # Use the same broker-native candle loader as the read-only signal analysis.
            # Keep the browser EventSource alive even when the current candle has not changed.
            payout_value = None
            payout_checked_at = 0.0
            # Broker candle history changes much less often than live ticks.
            # Cache it briefly so each SSE client does not request 150 candles
            # on every polling cycle and overload the free Render instance.
            cached_rows = []
            last_history_refresh = 0.0
            history_refresh_interval = 2 if seconds < 60 else 10
            while True:
                try:
                    client = get_client()
                    client.ticks(symbol, limit=1)
                    latest_quote = get_fresh_quote(symbol, max_age=30)
                    # Refresh tick-built second candles every 2 seconds, matching
                    # their short cache TTL; broker-native minute+ history can refresh
                    # every 10 seconds. Live quotes are still checked every loop.
                    history_clock = time.monotonic()
                    if not cached_rows or history_clock - last_history_refresh >= history_refresh_interval:
                        cached_rows = get_candles(symbol, interval, 240)
                        last_history_refresh = history_clock
                    rows = cached_rows
                    if latest_quote is None:
                        # Keep real broker history visible while live quote warms up, including tick-built sub-minute intervals.
                        if rows:
                            chart_rows = sorted(
                                (normalize_candle(row) for row in rows),
                                key=lambda row: row["time"]
                            )[-240:]
                            chart_payload = {
                                "symbol": symbol, "interval": interval,
                                "candles": chart_rows,
                                "lastClose": chart_rows[-1]["close"],
                                "provider": "Pocket Option broker history",
                                "liveQuoteReady": False
                            }
                            yield "event: chart_data\ndata: " + json.dumps(chart_payload, ensure_ascii=False) + "\n\n"
                        else:
                            quote_status = {"error": "Нет свежего тика выбранного актива за последние 30 секунд.", "symbol": symbol,
                                            "interval": interval, "provider": "Pocket Option live ticks"}
                            yield "event: feed_wait\ndata: " + json.dumps(quote_status, ensure_ascii=False) + "\n\n"
                        time.sleep(2)
                        continue
                except Exception as feed_exc:
                    # Keep the browser stream alive while Pocket Option starts
                    # sending ticks for the selected symbol. A first empty tick
                    # buffer is normal immediately after a symbol subscription.
                    message = {"error": str(feed_exc)[:220], "symbol": symbol,
                               "interval": interval, "provider": "Pocket Option live ticks"}
                    yield "event: feed_wait\ndata: " + json.dumps(message, ensure_ascii=False) + "\n\n"
                    time.sleep(2)
                    continue
                rows = sorted(
                    (normalize_candle(row) for row in (rows or [])),
                    key=lambda row: row["time"]
                )
                now = time.time()
                closed_rows = contiguous_candle_suffix(
                    [row for row in rows if row["time"] + seconds <= now], seconds
                )
                live_row = rows[-1] if rows else None
                live_price = latest_quote["price"]
                chart_rows = rows[-240:]

                signature = (
                    len(rows),
                    live_row["time"] if live_row else None,
                    live_row["close"] if live_row else None,
                    latest_quote["time"]
                )
                if signature != last_signature:
                    payload = {
                        "symbol": symbol, "interval": interval,
                        "price": live_price, "candles": chart_rows,
                        "provider": "Pocket Option broker-native candles",
                        "assetType": market_info.get("assetType", "OTC"),
                        "marketSource": market_info.get("marketSource", "Pocket Option"),
                        "quoteSource": "Pocket Option",
                        "quoteTimestamp": latest_quote["time"],
                        "quoteAgeSeconds": latest_quote["ageSeconds"],
                        "updatedAt": datetime.now(timezone.utc).isoformat()
                    }
                    # Payout is broker metadata, not a quote. Refresh at most once
                    # per minute, even while candle history is still warming up.
                    if now - payout_checked_at >= 60:
                        payout_value = broker_payout_for_market(symbol, market_info)
                        payout_checked_at = now
                    payload["payout"] = payout_value
                    history_fresh, history_age = closed_candle_history_is_fresh(
                        closed_rows, seconds, now=now
                    )
                    if len(closed_rows) >= 50 and history_fresh:
                        analysis_signature = closed_candle_signature(closed_rows)
                        if analysis_signature != last_analysis_signature:
                            last_analysis = analyze_rows(closed_rows)
                            last_analysis_signature = analysis_signature
                        payload.update(last_analysis or {"signal": "WAIT", "strength": 0})
                        analysis_ready = bool(payload.get("historyReady"))
                        payload["historyReady"] = analysis_ready
                        payload["lastCandleAgeSeconds"] = round(history_age)
                        payload["price"] = live_price
                        payload["candles"] = chart_rows
                        payload["outcomes"] = (
                            OUTCOME_TRACKER.observe(
                                symbol, interval, seconds,
                                payload.get("signal", "WAIT"), closed_rows, now=now
                            )
                            if analysis_ready else OUTCOME_TRACKER.summary(symbol, interval)
                        )
                    else:
                        payload.update({
                            "signal": "WAIT", "strength": 0, "rsi": None,
                            "ema9": None, "ema21": None, "ema50": None,
                            "macd": None, "macdSignal": None,
                            "historyReady": False,
                            "lastCandleAgeSeconds": round(history_age) if history_age is not None else None,
                            "outcomes": OUTCOME_TRACKER.summary(symbol, interval),
                            "reasons": [
                                ("История свечей устарела: " + str(int(history_age)) + " сек.")
                                if len(closed_rows) >= 50 and not history_fresh else
                                "Получаем закрытые свечи от брокера: " + str(len(closed_rows)) + "/50."
                            ]
                        })
                    payload = apply_news_guard(payload, symbol, market_info.get("assetType"))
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
        if interval not in TIMEFRAMES:
            raise ValueError("Неподдерживаемый таймфрейм.")
        quote = get_fresh_quote(symbol, max_age=30)
        if quote is None:
            return jsonify({
                "signal": "WAIT",
                "error": "Нет свежей котировки Pocket Option за последние 30 секунд.",
                "quoteReady": False,
            }), 503
        seconds = TIMEFRAMES[interval]
        rows = get_candles(symbol, interval, 240, deep=(seconds < 60))
        closed_rows = closed_candle_suffix(rows, seconds)
        history_fresh, history_age = closed_candle_history_is_fresh(closed_rows, seconds)
        history_valid = candle_rows_are_valid(closed_rows)
        if len(closed_rows) >= 50 and history_fresh and history_valid:
            result = analyze_rows(closed_rows)
            result["historyReady"] = bool(result.get("historyReady"))
            result["lastCandleAgeSeconds"] = round(history_age)
            result["outcomes"] = (
                OUTCOME_TRACKER.observe(
                    symbol, interval, seconds, result.get("signal", "WAIT"), closed_rows
                )
                if result["historyReady"] else OUTCOME_TRACKER.summary(symbol, interval)
            )
        else:
            reason = (
                "История свечей устарела: " + str(int(history_age)) + " сек."
                if len(closed_rows) >= 50 and not history_fresh else
                "Обнаружены некорректные OHLCV-данные; сигнал заблокирован."
                if len(closed_rows) >= 50 and not history_valid else
                "Недостаточно закрытых свечей: " + str(len(closed_rows)) + "/50."
            )
            result = {
                "signal": "WAIT", "strength": 0, "price": rows[-1]["close"] if rows else None,
                "candleCount": len(closed_rows), "historyReady": False,
                "lastCandleAgeSeconds": round(history_age) if history_age is not None else None,
                "reasons": [reason],
                "outcomes": OUTCOME_TRACKER.summary(symbol, interval),
            }
        # Analysis must not publish a signal if the broker tick went stale while
        # candles and indicators were being processed.
        final_quote = get_fresh_quote(symbol, max_age=30)
        if final_quote is None:
            return jsonify({
                "signal": "WAIT", "quoteReady": False, "historyReady": False,
                "symbol": symbol, "interval": interval,
                "error": "Котировка устарела во время анализа; сигнал заблокирован.",
            }), 503
        quote = final_quote
        result.update({
            "symbol": symbol, "interval": interval, "candles": rows[-240:],
            "provider": "Pocket Option WebSocket",
            "assetType": market_info.get("assetType", "OTC"),
            "marketSource": market_info.get("marketSource", "Pocket Option"),
            "quoteSource": "Pocket Option",
            "quoteReady": True,
            "quoteTimestamp": quote["time"],
            "quoteAgeSeconds": quote["ageSeconds"]
        })
        result["payout"] = broker_payout_for_market(symbol, market_info)
        result = apply_news_guard(result, symbol, market_info.get("assetType"))
        return jsonify(result)
    except Exception as exc:
        return jsonify({"error": str(exc)[:350]}), 400




@app.get("/api/news_guard")
def news_guard_api():
    """Expose only the derived guard status, never the provider's raw calendar feed."""
    symbol = request.args.get("symbol", "").strip()
    market_info = next((item for item in markets() if item.get("symbol") == symbol), None)
    if market_info is None:
        return jsonify({"error": "Актив отсутствует в каталоге Pocket Option."}), 400
    status = get_news_status(symbol, market_info.get("assetType"))
    return jsonify({
        "symbol": symbol,
        "assetType": market_info.get("assetType"),
        "newsGuard": status,
        "provider": "ShowMyTrades public economic calendar",
        "rawEventsExposed": False,
    })


@app.get("/api/market_probe")
def market_probe_api():
    """Lightweight live-feed/history check without running the 50-factor engine."""
    try:
        symbol = request.args.get("symbol", "").strip()
        interval = request.args.get("interval", "1m").strip()
        if not symbol:
            raise ValueError("Не выбран актив.")
        if interval not in TIMEFRAMES:
            raise ValueError("Неподдерживаемый таймфрейм.")
        market_info = next((x for x in markets() if x["symbol"] == symbol), None)
        if market_info is None:
            raise ValueError("Актив отсутствует в каталоге Pocket Option.")
        quote = get_fresh_quote(symbol, max_age=30)
        if quote is None:
            return jsonify({
                "status": "NO_FRESH_QUOTE", "quoteReady": False,
                "historyReady": False, "symbol": symbol, "interval": interval,
                "error": "Нет свежего тика Pocket Option за последние 30 секунд.",
            }), 503

        seconds = TIMEFRAMES[interval]
        try:
            # Sub-minute candles are built from real ticks. Minute+ intervals
            # use broker history; an audit may request bounded 1s backfill for
            # 15s/30s. Normal UI probes stay lightweight and never synthesize prices.
            deep_short_history = seconds < 60 and request.args.get("deep") == "1"
            rows = get_candles(symbol, interval, 60, deep=(seconds >= 60 or deep_short_history))
            closed = closed_candle_suffix(rows, seconds)
            history_fresh, history_age = closed_candle_history_is_fresh(closed, seconds)
            history_valid = candle_rows_are_valid(closed)
            history_ready = len(closed) >= 50 and history_fresh and history_valid
            history_error = None if history_ready else (
                "История устарела." if len(closed) >= 50 and not history_fresh
                else "Обнаружены некорректные OHLCV-данные." if len(closed) >= 50 and not history_valid
                else "Недостаточно закрытых свечей: " + str(len(closed)) + "/50."
            )
        except Exception as history_exc:
            closed = []
            history_age = None
            history_ready = False
            history_error = str(history_exc)[:180]

        return jsonify({
            "status": "READY" if history_ready else "HISTORY_UNAVAILABLE",
            "symbol": symbol, "interval": interval,
            "assetType": market_info.get("assetType"),
            "provider": "Pocket Option WebSocket",
            "quoteSource": "Pocket Option",
            "quoteReady": True, "historyReady": history_ready,
            "candleCount": len(closed),
            "lastCandleAgeSeconds": round(history_age) if history_age is not None else None,
            "quoteTimestamp": quote["time"],
            "quoteAgeSeconds": quote["ageSeconds"],
            "error": history_error,
        })
    except Exception as exc:
        return jsonify({"error": str(exc)[:350]}), 400


@app.get("/api/validate")
def validate_api():
    """Run cached, chronological out-of-sample validation for all four UI modes."""
    try:
        symbol = request.args.get("symbol", "").strip()
        interval = request.args.get("interval", "1m").strip()
        if not symbol:
            raise ValueError("Не выбран актив.")
        if interval not in TIMEFRAMES:
            raise ValueError("Неподдерживаемый таймфрейм.")
        market_info = next((x for x in markets() if x["symbol"] == symbol), None)
        if market_info is None:
            raise ValueError("Актив отсутствует в каталоге Pocket Option.")
        quote = get_fresh_quote(symbol, max_age=30)
        if quote is None:
            return jsonify({
                "status": "NO_FRESH_QUOTE", "signal": "WAIT",
                "error": "Нет свежего тика Pocket Option за последние 30 секунд.",
                "quoteReady": False, "modes": {},
            }), 503

        seconds = TIMEFRAMES[interval]
        rows = get_candles(symbol, interval, validation_history_limit(interval), deep=True)
        now = time.time()
        closed = contiguous_candle_suffix(
            [row for row in rows if float(row["time"]) + seconds <= now], seconds
        )
        if len(closed) < 123:
            return jsonify({
                "status": "INSUFFICIENT_HISTORY", "symbol": symbol,
                "interval": interval, "closedCandles": len(closed),
                "requiredCandles": 123, "quoteReady": True, "modes": {},
                "message": "Для walk-forward проверки нужно минимум 123 закрытые свечи.",
            })
        last_age = max(0, now - (float(closed[-1]["time"]) + seconds))
        if last_age > max(15, seconds * 3):
            return jsonify({
                "status": "STALE_HISTORY", "symbol": symbol,
                "interval": interval, "closedCandles": len(closed),
                "lastCandleAgeSeconds": round(last_age), "quoteReady": True,
                "modes": {},
                "message": "История свечей устарела, проверка точности остановлена.",
            })

        # The same prefix can be requested by all four mode gates. Cache it so
        # expensive 50-factor analysis is performed once per historical decision.
        signal_cache = {}
        def cached_signal(prefix):
            # Prefixes can restart after broker-history gaps; length alone is
            # not a unique cache key for two different contiguous windows.
            key = (
                len(prefix), float(prefix[0]["time"]), float(prefix[-1]["time"])
            )
            if key not in signal_cache:
                signal_cache[key] = analyze_rows(prefix)
            return signal_cache[key]

        mode_rules = ANALYSIS_MODE_RULES
        modes = {}
        for mode, rule in mode_rules.items():
            def mode_signal(prefix, selected_mode=mode):
                return apply_analysis_mode(cached_signal(prefix), selected_mode)
            modes[mode] = walk_forward_validate(
                closed, mode_signal, min_history=120, min_trades=30,
                min_win_rate=85.0, min_score=0, min_factors=0, timeframe=interval,
            )
        # The walk-forward run can take long enough for the opening quote to go stale.
        # Recheck the live broker stream before publishing a completed validation.
        final_quote = get_fresh_quote(symbol, max_age=30)
        if final_quote is None:
            return jsonify({
                "status": "NO_FRESH_QUOTE", "symbol": symbol, "interval": interval,
                "signal": "WAIT", "quoteReady": False, "modes": {},
                "message": "Котировка устарела во время проверки; результат не опубликован.",
            }), 503
        quote = final_quote
        broker_payout = broker_payout_for_market(symbol, market_info)
        modes = {
            mode: attach_payout_metrics(result, broker_payout)
            for mode, result in modes.items()
        }
        return jsonify({
            "status": "COMPLETE" if all(x["status"] in ("PASS", "WEAK", "INSUFFICIENT_SAMPLE") for x in modes.values()) else "INVALID_DATA",
            "symbol": symbol, "assetType": market_info.get("assetType"),
            "interval": interval, "provider": "Pocket Option WebSocket",
            "quoteReady": True, "quoteTimestamp": quote["time"],
            "quoteAgeSeconds": quote["ageSeconds"],
            "closedCandles": len(closed), "lastCandleAgeSeconds": round(last_age),
            "analysisPrefixesCalculated": len(signal_cache),
            "modeRules": mode_rules, "modes": modes,
            "note": "Историческая проверка, не гарантия будущего результата. Вход — OPEN следующей непрерывной брокерской свечи, выход — её CLOSE. Пропуски свечей не оцениваются. Добавлены точка безубыточности и ожидаемый результат на сделку по фактической выплате брокера, если она доступна; задержка клика и проскальзывание не моделируются.",
        })
    except Exception as exc:
        # The broker can legitimately return a small initial history page while
        # its live tick buffer is still warming up. Report this as a coverage
        # limitation, not an API failure; never pad or synthesize candles.
        error_text = str(exc)[:350]
        if "пока не передал достаточно данных" in error_text.lower():
            return jsonify({
                "status": "INSUFFICIENT_HISTORY",
                "symbol": request.args.get("symbol", "").strip(),
                "interval": request.args.get("interval", "1m").strip(),
                "closedCandles": None,
                "requiredCandles": 123,
                "quoteReady": True,
                "modes": {},
                "message": error_text,
            })
        return jsonify({"status": "ERROR", "error": error_text}), 400


@app.get("/api/outcomes")
def outcomes_api():
    """Return observed signal outcomes from actual completed broker candles."""
    symbol = request.args.get("symbol", "").strip() or None
    interval = request.args.get("interval", "").strip() or None
    if interval and interval not in TIMEFRAMES:
        return jsonify({"error": "Неподдерживаемый таймфрейм."}), 400
    try:
        limit = min(100, max(0, int(request.args.get("limit", 20))))
        return jsonify(OUTCOME_TRACKER.summary(symbol, interval, limit=limit))
    except (TypeError, ValueError):
        return jsonify({"error": "Некорректный limit."}), 400


@app.get("/api/mtf")
def mtf_api():
    """Compare broker-derived closed-candle signals across independently loaded timeframes."""
    try:
        symbol = request.args.get("symbol", "").strip()
        frames_arg = request.args.get("timeframes", "5s,10s,15s,30s")
        frames = [x.strip() for x in frames_arg.split(",") if x.strip()]
        if not symbol:
            raise ValueError("Не выбран актив.")
        if not frames or len(frames) > 8 or any(x not in TIMEFRAMES for x in frames):
            raise ValueError("Укажи от 1 до 8 поддерживаемых таймфреймов.")
        if len(set(frames)) != len(frames):
            raise ValueError("В мультианализе таймфреймы не должны повторяться.")
        market_info = next((x for x in markets() if x["symbol"] == symbol), None)
        if market_info is None:
            raise ValueError("Актив отсутствует в каталоге Pocket Option.")
        quote = get_fresh_quote(symbol, max_age=30)
        if quote is None:
            return jsonify({
                "symbol": symbol, "signal": "WAIT", "complete": False,
                "error": "Нет свежей котировки Pocket Option за последние 30 секунд.",
                "quoteReady": False, "results": [],
            }), 503
        results = []
        for frame in frames:
            seconds = TIMEFRAMES[frame]
            try:
                rows = get_candles(symbol, frame, 240, deep=(seconds < 60))
                closed = closed_candle_suffix(rows, seconds)
                if len(closed) < 50:
                    raise RuntimeError("Недостаточно закрытых свечей: " + str(len(closed)) + "/50")
                age = max(0, time.time() - (int(closed[-1]["time"]) + seconds))
                if age > max(15, seconds * 3):
                    raise RuntimeError("Последняя закрытая свеча устарела (" + str(int(age)) + " сек.)")
                signal = analyze_rows(closed)
                # A sufficient candle count is not enough: malformed OHLC or
                # timestamps are rejected by analyze_rows and must not be
                # represented as a ready timeframe in the MTF response.
                history_ready = bool(signal.get("historyReady"))
                if not history_ready:
                    results.append({
                        "timeframe": frame, "status": "invalid_history",
                        "signal": "WAIT", "strength": 0,
                        "error": (signal.get("reasons") or ["Некорректная история свечей."])[0],
                        "closedCandles": len(closed), "lastCandleAgeSeconds": round(age)
                    })
                    continue
                results.append({
                    "timeframe": frame, "status": "ready",
                    "signal": signal.get("signal", "WAIT"),
                    "strength": signal.get("strength", 0),
                    "buyVotes": signal.get("buy_votes", 0),
                    "sellVotes": signal.get("sell_votes", 0),
                    "price": signal.get("price"),
                    "rsi": signal.get("rsi"), "adx": signal.get("adx"),
                    "ema9": signal.get("ema9"), "ema21": signal.get("ema21"),
                    "ema50": signal.get("ema50"), "macd": signal.get("macd"),
                    "reasons": signal.get("reasons", []),
                    "closedCandles": len(closed), "lastCandleAgeSeconds": round(age)
                })
            except Exception as frame_error:
                results.append({
                    "timeframe": frame, "status": "insufficient_data",
                    "signal": "WAIT", "strength": 0,
                    "error": str(frame_error)[:180]
                })
        ready = [x for x in results if x["status"] == "ready"]
        buys = sum(x["signal"] == "BUY" for x in ready)
        sells = sum(x["signal"] == "SELL" for x in ready)
        waits = sum(x["signal"] == "WAIT" for x in ready)
        complete = len(ready) == len(results)
        if not complete or not ready or (buys and sells) or waits:
            overall = "WAIT"
        elif buys == len(ready):
            overall = "BUY"
        elif sells == len(ready):
            overall = "SELL"
        else:
            overall = "WAIT"
        guarded_overall = apply_news_guard({"signal": overall, "reasons": []}, symbol, market_info.get("assetType"))
        news_status = guarded_overall.get("newsGuard") or {}
        if news_status.get("status") in ("BLOCKED", "UNKNOWN"):
            for timeframe_result in results:
                if timeframe_result.get("signal") in ("BUY", "SELL"):
                    timeframe_result["signal"] = "WAIT"
                    timeframe_result["newsGuard"] = news_status
            buys = sum(x["signal"] == "BUY" for x in ready)
            sells = sum(x["signal"] == "SELL" for x in ready)
            waits = sum(x["signal"] == "WAIT" for x in ready)
        # Multi-timeframe analysis can take long enough for the initial quote
        # to expire. Never publish a consensus based on a stale final quote.
        final_quote = get_fresh_quote(symbol, max_age=30)
        if final_quote is None:
            return jsonify({
                "symbol": symbol, "signal": "WAIT", "complete": False,
                "quoteReady": False, "results": [
                    {**item, "signal": "WAIT", "strength": 0}
                    for item in results
                ],
                "error": "Котировка устарела во время мультианализа; согласованный сигнал заблокирован.",
            }), 503
        quote = final_quote
        return jsonify({
            "symbol": symbol, "assetType": market_info.get("assetType"),
            "provider": "Pocket Option WebSocket",
            "quoteReady": True, "quoteTimestamp": quote["time"],
            "quoteAgeSeconds": quote["ageSeconds"],
            "requestedTimeframes": frames, "readyCount": len(ready),
            "complete": complete, "buyCount": buys, "sellCount": sells,
            "waitCount": waits, "conflict": bool(buys and sells),
            "signal": guarded_overall["signal"], "newsGuard": guarded_overall.get("newsGuard"),
            "results": results,
            "note": "Сила согласования, а не вероятность выигрыша. При недостатке данных или конфликте показывается WAIT; News Guard блокирует направление при важной новости или неизвестном календаре."
        })
    except Exception as exc:
        return jsonify({"error": str(exc)[:350]}), 400


@app.get("/api/scan")
def scan_api():
    try:
        interval = request.args.get("interval", "1m")
        if interval not in TIMEFRAMES:
            raise ValueError("Неподдерживаемый таймфрейм.")
        mode = str(request.args.get("mode", "scalping")).strip().lower()
        if mode not in ANALYSIS_MODE_RULES:
            raise ValueError("Неизвестный режим анализа.")
        category = str(request.args.get("category", "ALL")).strip().upper()
        allowed_categories = {"ALL", "FOREX", "OTC", "CRYPTO", "STOCKS", "INDICES", "COMMODITIES"}
        if category not in allowed_categories:
            raise ValueError("Неизвестная категория активов.")
        # Validate pagination before opening the broker connection. Invalid UI
        # parameters must fail cheaply and deterministically.
        offset = max(0, int(request.args.get("offset", 0)))
        items = markets()
        requested_symbol = str(request.args.get("symbol", "")).strip()
        if requested_symbol:
            # The browser applies the richer asset-class mapping. When scanning
            # one selected symbol, validate against the broker catalogue itself;
            # raw broker assetType values (for example OTC) are not UI categories.
            items = [item for item in items if item.get("symbol") == requested_symbol]
            if not items:
                return jsonify({"error": "Выбранный актив отсутствует в каталоге Pocket Option."}), 404
        elif category != "ALL":
            items = [item for item in items if str(item.get("assetType", "")).upper() == category]
        # Process the TradingView Forex catalogue in small HTTP pages. A single 114-asset
        # request can exceed the platform request deadline even when WS is healthy.
        # Keep each HTTP page below the browser/proxy deadline. A broker history
        # request can consume up to 30 seconds; never retry it inside the same page.
        # Pocket Option's live feed follows one chart symbol at a time.
        # Parallel asset scans race changeSymbol and starve both quote streams.
        page_size = min(1, max(1, int(request.args.get("limit", 1))))
        seconds = TIMEFRAMES[interval]
        subset = items[offset:offset + page_size]
        results = []

        def scan_one(item):
            symbol = item["symbol"]
            quote = None
            rows = []
            quote_error = None
            candle_error = None
            try:
                quote = get_fresh_quote(symbol, max_age=30, allow_stale=True)
            except Exception as exc:
                quote_error = str(exc)[:140]
            try:
                rows = get_candles(symbol, interval, 300)
            except Exception as exc:
                candle_error = str(exc)[:140]

            # If the live tick is absent but Pocket Option supplied a real candle,
            # expose its close as a timestamped historical quote, never as LIVE.
            if quote is None and rows:
                try:
                    last_row = max(rows, key=lambda row: float(row["time"]))
                    candle_price = float(last_row["close"])
                    candle_stamp = float(last_row["time"]) + seconds
                    if math.isfinite(candle_price) and candle_price > 0 and math.isfinite(candle_stamp):
                        quote = {
                            "time": candle_stamp, "price": candle_price,
                            "ageSeconds": round(max(0.0, time.time() - candle_stamp), 2),
                            "stale": True, "source": "broker_candle"
                        }
                except (KeyError, TypeError, ValueError, OverflowError):
                    quote = None

            if quote is None:
                error = quote_error or candle_error or "Pocket Option пока не передал цену или свечу для этого инструмента."
                app.logger.warning("NOVA scan no_quote asset=%s interval=%s error=%s", symbol, interval, error)
                return {
                    "symbol": symbol, "name": item["name"], "signal": "NO_DATA",
                    "strength": 0, "price": None, "quote_status": "UNAVAILABLE",
                    "error": error, "reasons": [error]
                }

            quote_age = max(0.0, time.time() - float(quote["time"]))
            quote_is_fresh = quote_age <= 30 and not quote.get("stale", False)
            quote_status = "LIVE" if quote_is_fresh else "STALE"
            price = float(quote["price"])
            base = {
                "symbol": symbol, "name": item["name"], "price": price,
                "quote_timestamp": quote["time"], "quote_age_seconds": round(quote_age, 2),
                "quote_status": quote_status, "quote_source": quote.get("source", "Pocket Option tick"),
                "payout": item.get("payout")
            }

            closed_rows = []
            try:
                closed_rows = closed_candle_suffix(rows, seconds)
                if len(closed_rows) < 50:
                    raise RuntimeError(
                        "Недостаточно закрытых свечей для анализа: " + str(len(closed_rows)) + "/50"
                    )
                if not candle_rows_are_valid(closed_rows):
                    raise RuntimeError("Обнаружены некорректные OHLCV-данные; сигнал заблокирован.")
                last_closed = closed_rows[-1]
                candle_age = max(0.0, time.time() - (float(last_closed["time"]) + seconds))
                max_age = max(15, seconds * 3)
                if candle_age > max_age:
                    raise RuntimeError("Последняя закрытая свеча устарела на " + str(int(candle_age)) + " сек.")
                if not quote_is_fresh:
                    raise RuntimeError("Цена Pocket Option устарела на " + str(int(quote_age)) + " сек.; сигнал заблокирован.")
                signal = apply_analysis_mode(analyze_rows(closed_rows), mode)
                signal = apply_news_guard(signal, symbol, item.get("assetType"))
                # Analysis can take long enough for the live tick to expire. Recheck
                # after all computation so a stale quote can never leave as BUY/SELL.
                final_quote = get_fresh_quote(symbol, max_age=30)
                final_quote_age = max(0.0, time.time() - float(final_quote["time"])) if final_quote else float("inf")
                if final_quote is None or final_quote_age > 30 or final_quote.get("stale", False):
                    raise RuntimeError("Котировка устарела во время сканирования; сигнал заблокирован.")
                quote = final_quote
                quote_age = final_quote_age
                base.update({
                    "price": float(final_quote["price"]),
                    "quote_timestamp": final_quote["time"],
                    "quote_age_seconds": round(final_quote_age, 2),
                    "quote_status": "LIVE",
                    "quote_source": final_quote.get("source", "Pocket Option tick"),
                })
                app.logger.info(
                    "NOVA scan asset=%s interval=%s mode=%s signal=%s candles=%s quote_age_s=%.1f candle_age_s=%.1f",
                    symbol, interval, mode, signal.get("signal"), len(closed_rows), quote_age, candle_age
                )
                return {
                    **base, "signal": signal["signal"], "strength": signal["strength"],
                    "score": signal["score"], "buy_votes": signal.get("buy_votes"),
                    "sell_votes": signal.get("sell_votes"),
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
                    "candle_time": signal["candleTime"],
                    "candle_age_seconds": round(candle_age),
                    "candles": len(closed_rows), "reasons": signal["reasons"],
                    "news_guard": signal.get("newsGuard")
                }
            except Exception as exc:
                reason = str(exc)[:180]
                app.logger.info("NOVA scan WAIT asset=%s interval=%s reason=%s", symbol, interval, reason)
                return {
                    **base, "signal": "WAIT", "strength": 0, "score": 0,
                    "candle_age_seconds": None, "candles": len(closed_rows),
                    "reasons": [reason], "error": reason
                }

        # A failed asset is isolated as NO_DATA; it cannot abort the whole scan.
        workers = 1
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
            "interval": interval, "mode": mode,
            "mode_rules": dict(ANALYSIS_MODE_RULES[mode]),
            "freshness_checked": True,
            "live_quotes_only": True, "stale_prices_are_wait_only": True,
            "offset": offset, "next_offset": offset + len(subset),
            "has_more": offset + len(subset) < len(items),
            "results": results, "provider": "Pocket Option WebSocket", "marketListSource": "Pocket Option broker asset catalogue"
        })
    except ValueError as exc:
        return jsonify({"error": str(exc)[:350]}), 400
    except Exception as exc:
        return jsonify({"error": str(exc)[:350]}), 503



# Read-only signal service: all automatic order execution routes have been removed.

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
