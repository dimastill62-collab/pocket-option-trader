"""SQLite-backed DEMO trade ledger and per-market performance aggregates.

Uses Python's standard-library sqlite3; no Supabase or external database.
Set NOVA_DB_PATH to a mounted persistent-disk path for durable Render storage.
The default /tmp path survives worker-thread activity but is ephemeral across
instance replacement/redeploy on Render's free filesystem.
"""
import json
import os
import sqlite3
import threading


class TradeStatsStore:
    def __init__(self, db_path=None):
        configured_path = os.environ.get("NOVA_DB_PATH")
        self.db_path = db_path or configured_path or "/tmp/nova_history.sqlite3"
        if configured_path:
            self.status = "SQLITE_PERSISTENT_PATH"
        elif db_path:
            self.status = "SQLITE_LOCAL_FILE"
        else:
            self.status = "SQLITE_EPHEMERAL"
        self._lock = threading.RLock()
        self._initialize()

    @classmethod
    def from_environment(cls):
        return cls()

    def _connect(self):
        connection = sqlite3.connect(self.db_path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=15000")
        return connection

    def _initialize(self):
        directory = os.path.dirname(os.path.abspath(self.db_path))
        os.makedirs(directory, exist_ok=True)
        with self._lock, self._connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS demo_trades (
                    trade_id TEXT PRIMARY KEY,
                    asset TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    outcome TEXT NOT NULL CHECK(outcome IN ('WIN','LOSS','DRAW')),
                    profit REAL NOT NULL DEFAULT 0,
                    quality_score REAL,
                    payload TEXT NOT NULL,
                    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_demo_trades_market "
                "ON demo_trades(asset, timeframe)"
            )

    def record_trade(self, trade):
        trade_id = str(trade["trade_id"])
        asset = str(trade["asset"])
        timeframe = str(trade["timeframe"])
        outcome = str(trade["outcome"]).upper()
        if outcome not in ("WIN", "LOSS", "DRAW"):
            raise ValueError("Unknown trade outcome")
        profit = float(trade.get("profit") or 0)
        score = trade.get("quality_score")
        score = float(score) if score is not None else None
        payload = json.dumps(dict(trade), ensure_ascii=False, separators=(",", ":"), default=str)
        with self._lock, self._connect() as connection:
            cursor = connection.execute(
                """INSERT OR IGNORE INTO demo_trades
                   (trade_id, asset, timeframe, outcome, profit, quality_score, payload)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (trade_id, asset, timeframe, outcome, profit, score, payload),
            )
            return cursor.rowcount == 1

    def history(self, limit=500):
        limit = max(1, min(5000, int(limit)))
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM demo_trades ORDER BY recorded_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        result = []
        for row in rows:
            try:
                result.append(json.loads(row["payload"]))
            except (TypeError, ValueError):
                continue
        return result

    def summary(self, limit=30):
        limit = max(0, int(limit))
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                """
                SELECT asset, timeframe, COUNT(*) AS trades,
                       SUM(outcome='WIN') AS wins,
                       SUM(outcome='LOSS') AS losses,
                       SUM(outcome='DRAW') AS draws,
                       ROUND(SUM(profit), 4) AS net_profit,
                       AVG(quality_score) AS avg_quality
                FROM demo_trades
                GROUP BY asset, timeframe
                ORDER BY trades DESC, net_profit DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        result = []
        for item in rows:
            row = dict(item)
            row["wins"] = int(row["wins"] or 0)
            row["losses"] = int(row["losses"] or 0)
            row["draws"] = int(row["draws"] or 0)
            row["trades"] = int(row["trades"] or 0)
            row["resolved_trades"] = row["wins"] + row["losses"]
            row["win_rate"] = (
                round(row["wins"] * 100.0 / row["resolved_trades"], 2)
                if row["resolved_trades"] else 0.0
            )
            row["avg_quality"] = round(row["avg_quality"], 2) if row["avg_quality"] is not None else None
            row["net_profit"] = round(float(row["net_profit"] or 0), 4)
            result.append(row)
        return result
