"""Bounded, in-memory evaluation of read-only broker-candle signals.

A signal is evaluated only against the next fully closed broker candle:
entry = that candle's real open, exit = its real close. No synthetic prices,
payout assumptions, or order execution are involved.
"""
import math
import threading
import time
from collections import OrderedDict, deque


class SignalOutcomeTracker:
    MAX_COMPLETED = 2000
    MAX_PENDING = 500
    MAX_SEEN = 4000
    # Match the independent walk-forward validator: never publish a win rate
    # before at least 30 resolved directional outcomes.
    MIN_DIRECTIONAL_SAMPLE = 30

    def __init__(self):
        self._lock = threading.RLock()
        self._pending = OrderedDict()
        self._completed = deque(maxlen=self.MAX_COMPLETED)
        self._seen = OrderedDict()

    @staticmethod
    def _valid_candle(row):
        try:
            stamp = int(float(row["time"]))
            open_price = float(row["open"])
            high = float(row["high"])
            low = float(row["low"])
            close = float(row["close"])
            values = (open_price, high, low, close)
            if stamp <= 0 or not all(math.isfinite(value) and value > 0 for value in values):
                return None
            if high < max(open_price, close) or low > min(open_price, close) or high < low:
                return None
            return {
                "time": stamp, "open": open_price, "high": high,
                "low": low, "close": close,
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            return None

    def observe(self, symbol, timeframe, timeframe_seconds, signal, candles, now=None):
        """Resolve older signals, then register the latest closed-candle signal."""
        symbol = str(symbol or "").strip().upper()
        timeframe = str(timeframe or "").strip()
        seconds = int(timeframe_seconds)
        now = float(time.time() if now is None else now)
        if not symbol or not timeframe or seconds <= 0:
            raise ValueError("symbol, timeframe and positive timeframe_seconds are required")

        valid = []
        for raw in candles or []:
            candle = self._valid_candle(raw)
            if candle and candle["time"] + seconds <= now:
                valid.append(candle)
        valid.sort(key=lambda item: item["time"])
        # Duplicate broker rows can occur around reconnects; keep the latest
        # occurrence for each candle timestamp, then restore chronological order.
        by_time = {row["time"]: row for row in valid}
        valid = [by_time[key] for key in sorted(by_time)]

        with self._lock:
            for key, pending in list(self._pending.items()):
                if pending["symbol"] != symbol or pending["timeframe"] != timeframe:
                    continue
                next_candle = next(
                    (row for row in valid if row["time"] > pending["signalCandleTime"]),
                    None,
                )
                if next_candle is None:
                    continue
                if next_candle["time"] - pending["signalCandleTime"] != pending["timeframeSeconds"]:
                    self._completed.append({
                        **pending, "status": "GAP", "resolvedAt": now,
                        "reason": "Missing contiguous broker candle; outcome excluded.",
                    })
                    self._pending.pop(key, None)
                    continue
                entry = next_candle["open"]
                exit_price = next_candle["close"]
                direction = pending["direction"]
                if math.isclose(entry, exit_price, rel_tol=1e-12, abs_tol=1e-12):
                    outcome = "FLAT"
                elif (direction == "BUY" and exit_price > entry) or (
                    direction == "SELL" and exit_price < entry
                ):
                    outcome = "WIN"
                else:
                    outcome = "LOSS"
                change = ((exit_price - entry) / entry) * 100.0
                self._completed.append({
                    **pending,
                    "status": outcome,
                    "entryTime": next_candle["time"],
                    "entryPrice": entry,
                    "exitTime": next_candle["time"] + seconds,
                    "exitPrice": exit_price,
                    "changePercent": change,
                    "resolvedAt": now,
                })
                self._pending.pop(key, None)

            latest = valid[-1] if valid else None
            if latest and signal in ("BUY", "SELL"):
                key = (symbol, timeframe, latest["time"])
                if key not in self._seen:
                    self._seen[key] = now
                    self._pending[key] = {
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "timeframeSeconds": seconds,
                        "direction": signal,
                        "signalCandleTime": latest["time"],
                        "signalPrice": latest["close"],
                        "createdAt": now,
                        "status": "PENDING",
                    }
                    while len(self._pending) > self.MAX_PENDING:
                        self._pending.popitem(last=False)
                    while len(self._seen) > self.MAX_SEEN:
                        self._seen.popitem(last=False)
            return self._summary_locked(symbol, timeframe)

    def summary(self, symbol=None, timeframe=None, limit=20):
        with self._lock:
            return self._summary_locked(
                str(symbol).upper() if symbol else None,
                str(timeframe) if timeframe else None,
                limit=limit,
            )

    def _summary_locked(self, symbol=None, timeframe=None, limit=20):
        completed = [
            item for item in self._completed
            if (symbol is None or item["symbol"] == symbol)
            and (timeframe is None or item["timeframe"] == timeframe)
        ]
        pending = [
            item for item in self._pending.values()
            if (symbol is None or item["symbol"] == symbol)
            and (timeframe is None or item["timeframe"] == timeframe)
        ]
        wins = sum(item["status"] == "WIN" for item in completed)
        losses = sum(item["status"] == "LOSS" for item in completed)
        flats = sum(item["status"] == "FLAT" for item in completed)
        gaps = sum(item["status"] == "GAP" for item in completed)
        directional = wins + losses
        enough = directional >= self.MIN_DIRECTIONAL_SAMPLE
        recent = sorted(completed, key=lambda item: item["resolvedAt"], reverse=True)
        return {
            "basis": "next_closed_broker_candle_open_to_close",
            "wins": wins,
            "losses": losses,
            "flats": flats,
            "gaps": gaps,
            "pending": len(pending),
            "resolved": len(completed),
            "directionalSample": directional,
            "winRate": round(wins / directional * 100.0, 2) if enough else None,
            "sampleSufficient": enough,
            "minimumSample": self.MIN_DIRECTIONAL_SAMPLE,
            "recent": recent[:max(0, min(int(limit), 100))],
            "sampleWindow": "last_up_to_2000_resolved_outcomes",
            "storage": "process_memory_only",
        }
