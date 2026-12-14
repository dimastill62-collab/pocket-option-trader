#!/usr/bin/env python3
"""Read-only deep-history OOS check for the strongest candidates from the live scan."""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from nova_auto_agent import DemoAutoAgent
from signal_accuracy import walk_forward_validate

BASE_URL = os.environ.get("NOVA_BASE_URL", "https://nova-pocketoption.onrender.com").rstrip("/")
REQUEST_TIMEOUT = 110
OUTPUT = Path("artifacts/deep_history_validation.json")
CANDIDATES = (
    {"symbol": "XPTUSD_otc", "interval": "1m", "expected_side": "BUY"},
    {"symbol": "LBPUSD_otc", "interval": "15s", "expected_side": "BUY"},
    {"symbol": "USDIDR_otc", "interval": "15s", "expected_side": "SELL"},
)


def fetch_json(path):
    request = urllib.request.Request(
        BASE_URL + path,
        headers={
            "Accept": "application/json",
            "User-Agent": "NOVA-Deep-History-OOS-Audit/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {"error": str(exc)[:240]}
    except Exception as exc:
        return 0, {"error": type(exc).__name__ + ": " + str(exc)[:240]}


def validate_candidate(candidate):
    query = urllib.parse.urlencode({
        "symbol": candidate["symbol"],
        "interval": candidate["interval"],
        "count": 1500,
        "deep": 1,
    })
    code, payload = fetch_json("/api/candles?" + query)
    raw = payload.get("candles", []) if code == 200 and isinstance(payload, dict) else []
    closed = DemoAutoAgent._closed_candles(raw, candidate["interval"])
    if len(closed) >= 120:
        signal = DemoAutoAgent._quality_signal(closed)
        validation = walk_forward_validate(
            closed,
            DemoAutoAgent._quality_signal,
            timeframe=candidate["interval"],
            required_side=candidate["expected_side"],
        )
    else:
        signal = {
            "signal": "WAIT",
            "quality_score": 0,
            "buy_votes": 0,
            "sell_votes": 0,
            "available_factors": 0,
            "factors": [],
        }
        validation = {
            "status": "INSUFFICIENT_SAMPLE",
            "win_rate": None,
            "wins": 0,
            "losses": 0,
            "draws": 0,
            "folds": [],
            "minimum_resolved_trades": 30,
            "required_win_rate": 85.0,
        }

    current_matches = (
        signal.get("signal") == candidate["expected_side"]
        and int(signal.get("quality_score") or 0) >= 80
    )
    validation_status = validation.get("status", "UNKNOWN")
    if code != 200:
        status = "HISTORY_ERROR"
    elif not current_matches:
        status = "CURRENT_SIGNAL_CHANGED"
    else:
        status = validation_status

    resolved = int(validation.get("wins", 0) + validation.get("losses", 0))
    return {
        "symbol": candidate["symbol"],
        "interval": candidate["interval"],
        "expected_side": candidate["expected_side"],
        "current_signal": signal.get("signal"),
        "current_signal_matches": current_matches,
        "quality_score": signal.get("quality_score"),
        "buy_votes": signal.get("buy_votes"),
        "sell_votes": signal.get("sell_votes"),
        "available_factors": signal.get("available_factors"),
        "factor_rows": len(signal.get("factors") or []),
        "raw_candles": len(raw),
        "closed_candles": len(closed),
        "history_http_status": code,
        "validation_status": validation_status,
        "status": status,
        "win_rate": validation.get("win_rate"),
        "resolved_trades": resolved,
        "wins": validation.get("wins", 0),
        "losses": validation.get("losses", 0),
        "draws": validation.get("draws", 0),
        "required_win_rate": validation.get("required_win_rate", 85.0),
        "minimum_resolved_trades": validation.get("minimum_resolved_trades", 30),
        "folds": validation.get("folds", []),
        "method": validation.get("method"),
        "error": payload.get("error") if isinstance(payload, dict) else None,
    }


def main():
    report = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "base_url": BASE_URL,
        "mode": "read-only; no orders placed; DEMO agent not started",
        "candidates": [],
        "issues": [],
    }
    code, health = fetch_json("/api/health")
    report["health"] = {"http_status": code, **health}
    if code != 200 or health.get("status") != "connected":
        report["issues"].append("Pocket Option market-data health is not connected.")

    for candidate in CANDIDATES:
        result = validate_candidate(candidate)
        report["candidates"].append(result)
        print(
            "OOS " + result["symbol"] + " " + result["interval"] +
            " expected=" + result["expected_side"] +
            " current=" + str(result["current_signal"]) +
            " status=" + result["status"] +
            " win_rate=" + str(result["win_rate"]) +
            " resolved=" + str(result["resolved_trades"]) +
            " candles=" + str(result["closed_candles"]),
            flush=True,
        )
        if result["status"] != "PASS":
            report["issues"].append(
                result["symbol"] + " " + result["interval"] +
                ": не прошёл допуск 85% / 30 сделок (" +
                str(result["status"]) + ")."
            )

    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT " + str(OUTPUT))
    print("ISSUES " + json.dumps(report["issues"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
