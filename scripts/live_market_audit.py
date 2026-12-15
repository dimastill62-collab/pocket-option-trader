#!/usr/bin/env python3
"""Read-only live audit of Pocket Option market data and NOVA scanner."""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BASE_URL = os.environ.get("NOVA_BASE_URL", "https://nova-pocketoption.onrender.com").rstrip("/")
INTERVALS = ("5s", "10s", "15s", "30s", "45s", "1m")
REQUEST_TIMEOUT = 75
REPORT_PATH = Path("artifacts/pocket_option_live_audit.json")

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
from nova_auto_agent import DemoAutoAgent
from signal_accuracy import walk_forward_validate


def get_json(path, timeout=REQUEST_TIMEOUT):
    request = urllib.request.Request(
        BASE_URL + path,
        headers={"Accept": "application/json", "User-Agent": "NOVA-PocketOption-Live-Audit/1.1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except Exception:
            payload = {"error": str(exc)}
        return exc.code, payload
    except Exception as exc:
        return 0, {"error": type(exc).__name__ + ": " + str(exc)[:240]}


def main():
    report = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "base_url": BASE_URL,
        "mode": "read-only; no orders placed",
        "intervals": list(INTERVALS),
        "health": {},
        "broker_status": {},
        "catalog": {},
        "scans": {},
        "validations": [],
        "issues": [],
    }

    status, health = get_json("/api/health")
    report["health"] = {"http_status": status, **health}
    print(f"HEALTH http={status} status={health.get('status', 'unknown')}")

    status, bootstrap = get_json("/api/bootstrap")
    if status != 200 or not isinstance(bootstrap.get("symbols"), list):
        report["catalog"] = {"http_status": status, "error": bootstrap.get("error", "catalog unavailable")}
        report["issues"].append("Не удалось получить каталог рынков Pocket Option.")
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("FATAL: bootstrap/catalog unavailable; report saved.")
        return 2

    symbols = bootstrap["symbols"]
    forex = sum(1 for item in symbols if str(item.get("assetType", "")).upper() == "FOREX")
    otc = sum(1 for item in symbols if str(item.get("assetType", "")).upper() == "OTC")
    report["catalog"] = {
        "http_status": status,
        "total": len(symbols),
        "forex": forex,
        "otc": otc,
        "quote_source": bootstrap.get("quoteSource"),
        "market_list_source": bootstrap.get("marketListSource"),
        "symbols": [item.get("symbol") for item in symbols],
    }
    print(f"CATALOG total={len(symbols)} forex={forex} otc={otc} quote_source={bootstrap.get('quoteSource')}")

    status, agent = get_json("/api/agent/status")
    report["broker_status"] = {
        "http_status": status,
        "market_data_connected": agent.get("market_data_connected"),
        "market_data_status": agent.get("market_data_status"),
        "broker_connected": agent.get("broker_connected"),
        "demo_confirmed": agent.get("demo_confirmed"),
        "account_mode": agent.get("account_mode"),
        "broker_status": agent.get("broker_status"),
        "connection_error": agent.get("connection_error"),
        "running": agent.get("running"),
    }
    print("BROKER " + json.dumps(report["broker_status"], ensure_ascii=False))

    # Audit the settled trade ledger without exposing trade identifiers or account data.
    history_status, history_payload = get_json("/api/agent/history.json")
    history_rows = history_payload if isinstance(history_payload, list) else []
    settled_rows = [
        row for row in history_rows
        if str(row.get("status", "")).upper() in ("WIN", "LOSS", "DRAW")
    ]
    missing_balances = [
        row for row in settled_rows
        if row.get("balance_before") is None or row.get("balance_after") is None
    ]
    report["trade_history"] = {
        "http_status": history_status,
        "records": len(history_rows),
        "settled_records": len(settled_rows),
        "settled_records_missing_balance": len(missing_balances),
        "balance_fields_present": len(settled_rows) - len(missing_balances),
    }
    print("TRADE_HISTORY " + json.dumps(report["trade_history"], ensure_ascii=False))

    total_checks = len(symbols) * len(INTERVALS)
    completed = 0
    for interval in INTERVALS:
        summary = {
            "total": len(symbols),
            "completed": 0,
            "buy": 0,
            "sell": 0,
            "wait": 0,
            "no_data": 0,
            "http_errors": 0,
            "factor_count_errors": 0,
            "candle_history_errors": 0,
            "threshold_errors": 0,
            "results": [],
        }
        def fetch_market(pair):
            offset, market = pair
            query = urllib.parse.urlencode({"interval": interval, "offset": offset, "limit": 1})
            code, payload = get_json("/api/scan?" + query, timeout=35)
            return offset, market, code, payload

        # Run a small bounded pool: three concurrent read-only scans reduce
        # wall time without saturating the single-instance free Render service.
        with ThreadPoolExecutor(max_workers=3) as scan_pool:
          for offset, market, code, payload in scan_pool.map(fetch_market, enumerate(symbols)):
            symbol = market.get("symbol", f"offset-{offset}")
            result_rows = payload.get("results") if isinstance(payload, dict) else None

            if code != 200 or not isinstance(result_rows, list) or len(result_rows) != 1:
                summary["http_errors"] += 1
                row = {
                    "symbol": symbol,
                    "signal": "REQUEST_ERROR",
                    "http_status": code,
                    "error": payload.get("error", "expected exactly one market result") if isinstance(payload, dict) else "invalid response",
                }
            else:
                row = result_rows[0]
                row = {
                    "symbol": row.get("symbol", symbol),
                    "signal": row.get("signal", "UNKNOWN"),
                    "buy_votes": row.get("buy_votes"),
                    "sell_votes": row.get("sell_votes"),
                    "available_factors": row.get("available_factors"),
                    "unavailable_factors": row.get("unavailable_factors"),
                    "buy_neutral_sell_votes": [
                        row.get("buy_votes"), row.get("neutral_votes"), row.get("sell_votes")
                    ],
                    "factor_rows": len(row.get("factors") or []),
                    "candles": row.get("candles"),
                    "candle_age_seconds": row.get("candle_age_seconds"),
                    "error": row.get("error"),
                }
                signal = row["signal"]
                if signal in ("BUY", "SELL", "WAIT", "NO_DATA"):
                    summary[signal.lower()] += 1
                if signal != "NO_DATA":
                    if row["factor_rows"] != 50:
                        summary["factor_count_errors"] += 1
                    vote_values = row.get("buy_neutral_sell_votes") or []
                    if (
                        len(vote_values) != 3
                        or any(not isinstance(value, int) for value in vote_values)
                        or sum(vote_values) + int(row.get("unavailable_factors") or 0) != 50
                        or int(row.get("available_factors") or 0) + int(row.get("unavailable_factors") or 0) != 50
                    ):
                        summary["factor_count_errors"] += 1
                    if not isinstance(row.get("candles"), int) or row["candles"] < 120:
                        summary["candle_history_errors"] += 1
                if signal == "BUY" and not (int(row.get("buy_votes") or 0) >= 40 and int(row.get("sell_votes") or 0) <= 5):
                    summary["threshold_errors"] += 1
                if signal == "SELL" and not (int(row.get("sell_votes") or 0) >= 40 and int(row.get("buy_votes") or 0) <= 5):
                    summary["threshold_errors"] += 1

            summary["results"].append(row)
            summary["completed"] += 1
            completed += 1
            print(
                f"[{completed}/{total_checks}] {interval} {symbol}: {row['signal']} "
                f"BUY={row.get('buy_votes', '-')} SELL={row.get('sell_votes', '-')} "
                f"candles={row.get('candles', '-')} factors={row.get('factor_rows', '-')}",
                flush=True,
            )

        report["scans"][interval] = summary
        print(
            f"INTERVAL {interval}: {summary['completed']}/{summary['total']} "
            f"BUY={summary['buy']} SELL={summary['sell']} WAIT={summary['wait']} "
            f"NO_DATA={summary['no_data']} HTTP_ERRORS={summary['http_errors']} "
            f"FACTOR_ERRORS={summary['factor_count_errors']} "
            f"CANDLE_ERRORS={summary['candle_history_errors']} "
            f"THRESHOLD_ERRORS={summary['threshold_errors']}",
            flush=True,
        )

    # Only strong scan candidates trigger the slower deep-history request.
    # This keeps the broad market audit inexpensive while checking the actual
    # 85% / 30 resolved OOS-trade gate on broker candles.
    for interval, summary in report["scans"].items():
        for candidate in summary["results"]:
            side = candidate.get("signal")
            if side not in ("BUY", "SELL"):
                continue
            query = urllib.parse.urlencode({
                "symbol": candidate["symbol"], "interval": interval,
                "count": 1500, "deep": 1
            })
            code, payload = get_json("/api/candles?" + query, timeout=180)
            closed = DemoAutoAgent._closed_candles(payload.get("candles", []) if isinstance(payload, dict) else [], interval) if code == 200 else []
            current = DemoAutoAgent._quality_signal(closed) if len(closed) >= 120 else {
                "signal": "WAIT", "quality_score": 0, "buy_votes": 0,
                "sell_votes": 0, "available_factors": 0, "factors": []
            }
            if code != 200:
                status = "HISTORY_ERROR"
                validation = {}
            elif current.get("signal") != side or int(current.get("quality_score") or 0) < 80:
                status = "SIGNAL_CHANGED"
                validation = {}
            else:
                validation = walk_forward_validate(
                    closed, DemoAutoAgent._quality_signal,
                    timeframe=interval, required_side=side
                )
                status = validation.get("status", "UNKNOWN")
            result = {
                "symbol": candidate["symbol"],
                "interval": interval,
                "shallow_signal": side,
                "deep_signal": current.get("signal"),
                "deep_candles": len(closed),
                "available_factors": current.get("available_factors"),
                "quality_score": current.get("quality_score"),
                "buy_votes": current.get("buy_votes"),
                "sell_votes": current.get("sell_votes"),
                "status": status,
                "win_rate": validation.get("win_rate"),
                "resolved_trades": int(validation.get("wins", 0) + validation.get("losses", 0)),
                "required_win_rate": validation.get("required_win_rate", 85.0),
                "minimum_resolved_trades": validation.get("minimum_resolved_trades", 30),
                "folds": validation.get("folds", []),
                "history_http_status": code,
                "error": payload.get("error") if isinstance(payload, dict) else None,
            }
            report["validations"].append(result)
            print(
                "OOS " + candidate["symbol"] + " " + interval +
                " status=" + status + " win_rate=" + str(result["win_rate"]) +
                " resolved=" + str(result["resolved_trades"]) +
                " deep_candles=" + str(result["deep_candles"]),
                flush=True,
            )

    if forex == 0:
        report["issues"].append("В каталоге нет Forex-активов.")
    if otc == 0:
        report["issues"].append("В каталоге нет OTC-активов.")
    if health.get("status") != "connected":
        report["issues"].append("Pocket Option market-data health не подтвердил подключение.")
    if not report["broker_status"].get("market_data_connected"):
        report["issues"].append("Статус market-data WebSocket не подтверждён.")
    if not report["broker_status"].get("broker_connected"):
        report["issues"].append("Отдельное брокерское соединение для DEMO не подтверждено.")
    if report["broker_status"].get("demo_confirmed") is not True:
        report["issues"].append("DEMO-режим не подтверждён; сделки не запускались.")
    if report["trade_history"].get("http_status") != 200:
        report["issues"].append("Не удалось прочитать историю DEMO-сделок.")
    if report["trade_history"].get("settled_records_missing_balance", 0):
        report["issues"].append("В истории есть закрытые сделки без баланса до или после расчёта.")

    for item in report["validations"]:
        if item["status"] != "PASS":
            report["issues"].append(
                item["symbol"] + " " + item["interval"] +
                ": OOS-проверка не пройдена (" + str(item["status"]) +
                ", " + str(item["win_rate"]) + "%, " +
                str(item["resolved_trades"]) + " разрешённых сделок)."
            )

    for interval, summary in report["scans"].items():
        if summary["completed"] != summary["total"]:
            report["issues"].append(f"{interval}: проверены не все активы.")
        for key in ("http_errors", "factor_count_errors", "candle_history_errors", "threshold_errors"):
            if summary[key]:
                report["issues"].append(f"{interval}: {key}={summary[key]}.")
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("AUDIT_REPORT " + str(REPORT_PATH))
    print("AUDIT_ISSUES " + json.dumps(report["issues"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
