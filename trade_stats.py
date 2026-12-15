"""Lightweight JSONL trade statistics; no SQLite dependency.

On Render's free filesystem this file is ephemeral unless the service has a
persistent disk. Set NOVA_TRADE_STATS_PATH to a mounted persistent path when
one is available.
"""
import json
import os
import threading
from collections import defaultdict


class TradeStatsStore:
    def __init__(self, path=None):
        self.path = path or os.environ.get("NOVA_TRADE_STATS_PATH", "/tmp/nova_trade_stats.jsonl")
        self._lock = threading.RLock()
        self.status = {"backend": "jsonl", "path": self.path, "persistent": bool(os.environ.get("NOVA_TRADE_STATS_PATH")), "available": True}
        self._ensure_parent()

    @classmethod
    def from_environment(cls):
        return cls()

    def _ensure_parent(self):
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)

    def _read(self):
        rows = []
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        item = json.loads(line)
                        if isinstance(item, dict):
                            rows.append(item)
                    except (json.JSONDecodeError, TypeError):
                        continue
        except FileNotFoundError:
            pass
        except OSError as exc:
            self.status.update({"available": False, "error": str(exc)[:180]})
        return rows

    def record_trade(self, trade):
        if not isinstance(trade, dict) or not trade.get("trade_id"):
            raise ValueError("Для записи статистики требуется уникальный trade_id.")
        row = dict(trade)
        row["trade_id"] = str(row["trade_id"])
        with self._lock:
            existing = self._read()
            if any(str(x.get("trade_id")) == row["trade_id"] for x in existing):
                return False
            try:
                self._ensure_parent()
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                self.status.update({"available": True, "error": None})
                return True
            except (OSError, TypeError, ValueError) as exc:
                self.status.update({"available": False, "error": str(exc)[:180]})
                raise

    def summary(self, limit=30):
        with self._lock:
            rows = self._read()
        groups = defaultdict(lambda: {"asset": None, "timeframe": None, "wins": 0, "losses": 0, "draws": 0, "trades": 0, "profit": 0.0})
        for row in rows:
            outcome = str(row.get("outcome") or "").upper()
            if outcome not in ("WIN", "LOSS", "DRAW"):
                continue
            key = (str(row.get("asset") or "UNKNOWN"), str(row.get("timeframe") or "UNKNOWN"))
            item = groups[key]
            item["asset"], item["timeframe"] = key
            item["trades"] += 1
            item["wins" if outcome == "WIN" else "losses" if outcome == "LOSS" else "draws"] += 1
            try:
                item["profit"] += float(row.get("profit") or 0.0)
            except (TypeError, ValueError):
                pass
        result = []
        for item in groups.values():
            resolved = item["wins"] + item["losses"]
            item["win_rate"] = round(item["wins"] * 100.0 / resolved, 2) if resolved else None
            item["profit"] = round(item["profit"], 2)
            result.append(item)
        result.sort(key=lambda x: (x["trades"], x["asset"], x["timeframe"]), reverse=True)
        return result[:max(1, int(limit))]
