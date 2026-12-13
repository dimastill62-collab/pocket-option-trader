"""In-memory DEMO trade ledger and per-market performance aggregates.

No external database or paid storage is required. Statistics live for the lifetime
of this Render process and reset when the service restarts or redeploys.
"""
import threading


class TradeStatsStore:
    def __init__(self):
        self.status = "SESSION_MEMORY_ONLY"
        self._lock = threading.RLock()
        self._trades = {}
        self._markets = {}

    @classmethod
    def from_environment(cls):
        return cls()

    def record_trade(self, trade):
        trade_id = str(trade["trade_id"])
        asset = str(trade["asset"])
        timeframe = str(trade["timeframe"])
        outcome = str(trade["outcome"]).upper()
        if outcome not in ("WIN", "LOSS", "DRAW"):
            raise ValueError("Unknown trade outcome")
        key = (asset, timeframe)
        with self._lock:
            if trade_id in self._trades:
                return False
            self._trades[trade_id] = dict(trade)
            row = self._markets.setdefault(key, {
                "asset": asset, "timeframe": timeframe, "trades": 0,
                "wins": 0, "losses": 0, "draws": 0, "net_profit": 0.0,
                "quality_total": 0.0, "quality_count": 0
            })
            row["trades"] += 1
            row[{"WIN": "wins", "LOSS": "losses", "DRAW": "draws"}[outcome]] += 1
            row["net_profit"] += float(trade.get("profit") or 0)
            score = trade.get("quality_score")
            if score is not None:
                row["quality_total"] += float(score)
                row["quality_count"] += 1
            return True

    def summary(self, limit=30):
        with self._lock:
            rows = []
            for item in self._markets.values():
                row = dict(item)
                resolved = row["wins"] + row["losses"]
                row["resolved_trades"] = resolved
                row["win_rate"] = round(row["wins"] * 100.0 / resolved, 2) if resolved else 0.0
                row["avg_quality"] = (
                    round(row["quality_total"] / row["quality_count"], 2)
                    if row["quality_count"] else None
                )
                row["net_profit"] = round(row["net_profit"], 4)
                row.pop("quality_total", None)
                row.pop("quality_count", None)
                rows.append(row)
            rows.sort(key=lambda x: (x["trades"], x["net_profit"]), reverse=True)
            return rows[:max(0, int(limit))]
