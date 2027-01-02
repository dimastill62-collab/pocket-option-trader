#!/usr/bin/env python3
"""Read-only full-catalog audit of live quote and recent candle coverage.

The market_probe endpoint checks 50 fresh closed candles. Sub-minute intervals
use the current tick buffer; minute-and-higher intervals use broker history.
HISTORY_GAP means the probe could not establish 50 fresh closed candles, not
that the broker has no data. Each symbol is checked sequentially because
concurrent symbol switches can race the broker's single chart stream and
produce false NO_FRESH_QUOTE results.
"""
import json
import http.cookiejar
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BASE_URL = os.environ.get("NOVA_BASE_URL", "https://pocket-option-ai-l7xh.onrender.com").rstrip("/")
INTERVALS = ("3s", "5s", "10s", "15s", "30s", "1m", "2m", "3m", "5m", "10m", "15m", "20m", "30m", "1h", "2h", "3h", "4h", "5h")
TIMEOUT = 20
SHORT_INTERVAL_TIMEOUT = 45  # Bounded 1s tick-history backfill for 15s/30s probes.
SLOW_INTERVAL_TIMEOUT = 115  # 2h deep history can page for up to 110s inside Gunicorn's 120s worker timeout.
PACE_SECONDS = 0.25
RETRIES = 2
MAX_WORKERS = 1  # Pocket Option exposes one chart stream; concurrent symbols race changeSymbol and create false 503s
REPORT_PATH = Path("artifacts/pocket_option_full_catalog_audit.json")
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
            "User-Agent": "NOVA-PocketOption-Full-Catalog-Audit/1.2",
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


def request_json(path, timeout=TIMEOUT):
    req = urllib.request.Request(BASE_URL + path, headers={
        "Accept": "application/json",
        "User-Agent": "NOVA-PocketOption-Full-Catalog-Audit/1.2",
    })
    last_error = None
    for attempt in range(RETRIES + 1):
        try:
            with HTTP_OPENER.open(req, timeout=timeout) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:
                payload = {"error": "HTTP " + str(exc.code)}
            if exc.code not in (502, 503, 504) or attempt >= RETRIES:
                return exc.code, payload
            last_error = payload
        except Exception as exc:
            last_error = {"error": type(exc).__name__ + ": " + str(exc)[:180]}
            if attempt >= RETRIES:
                return 0, last_error
        time.sleep(1.0 * (attempt + 1))
    return 0, last_error or {"error": "request failed"}


def classify(code, payload):
    if code == 200 and isinstance(payload, dict) and payload.get("quoteReady") is True:
        return "READY" if payload.get("historyReady") is True else "HISTORY_GAP"
    if code == 503 and isinstance(payload, dict) and payload.get("quoteReady") is False:
        return "NO_FRESH_QUOTE"
    return "ERROR"


def check_symbol(market):
    symbol = str(market.get("symbol") or "")
    asset_type = market.get("assetType")
    rows = []
    # Each timeframe is tested independently. A missing quote at one interval
    # must not suppress checks for other intervals.
    for interval in INTERVALS:
        params = {"symbol": symbol, "interval": interval}
        if interval in ("15s", "30s"):
            # Request broker-backed tick history for the two shallowest
            # timeframes; this is still real data and remains single-worker.
            params["deep"] = "1"
        query = urllib.parse.urlencode(params)
        request_timeout = (
            SLOW_INTERVAL_TIMEOUT if interval == "2h"
            else SHORT_INTERVAL_TIMEOUT if interval in ("15s", "30s")
            else TIMEOUT
        )
        http_code, payload = request_json("/api/market_probe?" + query, timeout=request_timeout)
        status = classify(http_code, payload)
        row = {
            "symbol": symbol, "asset_type": asset_type, "interval": interval,
            "http_status": http_code, "status": status,
            "quote_ready": payload.get("quoteReady") is True if isinstance(payload, dict) else False,
            "history_ready": payload.get("historyReady") is True if isinstance(payload, dict) else False,
            "closed_candles": payload.get("candleCount") if isinstance(payload, dict) else None,
            "quote_age_seconds": payload.get("quoteAgeSeconds") if isinstance(payload, dict) else None,
            "last_candle_age_seconds": payload.get("lastCandleAgeSeconds") if isinstance(payload, dict) else None,
            "error": payload.get("error") if isinstance(payload, dict) else "Invalid JSON response",
        }
        rows.append(row)
        time.sleep(PACE_SECONDS)

    counts = Counter(x["status"] for x in rows)
    summary = {
        "symbol": symbol, "asset_type": asset_type,
        "ready": counts["READY"],
        "history_gap": counts["HISTORY_GAP"],
        "no_fresh_quote": counts["NO_FRESH_QUOTE"],
        "errors": counts["ERROR"],
        "checked_timeframes": len(rows),
    }
    return rows, summary


def main():
    ensure_authenticated()
    started = datetime.now(timezone.utc).isoformat()
    code, bootstrap = request_json("/api/bootstrap", timeout=45)
    symbols = bootstrap.get("symbols") if isinstance(bootstrap, dict) else None
    if code != 200 or not isinstance(symbols, list) or not symbols:
        raise SystemExit("Cannot load broker catalogue: " + str(bootstrap)[:500])

    unique = []
    seen = set()
    for item in symbols:
        symbol = str(item.get("symbol") or "").strip()
        if symbol and symbol not in seen:
            seen.add(symbol)
            unique.append(item)

    total = len(unique) * len(INTERVALS)
    report = {
        "audit_version": "1.2",
        "scope": "Every symbol in the live Pocket Option catalogue × all 18 supported timeframes; live tick buffer for sub-minute intervals and broker history for 1m+",
        "history_probe_mode": "sub-minute: live tick buffer; 1m and higher: broker history path",
        "history_gap_definition": "Fewer than 50 fresh closed candles in the market_probe response; for sub-minute intervals this is a shallow tick-buffer result and does not rule out a deep backfill",
        "mode": "read-only; no orders placed; single-worker bounded low-load audit with transient retries",
        "request_timeout_seconds": {"default": TIMEOUT, "15s/30s": SHORT_INTERVAL_TIMEOUT, "2h": SLOW_INTERVAL_TIMEOUT},
        "request_retries": RETRIES,
        "base_url": BASE_URL,
        "started_at": started,
        "catalog_total": len(unique),
        "catalog_forex": sum(str(x.get("assetType", "")).upper() == "FOREX" for x in unique),
        "catalog_otc": sum(str(x.get("assetType", "")).upper() == "OTC" for x in unique),
        "intervals": list(INTERVALS),
        "planned_checks": total,
        "completed_checks": 0,
        "results": [],
        "asset_summary": [],
        "errors": [],
    }
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)

    def checkpoint():
        report["checkpoint_at"] = datetime.now(timezone.utc).isoformat()
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        counts = Counter(x["status"] for x in report["results"])
        print("FULL_AUDIT_CHECKPOINT " + str(report["completed_checks"]) + "/" + str(total) +
              " assets=" + str(len(report["asset_summary"])) + "/" + str(len(unique)) +
              " statuses=" + json.dumps(dict(counts), ensure_ascii=False), flush=True)

    # Keep one worker: Pocket Option has a shared chart stream, so even two
    # simultaneous symbol changes can race and create false missing-quote results.
    def audit_one(market):
        try:
            return check_symbol(market)
        except Exception as exc:
            symbol = str(market.get("symbol") or "")
            asset_type = market.get("assetType")
            rows = [{
                "symbol": symbol, "asset_type": asset_type, "interval": interval,
                "http_status": 0, "status": "ERROR", "quote_ready": False,
                "history_ready": False,
                "error": type(exc).__name__ + ": " + str(exc)[:180],
            } for interval in INTERVALS]
            summary = {
                "symbol": symbol, "asset_type": asset_type, "ready": 0,
                "history_gap": 0, "no_fresh_quote": 0,
                "errors": len(rows), "checked_timeframes": len(rows),
            }
            return rows, summary

    completed_assets = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(audit_one, market): market for market in unique}
        for future in as_completed(futures):
            rows, summary = future.result()
            completed_assets += 1
            report["results"].extend(rows)
            report["asset_summary"].append(summary)
            report["completed_checks"] += len(rows)
            for row in rows:
                if row["status"] == "ERROR":
                    report["errors"].append({
                        "symbol": row["symbol"], "interval": row["interval"],
                        "http_status": row["http_status"], "error": row.get("error"),
                    })
            counts = Counter(x["status"] for x in rows)
            print("ASSET " + str(completed_assets) + "/" + str(len(unique)) + " " +
                  summary["symbol"] + " " + json.dumps(dict(counts), ensure_ascii=False), flush=True)
            checkpoint()

    counts = Counter(x["status"] for x in report["results"])
    report["status_totals"] = dict(counts)
    report["assets_with_all_18_ready"] = sum(x["ready"] == len(INTERVALS) for x in report["asset_summary"])
    report["assets_with_any_gap"] = sum(x["history_gap"] > 0 for x in report["asset_summary"])
    report["assets_with_no_fresh_quote"] = sum(x["no_fresh_quote"] > 0 for x in report["asset_summary"])
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("FULL_AUDIT_SUMMARY " + json.dumps({
        "assets": len(unique), "planned": total, "completed": report["completed_checks"],
        "statuses": dict(counts), "assets_with_all_18_ready": report["assets_with_all_18_ready"],
        "assets_with_any_gap": report["assets_with_any_gap"],
        "assets_with_no_fresh_quote": report["assets_with_no_fresh_quote"],
        "errors": len(report["errors"]),
    }, ensure_ascii=False), flush=True)
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
