import threading
import unittest
from collections import OrderedDict, deque

import app as app_module
from pocket_option_ws import PocketOptionWebSocketClient, _trim_lru


class BoundedMemoryTests(unittest.TestCase):
    def setUp(self):
        app_module.CANDLE_CACHE.clear()
        app_module.SHORT_HISTORY_REQUESTS.clear()
        app_module.SHORT_HISTORY_DEEP_REQUESTS.clear()

    def test_candle_cache_is_lru_bounded(self):
        for index in range(app_module.CANDLE_CACHE_MAX_ITEMS + 20):
            app_module._store_cached_candles((str(index), "1m", 240, False), [{"close": index}], 9999)

        self.assertEqual(len(app_module.CANDLE_CACHE), app_module.CANDLE_CACHE_MAX_ITEMS)
        self.assertNotIn(("0", "1m", 240, False), app_module.CANDLE_CACHE)
        newest_index = app_module.CANDLE_CACHE_MAX_ITEMS + 19
        self.assertEqual(
            app_module._get_cached_candles((str(newest_index), "1m", 240, False), 1),
            [{"close": newest_index}],
        )

    def test_runtime_endpoint_reports_memory_limits_without_credentials(self):
        previous_client = app_module.CLIENT
        app_module.CLIENT = None
        try:
            response = app_module.app.test_client().get("/api/runtime")
        finally:
            app_module.CLIENT = previous_client
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["limits"]["candleCacheItems"], 32)
        self.assertEqual(payload["limits"]["tickBufferSymbols"], 12)
        self.assertEqual(payload["limits"]["historyBufferKeys"], 8)
        self.assertEqual(payload["limits"]["tickPointsPerSymbol"], 12000)
        self.assertNotIn("POCKET_OPTION_SSID", str(payload))
        self.assertNotIn("POCKET_OPTION_UID", str(payload))

    def test_closed_candle_signature_changes_only_when_closed_data_changes(self):
        rows = [
            {"time": 100, "open": 1.0, "high": 1.1, "low": 0.9, "close": 1.0},
            {"time": 160, "open": 1.0, "high": 1.2, "low": 0.95, "close": 1.1},
        ]
        first = app_module.closed_candle_signature(rows)
        self.assertEqual(first, app_module.closed_candle_signature(list(rows)))
        changed = [dict(row) for row in rows]
        changed[-1]["close"] = 1.11
        self.assertNotEqual(first, app_module.closed_candle_signature(changed))
        changed.append({"time": 220, "open": 1.1, "high": 1.2, "low": 1.0, "close": 1.15})
        self.assertNotEqual(first, app_module.closed_candle_signature(changed))

    def test_five_hour_validation_requests_bounded_deep_broker_history(self):
        from unittest.mock import patch
        now = int(__import__("time").time())
        aligned_end = now // 300 * 300
        calls = []

        class FakeClient:
            def candles(self, symbol, period, count, deep=False):
                calls.append((symbol, period, count, deep))
                return [
                    {"time": aligned_end - (count - index) * period,
                     "open": 1.0, "high": 1.1, "low": 0.9,
                     "close": 1.0, "volume": 0}
                    for index in range(count)
                ]

        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]), \
             patch.object(app_module, "get_client", return_value=FakeClient()):
            rows = app_module.get_candles("EURUSD", "5h", 240, deep=True)

        self.assertEqual(calls, [("EURUSD", 300, 12000, True)])
        self.assertGreaterEqual(len(rows), 180)

    def test_five_hour_live_chart_keeps_history_request_smaller_than_validation(self):
        import time
        from unittest.mock import patch
        now = int(time.time())
        aligned_end = now // 300 * 300
        calls = []

        class FakeClient:
            def candles(self, symbol, period, count, deep=False):
                calls.append((symbol, period, count, deep))
                return [
                    {"time": aligned_end - (count - index) * period,
                     "open": 1.0, "high": 1.1, "low": 0.9,
                     "close": 1.0, "volume": 0}
                    for index in range(count)
                ]

        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]), \
             patch.object(app_module, "get_client", return_value=FakeClient()):
            rows = app_module.get_candles("EURUSD", "5h", 240)

        self.assertEqual(calls, [("EURUSD", 300, 3200, True)])
        self.assertGreaterEqual(len(rows), 50)
        self.assertLess(len(rows), 180)

    def test_expired_candle_entries_are_removed(self):
        key = ("EURUSD", "1m", 240, False)
        app_module._store_cached_candles(key, [{"close": 1.0}], 10)
        self.assertIsNone(app_module._get_cached_candles(key, 11))
        self.assertNotIn(key, app_module.CANDLE_CACHE)

    def test_short_history_retry_map_expires_old_symbols(self):
        app_module.SHORT_HISTORY_REQUESTS.update({"OLD": 1, "NEW": 3590})
        app_module._prune_short_history_requests(3601)
        self.assertNotIn("OLD", app_module.SHORT_HISTORY_REQUESTS)
        self.assertIn("NEW", app_module.SHORT_HISTORY_REQUESTS)

    def test_websocket_lru_trim_keeps_only_recent_buffers(self):
        buffers = OrderedDict((("ASSET" + str(i), deque(maxlen=PocketOptionWebSocketClient.TICK_BUFFER_MAX_PER_SYMBOL))) for i in range(40))
        _trim_lru(buffers, 32)
        self.assertEqual(len(buffers), 32)
        self.assertNotIn("ASSET0", buffers)
        self.assertIn("ASSET39", buffers)

    def test_latest_tick_requires_fresh_broker_timestamp(self):
        import time
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client._ticks = OrderedDict()
        client.last_quote_at = time.time()
        client.last_quote_by_symbol = OrderedDict()
        client._ticks["EURUSD"] = deque([(time.time(), 1.08)], maxlen=5000)
        self.assertAlmostEqual(client.latest_tick("EURUSD", max_age=30)["price"], 1.08)
        client._ticks["EURUSD"].clear()
        client._ticks["EURUSD"].append((time.time() - 60, 1.07))
        self.assertIsNone(client.latest_tick("EURUSD", max_age=30))

    def test_latest_tick_rejects_future_or_invalid_quote(self):
        import time
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client._ticks = OrderedDict()
        client._ticks["EURUSD"] = deque([(time.time() + 60, 1.08)], maxlen=5000)
        self.assertIsNone(client.latest_tick("EURUSD", max_age=30))
        client._ticks["EURUSD"].clear()
        client._ticks["EURUSD"].append((time.time(), float("inf")))
        self.assertIsNone(client.latest_tick("EURUSD", max_age=30))

    def test_quote_status_reports_only_fresh_symbol_quotes(self):
        import time
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client.last_quote_at = time.time()
        client.last_quote_by_symbol = OrderedDict([
            ("EURUSD", time.time()),
            ("GBPUSD", time.time() - 90),
        ])
        status = client.quote_status(max_age=30)
        self.assertTrue(status["ready"])
        self.assertEqual(status["freshSymbols"], 1)

    def test_ticks_for_does_not_allocate_unknown_symbol_buffer(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client._ticks = OrderedDict()
        self.assertEqual(client.ticks_for("UNKNOWN", 10), [])
        self.assertEqual(len(client._ticks), 0)

    def test_history_tick_parser_creates_bounded_ordered_tick_buffer(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client._ticks = OrderedDict()
        client.history = OrderedDict()
        client.history_waiters = {}
        now = int(__import__("time").time())
        ticks = [[now - 20 + index, 1.08 + index / 100000] for index in range(10)]

        client._store_history({"asset": "EURUSD", "period": 1, "history": ticks})

        self.assertIn("EURUSD", client._ticks)
        stored = list(client._ticks["EURUSD"])
        self.assertEqual(len(stored), 10)
        self.assertEqual([stamp for stamp, _ in stored], sorted(stamp for stamp, _ in stored))
        self.assertLessEqual(len(client._ticks), client.TICK_BUFFER_MAX_SYMBOLS)

    def test_history_dict_tick_parser_creates_ordered_real_tick_buffer(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client._ticks = OrderedDict()
        client.history = OrderedDict()
        client.history_waiters = {}
        now = int(__import__("time").time())
        points = [
            {"asset": "EURUSD", "time": now - 20 + index, "price": 1.08 + index / 100000}
            for index in range(10)
        ]

        client._store_history({"asset": "EURUSD", "period": 1, "data": points})

        self.assertIn("EURUSD", client._ticks)
        stored = list(client._ticks["EURUSD"])
        self.assertEqual(len(stored), 10)
        self.assertEqual([stamp for stamp, _ in stored], sorted(stamp for stamp, _ in stored))
        self.assertAlmostEqual(stored[-1][1], points[-1]["price"])

    def test_history_tick_timezone_offset_persists_across_indexed_pages(self):
        from concurrent.futures import Future

        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client._ticks = OrderedDict()
        client._history_time_offsets = OrderedDict()
        client.history = OrderedDict()
        client.history_waiters = {}
        expected_end = int(__import__("time").time())

        # Indexed history pages are anchored to their requested UTC end time.
        # The broker encodes this account's historical ticks two hours behind.
        first_page = [
            [expected_end - 7200 + index, 1.10 + index / 100000]
            for index in range(5)
        ]
        client.history_waiters[1] = (
            ("EURUSD", 1), Future(), expected_end
        )
        client._store_history({
            "asset": "EURUSD", "index": 1, "period": 1, "history": first_page
        })
        self.assertEqual(client._history_time_offsets["EURUSD"], 7200.0)

        second_end = expected_end - 300
        second_page = [
            {"asset": "EURUSD", "time": second_end - 7200 + index,
             "price": 1.09 + index / 100000}
            for index in range(5)
        ]
        client.history_waiters[2] = (
            ("EURUSD", 1), Future(), second_end
        )
        client._store_history({
            "asset": "EURUSD", "index": 2, "period": 1, "data": second_page
        })

        stored = sorted(stamp for stamp, _ in client._ticks["EURUSD"])
        expected = sorted(
            [expected_end + index for index in range(5)]
            + [second_end + index for index in range(5)]
        )
        self.assertEqual(stored, expected)
        self.assertEqual(client._history_time_offsets["EURUSD"], 7200.0)

    def test_history_cache_respects_key_and_candle_caps(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client._ticks = OrderedDict()
        client.history = OrderedDict()
        client.history_waiters = {}
        now = int(__import__("time").time())

        for symbol_index in range(client.HISTORY_MAX_KEYS + 3):
            candles = [
                {"time": now - index * 60, "open": 1.0, "high": 1.1,
                 "low": 0.9, "close": 1.0, "volume": 0}
                for index in range(client.HISTORY_MAX_CANDLES_PER_KEY + 10)
            ]
            client._store_history({"asset": "PAIR" + str(symbol_index), "period": 60, "candles": candles})

        self.assertEqual(len(client.history), client.HISTORY_MAX_KEYS)
        self.assertNotIn(("PAIR0", 60), client.history)
        self.assertTrue(all(len(rows) <= client.HISTORY_MAX_CANDLES_PER_KEY for rows in client.history.values()))


if __name__ == "__main__":
    unittest.main()
