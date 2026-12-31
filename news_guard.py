"""Conservative economic-news guard backed by ShowMyTrades' public calendar.

The provider's calendar is best-effort public-source data, not a guaranteed
complete feed. Missing, stale, or malformed data is UNKNOWN (never CLEAR).
"""
import json
import math
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API_URL = "https://showmytrades.com/api/public/calendar/v1"
SOURCE_URL = "https://showmytrades.com/tools/economic-calendar"
CACHE_TTL_SECONDS = 15 * 60
MAX_GENERATED_AGE_SECONDS = 20 * 60
EVENT_WINDOW_SECONDS = 5 * 60
SUPPORTED_CURRENCIES = {"USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNY"}
_CACHE = {}
_LOCK = threading.Lock()


def _parse_timestamp(value):
    if isinstance(value, (int, float)) and math.isfinite(float(value)):
        stamp = float(value)
        # Provider timestamps are Unix seconds; reject millisecond-looking values.
        return stamp if 0 < stamp < 100000000000 else None
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            numeric = float(raw)
            return _parse_timestamp(numeric)
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _pair_currencies(symbol):
    compact = str(symbol or "").upper().replace("/", "").replace("_", "")
    if compact.endswith("OTC"):
        compact = compact[:-3]
    if len(compact) != 6:
        return None
    base, quote = compact[:3], compact[3:]
    if base not in SUPPORTED_CURRENCIES or quote not in SUPPORTED_CURRENCIES:
        return None
    return {base, quote}


def _fetch_calendar(currencies):
    query = urllib.parse.urlencode({
        "currency": ",".join(sorted(currencies)),
        "impact": "high",
        "days": 1,
        "format": "json",
    })
    request = urllib.request.Request(
        API_URL + "?" + query,
        headers={"Accept": "application/json", "User-Agent": "PocketOptionAI-NewsGuard/1.0"},
    )
    with urllib.request.urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise ValueError("Некорректная структура календаря")
    generated = _parse_timestamp(payload.get("generated_at"))
    server_time = _parse_timestamp(payload.get("server_time")) or _parse_timestamp(payload.get("server_time_iso"))
    if generated is None or server_time is None:
        raise ValueError("В календаре отсутствует время формирования")
    if abs(server_time - time.time()) > 10 * 60:
        raise ValueError("Время календаря не синхронизировано")
    if time.time() - generated > MAX_GENERATED_AGE_SECONDS or generated > time.time() + 60:
        raise ValueError("Данные календаря устарели или имеют неверную дату")
    return payload, generated


def get_news_status(symbol, asset_type, now=None):
    """Return CLEAR/BLOCKED/UNKNOWN/NOT_APPLICABLE and a short explanation."""
    asset_type = str(asset_type or "").upper()
    if asset_type == "OTC" or "_OTC" in str(symbol or "").upper() or str(symbol or "").upper().endswith("OTC"):
        return {
            "status": "NOT_APPLICABLE",
            "reason": "Макроэкономический календарь не подтверждает события для OTC-котировок.",
            "source": SOURCE_URL,
        }
    if asset_type != "FOREX":
        return {"status": "NOT_APPLICABLE", "reason": "Экономический календарь применяется только к Forex.", "source": SOURCE_URL}
    currencies = _pair_currencies(symbol)
    if not currencies:
        return {"status": "UNKNOWN", "reason": "Не удалось определить валюты Forex-пары.", "source": SOURCE_URL}

    current = time.time() if now is None else float(now)
    cache_key = tuple(sorted(currencies))
    payload = None
    generated = None
    cached = None
    mono_now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(cache_key)
        if cached and mono_now - cached["stored_at"] < (60 if cached.get("error") else CACHE_TTL_SECONDS):
            payload, generated = cached.get("payload"), cached.get("generated")
            if cached.get("error"):
                return {
                    "status": "UNKNOWN",
                    "reason": "Календарь временно недоступен: " + cached["error"] + ". BUY/SELL заблокирован.",
                    "source": SOURCE_URL,
                }
    if payload is None:
        try:
            payload, generated = _fetch_calendar(currencies)
            # generated_at describes the cached calendar body; server_time is
            # the provider's fresh UTC clock and is authoritative for event timing.
            if generated is None or current - generated > MAX_GENERATED_AGE_SECONDS or generated > current + 60:
                raise ValueError("Данные календаря устарели")
            with _LOCK:
                _CACHE[cache_key] = {
                    "payload": payload, "generated": generated,
                    "stored_at": time.monotonic(), "server_time": _parse_timestamp(payload.get("server_time")),
                }
            cached = _CACHE[cache_key]
        except Exception as exc:
            error_name = type(exc).__name__
            with _LOCK:
                _CACHE[cache_key] = {
                    "payload": None, "generated": None, "stored_at": time.monotonic(),
                    "error": error_name,
                }
            return {
                "status": "UNKNOWN",
                "reason": "Календарь недоступен или не прошёл проверку свежести: " + error_name + ". BUY/SELL заблокирован.",
                "source": SOURCE_URL,
            }
    elif current - generated > MAX_GENERATED_AGE_SECONDS or generated > current + 60:
        return {"status": "UNKNOWN", "reason": "Кэш календаря устарел. BUY/SELL заблокирован.", "source": SOURCE_URL}

    # Advance the provider's UTC clock by elapsed monotonic time since download;
    # do not compare event timestamps against the broker/VPS timezone clock.
    server_clock = _parse_timestamp(payload.get("server_time")) if payload else None
    stored_at = cached.get("stored_at", mono_now) if cached else mono_now
    if server_clock is None:
        return {"status": "UNKNOWN", "reason": "В ответе календаря нет server_time. BUY/SELL заблокирован.", "source": SOURCE_URL}
    event_now = server_clock + max(0.0, mono_now - stored_at)
    if abs(event_now - current) > 10 * 60:
        return {"status": "UNKNOWN", "reason": "Часы календаря и сервера расходятся более чем на 10 минут. BUY/SELL заблокирован.", "source": SOURCE_URL}

    events = payload.get("events")
    if not isinstance(events, list):
        return {"status": "UNKNOWN", "reason": "Некорректный список событий. BUY/SELL заблокирован.", "source": SOURCE_URL}
    candidates = []
    for event in events:
        if not isinstance(event, dict):
            continue
        currency = str(event.get("currency") or "").upper()
        impact = str(event.get("impact") or "").lower()
        status = str(event.get("status") or "").lower()
        if currency not in currencies or impact != "high" or status in {"cancelled", "canceled"}:
            continue
        stamp = _parse_timestamp(event.get("ts")) or _parse_timestamp(event.get("time"))
        if stamp is None:
            return {
                "status": "UNKNOWN",
                "reason": "У важного события " + currency + " некорректное время. BUY/SELL заблокирован.",
                "source": SOURCE_URL,
            }
        if abs(stamp - event_now) <= EVENT_WINDOW_SECONDS:
            candidates.append((stamp, event))
    if candidates:
        stamp, event = min(candidates, key=lambda pair: abs(pair[0] - event_now))
        title = str(event.get("title") or "Важное событие")[:100]
        confidence = str(event.get("confidence") or "unknown").lower()
        status = str(event.get("status") or "scheduled").lower()
        qualifier = (
            "время предварительное" if status == "tentative"
            else "событие перенесено" if status == "moved"
            else "время события"
        )
        if confidence == "sources_disagree":
            qualifier += ", источники расходятся"
        return {
            "status": "BLOCKED",
            "reason": "Высокая важность: " + currency + " · " + title + " (" + qualifier + "). Пауза ±5 минут.",
            "event": title, "currency": currency, "eventTimestamp": stamp,
            "confidence": confidence, "source": SOURCE_URL,
        }
    return {
        "status": "CLEAR",
        "reason": "Свежий календарь не показывает событий высокой важности в окне ±5 минут.",
        "generatedAt": generated, "source": SOURCE_URL,
    }


def apply_news_guard(signal, symbol, asset_type):
    """Fail closed for Forex BUY/SELL when the calendar is blocked or unknown."""
    result = dict(signal)
    news = get_news_status(symbol, asset_type)
    result["newsGuard"] = news
    if result.get("signal") in ("BUY", "SELL") and news["status"] in ("BLOCKED", "UNKNOWN"):
        reason = "News Guard: " + news["reason"]
        result["signal"] = "WAIT"
        result["reasons"] = list(result.get("reasons") or []) + [reason]
        result["newsGuardReason"] = reason
    else:
        result["newsGuardReason"] = None
    return result
