import time
import unittest
from unittest.mock import patch

import app as app_module


class BrokerCandleIntegrityTests(unittest.TestCase):
    def setUp(self):
        app_module.CANDLE_CACHE.clear()
        app_module.SHORT_HISTORY_REQUESTS.clear()

    def test_five_second_candles_are_aggregated_from_real_broker_ticks(self):
        current_bucket = int(time.time()) // 5 * 5
        ticks = [
            (current_bucket - 15, 1.1000),
            (current_bucket - 14, 1.1004),
            (current_bucket - 10, 1.1002),
            (current_bucket - 9, 1.1008),
            (current_bucket - 5, 1.1006),
            (current_bucket - 4, 1.1003),
        ]

        class FakeClient:
            def ticks(self, symbol, limit=1000):
                return list(reversed(ticks[-limit:]))

            def ticks_for(self, symbol, limit=1000):
                return ticks[-limit:]

            def candles_for(self, symbol, period=60, limit=1000):
                return []

        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]), \
             patch.object(app_module, "get_client", return_value=FakeClient()):
            rows = app_module.get_candles("EURUSD", "5s", 240)

        self.assertEqual(len(rows), 3)
        self.assertEqual([row["time"] for row in rows], [
            current_bucket - 15, current_bucket - 10, current_bucket - 5
        ])
        self.assertEqual(rows[0]["open"], 1.1000)
        self.assertEqual(rows[0]["high"], 1.1004)
        self.assertEqual(rows[0]["low"], 1.1000)
        self.assertEqual(rows[0]["close"], 1.1004)
        self.assertEqual(rows[0]["volume"], 0)  # Tick count is not broker traded volume.

    def test_higher_timeframe_aggregation_rejects_incomplete_buckets_and_deduplicates(self):
        rows = []
        for stamp, close in [
            (0, 1.01), (60, 1.02), (120, 1.03), (180, 1.04), (240, 1.05),
            (300, 1.06), (360, 1.07), (480, 1.09),
        ]:
            rows.append({
                "time": stamp, "open": close - 0.005, "high": close + 0.01,
                "low": close - 0.01, "close": close, "volume": 2,
            })
        # A duplicate timestamp must not double-count volume or replace chronology.
        duplicate = dict(rows[1])
        duplicate["close"] = 1.025
        duplicate["volume"] = 99
        rows.extend([duplicate, dict(rows[3])])

        result = app_module.aggregate(rows, 300, expected_base_period=60)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["time"], 0)
        self.assertEqual(result[0]["open"], rows[0]["open"])
        self.assertEqual(result[0]["close"], rows[4]["close"])
        self.assertEqual(result[0]["volume"], 107)

    def test_missing_tick_history_does_not_fabricate_five_second_candles(self):
        class FakeClient:
            def ticks(self, symbol, limit=1000):
                return []

            def ticks_for(self, symbol, limit=1000):
                return []

            def candles(self, symbol, period=60, count=240, timeout=25, deep=False):
                return []

            def candles_for(self, symbol, period=60, limit=1000):
                now = int(time.time())
                return [
                    {"time": now - 120, "open": 1.1, "high": 1.2,
                     "low": 1.0, "close": 1.1, "volume": 0},
                    {"time": now - 60, "open": 1.1, "high": 1.2,
                     "low": 1.0, "close": 1.1, "volume": 0},
                ]

        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]), \
             patch.object(app_module, "get_client", return_value=FakeClient()):
            with self.assertRaisesRegex(RuntimeError, "достаточно данных"):
                app_module.get_candles("EURUSD", "5s", 240)


if __name__ == "__main__":
    unittest.main()
