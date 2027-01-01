#!/usr/bin/env python3
"""Read-only live validation of Pocket Option signals on the deployed NOVA API.

This audit never places orders. It checks two representative Forex and two OTC
instruments across every supported timeframe and records all four walk-forward
mode results returned by /api/validate.
"""
import json
import http.cookiejar
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE_URL = os.environ.get(
    "NOVA_BASE_URL",
    "https://pocket-option-ai-l7xh.onrender.com",
).rstrip("/")
INTERVALS = ("3s", "5s", "10s", "15s", "30s", "1m", "2m", "3m", "5m", "10m", "15m", "20m", "30m", "1h", "2h", "3h", "4h", "5h")
REQUEST_TIMEOUT = 45
PROBE_TIMEOUT = 8
VALIDATION_WORKERS = 1  # Serialize expensive validations on the free Render instance.
REPORT_PATH = Path("artifacts/pocket_option_live_audit.json")
COOKIE_JAR = http.cookiejar.CookieJar()
HTTP_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(COOKIE_JAR))
_AUTHENTICATED = False


def ensure_authenticated():
    """Log in once using a GitHub Actions secret; never print or persist the password."""
    global _AUTHENTICATED
    if _AUTHENTICATED:
        return
    password = os.environ.get("NOVA_ACCESS_PASSWORD", "")
    if not password:
        raise SystemExit("Missing GitHub Actions secret NOVA_ACCESS_PASSWORD; private API audit was not run.")
    request = urllib.request.Request(
        BASE_URL + "/access",
        data=urllib.parse.urlencode({"password": password}).encode("utf-8"),
        headers={
            "Accept": "text/html",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "NOVA-PocketOption-Live-Audit/2.0",
        },
        method="POST",
    )
    try:
        with HTTP_OPENER.open(request, timeout=15) as response:
            if response.status != 200 or urllib.parse.urlparse(response.geturl()).path != "/":
                raise SystemExit("Private site login failed; check NOVA_ACCESS_PASSWORD in GitHub Actions secrets.")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit("Private site login failed (" + type(exc).__name__ + "); check the audit secret and deployment.")
    if not any(cookie.name == "session" for cookie in COOKIE_JAR):
        raise SystemExit("Private site login did not establish a session; audit stopped.")
    _AUTHENTICATED = True


HISTORY_GAP_STATUSES = {"INSUFFICIENT_HISTORY", "STALE_HISTORY"}


def market_feed_ready(http_status, health):
    """Require a real accepted broker tick before starting the validation sweep."""
    return (
        http_status == 200 and isinstance(health, dict)
        and health.get("status") in ("connected", "ready")
        and (health.get("marketFeedReady") is True or health.get("quoteStreamReady") is True
             or int(health.get("freshQuoteSymbols") or 0) > 0)
    )


def retryable_http_error(http_status, payload):
    """Retry transient broker/feed failures, not ordinary request validation errors."""
    if http_status in (502, 504):
        return True
    return http_status == 400 and isinstance(payload, dict) and not str(payload.get("error") or "").strip()


def classify_validation(http_status, payload):
    """Separate unavailable historical coverage from actual API/data failures."""
    if http_status != 200 or not isinstance(payload, dict):
        return "issue"
    status = payload.get("status")
    if status == "COMPLETE":
        return "complete"
    if status in HISTORY_GAP_STATUSES:
        return "history_gap"
    return "issue"



def classify_market_probe(http_status, payload):
    """Classify a lightweight live quote/history probe for one catalogue asset."""
    if http_status == 200 and isinstance(payload, dict) and payload.get("quoteReady") is True:
        return "ready" if payload.get("historyReady") is True else "history_gap"
    if http_status == 503 and isinstance(payload, dict) and payload.get("quoteReady") is False:
        return "no_fresh_quote"
    return "issue"

def classify_news_guard(http_status, payload, asset_type):
    """Require a working calendar for Forex; OTC must be explicitly not applicable."""
    if http_status != 200 or not isinstance(payload, dict):
        return "issue"
    news = payload.get("newsGuard")
    if not isinstance(news, dict):
        return "issue"
    status = str(news.get("status", "UNKNOWN")).upper()
    if str(asset_type or "").upper() == "OTC":
        return "not_applicable" if status == "NOT_APPLICABLE" else "issue"
    return "available" if status in ("CLEAR", "BLOCKED") else "issue"


def retryable_network_error(error):
    """Retry only transient transport failures; preserve immediate failure for other errors."""
    if isinstance(error, (TimeoutError, ConnectionError, BrokenPipeError)):
        return True
    if isinstance(error, urllib.error.URLError):
        return isinstance(error.reason, (TimeoutError, ConnectionError, BrokenPipeError))
    return False


def get_json(path, timeout=REQUEST_TIMEOUT):
    for attempt in range(3):
        request = urllib.request.Request(
            BASE_URL + path,
            headers={
                "Accept": "application/json",
                "User-Agent": "NOVA-PocketOption-Live-Audit/2.0",
            },
        )
        try:
            with HTTP_OPENER.open(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
                return response.status, payload
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:
                payload = {"error": "HTTP " + str(exc.code)}
            if retryable_http_error(exc.code, payload) and attempt < 2:
                print("RETRY transient HTTP " + str(exc.code) + " for " + path +
                      " attempt=" + str(attempt + 1), flush=True)
                time.sleep(2 * (attempt + 1))
                continue
            return exc.code, payload
        except Exception as exc:
            if retryable_network_error(exc) and attempt < 2:
                print("RETRY transient network " + type(exc).__name__ + " for " + path +
                      " attempt=" + str(attempt + 1), flush=True)
                time.sleep(2 * (attempt + 1))
                continue
            print("NETWORK/TIMEOUT " + type(exc).__name__ + " for " + path, flush=True)
            return 0, {"error": type(exc).__name__ + ": " + str(exc)[:240]}
    return 0, {"error": "Request failed after retry"}


def choose_samples(symbols):
    """Choose two liquid-looking named samples per category, with catalogue fallbacks."""
    forex = [x for x in symbols if str(x.get("assetType", "")).upper() == "FOREX"]
    otc = [x for x in symbols if str(x.get("assetType", "")).upper() == "OTC"]

    def pick(group, preferred):
        selected = []
        by_symbol = {str(item.get("symbol", "")): item for item in group}
        for symbol in preferred:
            item = by_symbol.get(symbol)
            if item is not None and item not in selected:
                selected.append(item)
            if len(selected) == 2:
                return selected
        for item in group:
            if item not in selected:
                selected.append(item)
            if len(selected) == 2:
                break
        return selected

    selected = pick(forex, ("EURUSD", "GBPUSD", "USDJPY"))
    selected += pick(otc, ("EURUSD_otc", "GBPUSD_otc", "USDJPY_otc"))
    return selected, len(forex), len(otc)


def main():
    ensure_authenticated()
    report = {
        "audit_version": "2.8",
        "audit_scope": "all 18 supported timeframes from 3 seconds through 5 hours on two representative Forex and two OTC samples",
        "validation_policy": {
            "max_historical_validation_samples": 30,
            "max_oos_validation_samples": 100,
            "minimum_resolved_trades": 30,
            "required_win_rate_percent": 85.0,
            "sampling": "chronological out-of-sample; sample step never below timeframe cooldown",
        },
        "started_at": datetime.now(timezone.utc).isoformat(),
        "base_url": BASE_URL,
        "mode": "read-only; no orders placed",
        "intervals": list(INTERVALS),
        "health": {},
        "catalog": {},
        "sample_assets": [],
        "market_probes": [],
        "news_guard_checks": [],
        "market_probe_gaps": [],
        "insufficient_samples": [],
        "validations": [],
        "issues": [],
        "history_gaps": [],
        "performance_gate_misses": [],
    }

    feed_wait_started = time.monotonic()
    status, health = get_json("/api/health", timeout=8)
    while not market_feed_ready(status, health) and time.monotonic() - feed_wait_started < 15:
        print(
            "WAIT broker tick: http=" + str(status) +
            " status=" + str(health.get("status")) +
            " feed_ready=" + str(health.get("marketFeedReady")) +
            " fresh_symbols=" + str(health.get("freshQuoteSymbols")),
            flush=True,
        )
        time.sleep(3)
        status, health = get_json("/api/health", timeout=8)
    report["health"] = {
        "http_status": status, **health,
        "feed_wait_seconds": round(time.monotonic() - feed_wait_started, 1),
    }
    print(
        "HEALTH http=" + str(status) +
        " status=" + str(health.get("status")) +
        " feed_ready=" + str(health.get("marketFeedReady")) +
        " fresh_symbols=" + str(health.get("freshQuoteSymbols")) +
        " wait_seconds=" + str(report["health"]["feed_wait_seconds"]),
        flush=True,
    )
    # Health is a point-in-time snapshot. A free instance may connect its
    # socket before the first tick arrives; per-validation quoteReady below
    # is the authoritative feed check during the sweep.
    if not market_feed_ready(status, health):
        report["health"]["initial_feed_warning"] = (
            "No fresh tick was visible in the initial health snapshot; "
            "per-request quote readiness will determine whether the feed recovers."
        )

    status, bootstrap = get_json("/api/bootstrap", timeout=60)
    symbols = bootstrap.get("symbols") if isinstance(bootstrap, dict) else None
    if status != 200 or not isinstance(symbols, list) or not symbols:
        report["issues"].append(
            "Could not load the Pocket Option instrument catalogue: " +
            str(bootstrap.get("error", "catalog unavailable") if isinstance(bootstrap, dict) else "invalid response")
        )
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("AUDIT_REPORT " + str(REPORT_PATH), flush=True)
        return 2

    selected, forex_count, otc_count = choose_samples(symbols)
    report["catalog"] = {
        "http_status": status,
        "total": len(symbols),
        "forex": forex_count,
        "otc": otc_count,
        "quote_source": bootstrap.get("quoteSource"),
        "market_list_source": bootstrap.get("marketListSource"),
    }
    report["sample_assets"] = [
        {"symbol": x.get("symbol"), "assetType": x.get("assetType")}
        for x in selected
    ]
    print(
        "CATALOG total=" + str(len(symbols)) +
        " forex=" + str(forex_count) + " otc=" + str(otc_count) +
        " samples=" + json.dumps(report["sample_assets"], ensure_ascii=False),
        flush=True,
    )
    if forex_count == 0:
        report["issues"].append("The broker catalogue contains no Forex instruments.")
    if otc_count == 0:
        report["issues"].append("The broker catalogue contains no OTC instruments.")
    if len(selected) < 4:
        report["issues"].append("Two Forex and two OTC samples are required for the expanded audit.")

    # Probe only four representative assets. The previous all-catalogue sweep
    # (100+ requests) overloaded the free web instance and caused health check
    # timeouts. This expands validation coverage without scanning the full catalogue.
    market_probes = list(selected)
    validation_checks = [
        (market, interval)
        for market in selected
        for interval in INTERVALS
    ]
    total = len(market_probes) + len(market_probes) + len(validation_checks)
    report["coverage_plan"] = {
        "representative_forex_otc_live_probe": "1m /api/market_probe for two Forex and two OTC samples; full catalogue counts recorded separately",
        "validation_scope": "all 18 supported timeframes from 3s through 5h; every mode is evaluated on two Forex and two OTC assets",
        "excluded_catalog_assets": len(symbols) - len(market_probes),
        "representative_assets_short_timeframes": [x.get("symbol") for x in selected],
        "market_probe_checks": len(market_probes),
        "live_news_guard_checks": len(market_probes),
        "validation_checks": len(validation_checks),
        "total_checks": total,
    }

    completed = 0

    def checkpoint():
        report["checkpoint_at"] = datetime.now(timezone.utc).isoformat()
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("AUDIT_CHECKPOINT " + str(completed) + "/" + str(total), flush=True)

    for market in market_probes:
        symbol = str(market.get("symbol", ""))
        query = urllib.parse.urlencode({"symbol": symbol, "interval": "1m"})
        code, payload = get_json("/api/market_probe?" + query, timeout=PROBE_TIMEOUT)
        classification = classify_market_probe(code, payload)
        row = {
            "symbol": symbol,
            "asset_type": market.get("assetType"),
            "interval": "1m",
            "http_status": code,
            "status": classification.upper(),
            "quote_ready": payload.get("quoteReady") is True if isinstance(payload, dict) else False,
            "history_ready": payload.get("historyReady") is True if isinstance(payload, dict) else False,
            "closed_candles": payload.get("candleCount") if isinstance(payload, dict) else None,
            "quote_age_seconds": payload.get("quoteAgeSeconds") if isinstance(payload, dict) else None,
            "last_candle_age_seconds": payload.get("lastCandleAgeSeconds") if isinstance(payload, dict) else None,
            "error": payload.get("error") if isinstance(payload, dict) else "Invalid JSON response",
        }
        report["market_probes"].append(row)
        completed += 1

        if classification in ("history_gap", "no_fresh_quote"):
            report["market_probe_gaps"].append({
                "symbol": symbol,
                "status": classification.upper(),
                "closed_candles": row["closed_candles"],
                "error": row["error"],
            })
        elif classification == "issue":
            report["issues"].append(
                symbol + " 1m live probe failed (HTTP " + str(code) + "): " + str(row["error"])
            )

        print(
            "[" + str(completed) + "/" + str(total) + "] PROBE " + symbol +
            " status=" + classification.upper() +
            " quote=" + str(row["quote_ready"]) +
            " history=" + str(row["history_ready"]),
            flush=True,
        )
        time.sleep(0.2)
        if completed % 10 == 0:
            checkpoint()

    # Verify the deployed News Guard against the live public calendar without
    # exposing or downloading raw event lists through the terminal API.
    for market in market_probes:
        symbol = str(market.get("symbol", ""))
        query = urllib.parse.urlencode({"symbol": symbol})
        code, payload = get_json("/api/news_guard?" + query, timeout=PROBE_TIMEOUT)
        news = payload.get("newsGuard", {}) if isinstance(payload, dict) else {}
        status = str(news.get("status", "UNKNOWN")).upper()
        classification = classify_news_guard(code, payload, market.get("assetType"))
        healthy = classification in ("available", "not_applicable")
        row = {
            "symbol": symbol,
            "asset_type": market.get("assetType"),
            "http_status": code,
            "status": status,
            "healthy": healthy,
            "reason": news.get("reason"),
            "source": news.get("source"),
            "raw_events_exposed": payload.get("rawEventsExposed") if isinstance(payload, dict) else None,
        }
        report["news_guard_checks"].append(row)
        completed += 1
        if code != 200 or not healthy:
            report["issues"].append(
                symbol + " News Guard check failed (HTTP " + str(code) +
                ", status " + status + "): " + str(row["reason"] or row.get("error"))
            )
        print(
            "[" + str(completed) + "/" + str(total) + "] NEWS_GUARD " +
            symbol + " status=" + status + " healthy=" + str(healthy),
            flush=True,
        )
        time.sleep(0.2)
        if completed % 10 == 0:
            checkpoint()

    def validate_one(market, interval):
        # Pace requests so one validation finishes before the next expensive
        # analysis begins on Render's single free instance.
        time.sleep(0.75)
        symbol = str(market.get("symbol", ""))
        query = urllib.parse.urlencode({"symbol": symbol, "interval": interval})
        code, payload = get_json("/api/validate?" + query, timeout=REQUEST_TIMEOUT)
        modes = payload.get("modes", {}) if isinstance(payload, dict) else {}
        row = {
            "symbol": symbol,
            "asset_type": market.get("assetType"),
            "interval": interval,
            "http_status": code,
            "status": payload.get("status", "HTTP_ERROR") if isinstance(payload, dict) else "INVALID_RESPONSE",
            "closed_candles": payload.get("closedCandles") if isinstance(payload, dict) else None,
            "required_candles": payload.get("requiredCandles") if isinstance(payload, dict) else None,
            "quote_ready": payload.get("quoteReady") if isinstance(payload, dict) else None,
            "quote_age_seconds": payload.get("quoteAgeSeconds") if isinstance(payload, dict) else None,
            "analysis_prefixes_calculated": payload.get("analysisPrefixesCalculated") if isinstance(payload, dict) else None,
            "modes": modes,
            "error": payload.get("error") if isinstance(payload, dict) else "Invalid JSON response",
        }
        classification = classify_validation(code, payload)
        misses, insufficient = [], []
        for mode_name in ("scalping", "trend", "safe", "sniper"):
            mode = modes.get(mode_name, {})
            mode_status = mode.get("status", "MISSING")
            if mode_status == "WEAK":
                misses.append({
                    "symbol": symbol, "interval": interval, "mode": mode_name,
                    "status": mode_status, "win_rate": mode.get("win_rate"),
                    "resolved_trades": mode.get("resolved_trades"),
                    "minimum_resolved_trades": mode.get("minimum_resolved_trades"),
                })
            elif mode_status == "INSUFFICIENT_SAMPLE":
                insufficient.append({
                    "symbol": symbol, "interval": interval, "mode": mode_name,
                    "resolved_trades": mode.get("resolved_trades"),
                    "minimum_resolved_trades": mode.get("minimum_resolved_trades"),
                })
        return market, interval, row, classification, misses, insufficient

    # A single validation worker avoids concurrent CPU-heavy walk-forward
    # calculations on the free Render instance.
    with ThreadPoolExecutor(max_workers=VALIDATION_WORKERS) as pool:
        futures = [
            pool.submit(validate_one, market, interval)
            for market, interval in validation_checks
        ]
        for future in as_completed(futures):
            market, interval, row, classification, misses, insufficient = future.result()
            symbol = row["symbol"]
            report["validations"].append(row)
            report["performance_gate_misses"].extend(misses)
            report["insufficient_samples"].extend(insufficient)
            completed += 1

            if classification == "issue":
                report["issues"].append(
                    symbol + " " + interval + ": validation status " +
                    str(row["status"]) + " (HTTP " + str(row["http_status"]) + ")."
                )
            elif classification == "history_gap":
                report["history_gaps"].append({
                    "symbol": symbol, "interval": interval, "status": row["status"],
                    "closed_candles": row["closed_candles"],
                    "required_candles": row["required_candles"],
                    "message": row["error"],
                })

            print(
                "[" + str(completed) + "/" + str(total) + "] VALIDATE " +
                symbol + " " + interval + " status=" + str(row["status"]) +
                " candles=" + str(row["closed_candles"]) +
                " modes=" + ",".join(
                    name + ":" + str(row["modes"].get(name, {}).get("status", "MISSING"))
                    for name in ("scalping", "trend", "safe", "sniper")
                ),
                flush=True,
            )
            if completed % 10 == 0:
                checkpoint()

    # Keep report ordering deterministic even though requests finish out of order.
    interval_order = {name: index for index, name in enumerate(INTERVALS)}
    symbol_order = {str(item.get("symbol", "")): index for index, item in enumerate(selected)}
    report["validations"].sort(
        key=lambda item: (symbol_order.get(item["symbol"], 999), interval_order.get(item["interval"], 999))
    )

    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("AUDIT_REPORT " + str(REPORT_PATH), flush=True)
    print(
        "AUDIT_SUMMARY " + json.dumps({
            "market_probes": len(report["market_probes"]),
            "news_guard_checks": len(report["news_guard_checks"]),
            "market_probe_gaps": len(report["market_probe_gaps"]),
            "validations": len(report["validations"]),
            "runtime_issues": len(report["issues"]),
            "historical_coverage_gaps": len(report["history_gaps"]),
            "performance_gate_misses": len(report["performance_gate_misses"]),
            "insufficient_samples": len(report["insufficient_samples"]),
        }, ensure_ascii=False),
        flush=True,
    )
    quote_observed = (
        any(row.get("quote_ready") is True for row in report["market_probes"])
        or any(row.get("quote_ready") is True for row in report["validations"])
    )
    if not quote_observed:
        report["issues"].append(
            "No probe or validation request confirmed a fresh Pocket Option broker quote."
        )
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 1 if report["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
