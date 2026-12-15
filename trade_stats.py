"""JSON-file DEMO trade ledger and per-market performance aggregates.

Uses only the Python standard library. Set NOVA_HISTORY_PATH to choose the
history file location. The default /tmp path is ephemeral on Render's free
filesystem and can be lost when an instance is replaced or redeployed.
"""
import json
import os
import tempfile
import threading


class TradeStatsStore:
    def __init__(self, file_path=None):
        configured_path = os.environ.get("NOVA_HISTORY_PATH")
        self.file_path = file_path or configured_path or "/tmp/nova_history.json"
        self.status = "JSON_CONFIGURED_PATH" if configured_path else (
            "JSON_LOCAL_FILE" if file_path else "JSON_EPHEMERAL"
        )
        self._lock = threading.RLock()
        self._initialize()

    @classmethod
    def from_environment(cls):
        return cls()

    def _read_rows(self):
        try:
            with open(self.file_path, "r", encoding="utf-8") as stream:
                payload = json.load(stream)
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError) as exc:
            # Never turn a damaged/unreadable ledger into an empty one: the next
            # write would otherwise silently overwrite recoverable trade history.
            raise RuntimeError("DEMO trade history is unreadable; refusing to overwrite it.") from exc
        if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
            raise RuntimeError("DEMO trade history has an invalid format; refusing to overwrite it.")
        return payload

    def _write_rows(self, rows):
        directory = os.path.dirname(os.path.abspath(self.file_path))
        os.makedirs(directory, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(prefix=".nova-history-", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(rows, stream, ensure_ascii=False, separators=(",", ":"), default=str)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.file_path)
        finally:
            try:
                if os.path.exists(temp_path):
                    os.unlink(temp_path)
            except OSError:
                pass

    def _initialize(self):
        with self._lock:
            if not os.path.exists(self.file_path):
                self._write_rows([])

    def record_trade(self, trade):
        row = dict(trade)
        trade_id = str(row["trade_id"])
        asset = str(row["asset"])
        timeframe = str(row["timeframe"])
        outcome = str(row["outcome"]).upper()
        if outcome not in ("WIN", "LOSS", "DRAW"):
            raise ValueError("Unknown trade outcome")
        row.update({
            "trade_id": trade_id,
            "asset": asset,
            "timeframe": timeframe,
            "outcome": outcome,
            "profit": float(row.get("profit") or 0),
        })
        if row.get("quality_score") is not None:
            row["quality_score"] = float(row["quality_score"])
        with self._lock:
            rows = self._read_rows()
            if any(str(existing.get("trade_id")) == trade_id for existing in rows):
                return False
            rows.append(row)
            rows = rows[-5000:]
            self._write_rows(rows)
        return True

    def history(self, limit=500):
        limit = max(1, min(5000, int(limit)))
        with self._lock:
            rows = self._read_rows()
        return list(reversed(rows[-limit:]))

    def summary(self, limit=30):
        limit = max(0, int(limit))
        with self._lock:
            rows = self._read_rows()
        groups = {}
        for item in rows:
            key = (str(item.get("asset", "")), str(item.get("timeframe", "")))
            row = groups.setdefault(key, {
                "asset": key[0], "timeframe": key[1], "trades": 0,
                "wins": 0, "losses": 0, "draws": 0,
                "net_profit": 0.0, "quality_total": 0.0, "quality_count": 0,
            })
            row["trades"] += 1
            outcome = str(item.get("outcome", "")).upper()
            if outcome == "WIN":
                row["wins"] += 1
            elif outcome == "LOSS":
                row["losses"] += 1
            elif outcome == "DRAW":
                row["draws"] += 1
            row["net_profit"] += float(item.get("profit") or 0)
            quality = item.get("quality_score")
            if quality is not None:
                row["quality_total"] += float(quality)
                row["quality_count"] += 1
        result = []
        for row in groups.values():
            row["resolved_trades"] = row["wins"] + row["losses"]
            row["win_rate"] = (
                round(row["wins"] * 100.0 / row["resolved_trades"], 2)
                if row["resolved_trades"] else 0.0
            )
            row["avg_quality"] = (
                round(row["quality_total"] / row["quality_count"], 2)
                if row["quality_count"] else None
            )
            row["net_profit"] = round(row["net_profit"], 4)
            row.pop("quality_total")
            row.pop("quality_count")
            result.append(row)
        result.sort(key=lambda item: (item["trades"], item["net_profit"]), reverse=True)
        return result[:limit]
