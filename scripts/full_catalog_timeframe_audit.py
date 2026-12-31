#!/usr/bin/env python3
"""Read-only full-catalog Pocket Option market coverage audit.

Checks every broker catalogue symbol on all supported timeframes using the
lightweight /api/market_probe endpoint. It never places orders or runs the
expensive walk-forward strategy engine for every symbol.
"""
import json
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
TIMEOUT = 12
PACE_SECONDS = 0.25
REPORT_PATH = Path("artifacts/pocket_option_full_catalog_audit.json")


def request_json(path, timeout=TIMEOUT):
    req = urllib.request.Request(BASE_URL + path, headers={
        "Accept": "application/json",
        "User-Agent": "NOVA-PocketOption-Full-Catalog-Audit/1.0",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {"error": "HTTP " + str(exc.code)}
    except Exception as exc:
        return 0, {"error": type(exc).__name__ + ": " + str(exc)[:180]}


def classify(code, payload):
    if code == 200 and isinstance(payload, dict) and payload.get("quoteReady") is True:
        return "READY" if payload.get("historyReady") is True else "HISTORY_GAP"
    if code == 503 and isinstance(payload, dict) and payload.get("quoteReady") is False:
        return "NO_FRESH_QUOTE"
    return "ERROR"


def main():
    started = datetime.now(timezone.utc).isoformat()
    code, bootstrap = request_json("/api/bootstrap", timeout=60)
    symbols = bootstrap.get("symbols") if isinstance(bootstrap, dict) else None
    if code != 200 or not isinstance(symbols, list) or not symbols:
        raise SystemExit("Cannot load broker catalogue: " + str(bootstrap)[:500])

    # Keep every distinct symbol in the exact order supplied by the broker.
    unique = []
    seen = set()
    for item in symbols:
        symbol = str(item.get("symbol") or "").strip()
        if symbol and symbol not in seen:
            seen.add(symbol)
            unique.append(item)

    total = len(unique) * len(INTERVALS)
    report = {
        "audit_version": "1.0",
        "scope": "Every symbol in the live Pocket Option catalogue × all 18 supported timeframes",
        "mode": "read-only; no orders placed",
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
              " statuses=" + json.dumps(dict(counts), ensure_ascii=False), flush=True)

    for index, market in enumerate(unique, 1):
        symbol = str(market.get("symbol") or "")
        asset_type = market.get("assetType")
        asset_rows = []
        quote_unavailable = False
        for interval in INTERVALS:
            if quote_unavailable:
                row = {
                    "symbol": symbol, "asset_type": asset_type, "interval": interval,
                    "http_status": 503, "status": "SKIPPED_NO_FRESH_QUOTE",
                    "quote_ready": False, "history_ready": False,
                    "error": "Пропущено: для этого актива не получена свежая котировка на первом интервале.",
                }
            else:
                query = urllib.parse.urlencode({"symbol": symbol, "interval": interval})
                http_code, payload = request_json("/api/market_probe?" + query)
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
                if status == "NO_FRESH_QUOTE":
                    quote_unavailable = True
                elif status == "ERROR":
                    report["errors"].append({
                        "symbol": symbol, "interval": interval, "http_status": http_code,
                        "error": row["error"],
                    })
                time.sleep(PACE_SECONDS)

            report["results"].append(row)
            asset_rows.append(row)
            report["completed_checks"] += 1
            if report["completed_checks"] % 25 == 0:
                checkpoint()

        counts = Counter(x["status"] for x in asset_rows)
        report["asset_summary"].append({
            "symbol": symbol, "asset_type": asset_type,
            "ready": counts["READY"],
            "history_gap": counts["HISTORY_GAP"],
            "no_fresh_quote": counts["NO_FRESH_QUOTE"] + counts["SKIPPED_NO_FRESH_QUOTE"],
            "errors": counts["ERROR"],
            "checked_timeframes": len(asset_rows),
        })
        print("ASSET " + str(index) + "/" + str(len(unique)) + " " + symbol +
              " " + json.dumps(dict(counts), ensure_ascii=False), flush=True)
        if index % 5 == 0:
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
