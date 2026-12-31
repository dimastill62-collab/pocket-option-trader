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

    def test_invalid_scan_filters_are_rejected_before_broker_access(self):
        client = app_module.app.test_client()
        with patch.object(app_module, "markets", side_effect=AssertionError("broker must not be called")):
            category = client.get("/api/scan?category=UNKNOWN")
            offset = client.get("/api/scan?offset=not-a-number")
        self.assertEqual(category.status_code, 400)
        self.assertEqual(offset.status_code, 400)

    def test_duplicate_multi_analysis_timeframes_are_rejected(self):
        client = app_module.app.test_client()
        with patch.object(app_module, "markets", side_effect=AssertionError("broker must not be called")):
            response = client.get("/api/mtf?symbol=EURUSD&timeframes=5s,5s")
        self.assertEqual(response.status_code, 400)
        self.assertIn("не должны повторяться", response.get_json()["error"])


    def test_validation_rejects_bad_timeframe_before_broker_access(self):
        client = app_module.app.test_client()
        with patch.object(app_module, "markets", side_effect=AssertionError("broker must not be called")):
            response = client.get("/api/validate?symbol=EURUSD&interval=2s")
        self.assertEqual(response.status_code, 400)
        self.assertIn("таймфрейм", response.get_json()["error"].lower())

    def test_validation_without_fresh_quote_never_runs_history_analysis(self):
        client = app_module.app.test_client()
        market = {"symbol": "EURUSD", "assetType": "forex"}
        with patch.object(app_module, "markets", return_value=[market]), \
             patch.object(app_module, "get_fresh_quote", return_value=None), \
             patch.object(app_module, "get_candles", side_effect=AssertionError("history must not be loaded")), \
             patch.object(app_module, "analyze_rows", side_effect=AssertionError("analysis must not run")):
            response = client.get("/api/validate?symbol=EURUSD&interval=1m")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["status"], "NO_FRESH_QUOTE")
        self.assertEqual(response.get_json()["signal"], "WAIT")

    def test_outcomes_rejects_invalid_timeframe_and_limit(self):
        client = app_module.app.test_client()
        timeframe = client.get("/api/outcomes?interval=2s")
        limit = client.get("/api/outcomes?limit=not-a-number")
        self.assertEqual(timeframe.status_code, 400)
        self.assertEqual(limit.status_code, 400)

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
        self.assertEqual(age, 24)


    def test_stream_rejects_stale_quote_through_shared_freshness_gate(self):
        now = 2_000_000_000

        class StaleQuoteClient:
            def ticks(self, symbol, limit=1):
                return []

            def latest_tick(self, symbol, max_age=30):
                return {"time": now - 31, "price": 1.1}

        client = app_module.app.test_client()
        market = {"symbol": "EURUSD", "assetType": "FOREX"}
        with (
            patch.object(app_module, "_LAST_DISK_GUARD_RUN", now),
            patch.object(app_module.time, "time", return_value=now),
            patch.object(app_module, "markets", return_value=[market]),
            patch.object(app_module, "get_client", return_value=StaleQuoteClient()),
            patch.object(app_module, "get_candles", return_value=[]),
        ):
            response = client.get("/api/stream?symbol=EURUSD&interval=3s", buffered=False)
            iterator = iter(response.response)
            first_event = next(iterator)
            response.close()

        self.assertIn(b"event: feed_wait", first_event)
        self.assertNotIn(b'"signal": "BUY"', first_event)
        self.assertNotIn(b'"signal": "SELL"', first_event)


if __name__ == "__main__":
    unittest.main()
