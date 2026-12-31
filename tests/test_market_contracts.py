import unittest
from unittest.mock import patch

import app as app_module
from signal_accuracy import TIMEFRAME_SECONDS


class MarketContractTests(unittest.TestCase):
    def test_terminal_and_validator_share_all_18_timeframes(self):
        self.assertEqual(app_module.TIMEFRAMES, TIMEFRAME_SECONDS)
        self.assertEqual(len(app_module.TIMEFRAMES), 18)
        self.assertEqual(app_module.TIMEFRAMES["3s"], 3)
        self.assertEqual(app_module.TIMEFRAMES["5h"], 18000)

    def test_invalid_timeframe_is_rejected_before_broker_access(self):
        client = app_module.app.test_client()
        with patch.object(app_module, "markets", side_effect=AssertionError("broker must not be called")):
            stream = client.get("/api/stream?symbol=EURUSD&interval=2s")
            scan = client.get("/api/scan?interval=6h")
            candles = client.get("/api/candles?symbol=EURUSD&interval=1d")
        self.assertEqual(stream.status_code, 400)
        self.assertEqual(scan.status_code, 400)
        self.assertEqual(candles.status_code, 400)

    def test_closed_candles_exclude_current_open_bucket(self):
        rows = [
            {"time": 100, "open": 1, "high": 2, "low": 1, "close": 2},
            {"time": 103, "open": 2, "high": 3, "low": 2, "close": 3},
            {"time": 106, "open": 3, "high": 4, "low": 3, "close": 4},
            {"time": 109, "open": 4, "high": 5, "low": 4, "close": 5},
        ]
        result = app_module.closed_candle_suffix(rows, 3, now=111)
        self.assertEqual([row["time"] for row in result], [100, 103, 106])

    def test_gap_discards_older_disconnected_history(self):
        rows = [
            {"time": 100, "open": 1, "high": 2, "low": 1, "close": 2},
            {"time": 103, "open": 2, "high": 3, "low": 2, "close": 3},
            {"time": 109, "open": 3, "high": 4, "low": 3, "close": 4},
            {"time": 112, "open": 4, "high": 5, "low": 4, "close": 5},
        ]
        result = app_module.contiguous_candle_suffix(rows, 3)
        self.assertEqual([row["time"] for row in result], [109, 112])

    def test_stale_closed_history_fails_freshness_gate(self):
        rows = [
            {"time": 100, "open": 1, "high": 2, "low": 1, "close": 2},
            {"time": 103, "open": 2, "high": 3, "low": 2, "close": 3},
        ]
        fresh, age = app_module.closed_candle_history_is_fresh(rows, 3, now=130)
        self.assertFalse(fresh)
        self.assertEqual(age, 21)


if __name__ == "__main__":
    unittest.main()
