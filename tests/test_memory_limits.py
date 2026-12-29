import threading
import unittest
from collections import OrderedDict, defaultdict, deque

import app as app_module
from pocket_option_ws import PocketOptionWebSocketClient, _trim_lru


class BoundedMemoryTests(unittest.TestCase):
    def setUp(self):
        app_module.CANDLE_CACHE.clear()
        app_module.SHORT_HISTORY_REQUESTS.clear()

    def test_candle_cache_is_lru_bounded(self):
        for index in range(app_module.CANDLE_CACHE_MAX_ITEMS + 20):
            app_module._store_cached_candles((str(index), "1m", 240, False), [{"close": index}], 9999)

        self.assertEqual(len(app_module.CANDLE_CACHE), app_module.CANDLE_CACHE_MAX_ITEMS)
        self.assertNotIn(("0", "1m", 240, False), app_module.CANDLE_CACHE)
        self.assertEqual(
            app_module._get_cached_candles(("83", "1m", 240, False), 1),
            [{"close": 83}],
        )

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
        buffers = OrderedDict((("ASSET" + str(i), deque(maxlen=5000))) for i in range(40))
        _trim_lru(buffers, 32)
        self.assertEqual(len(buffers), 32)
        self.assertNotIn("ASSET0", buffers)
        self.assertIn("ASSET39", buffers)

    def test_ticks_for_does_not_allocate_unknown_symbol_buffer(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client._ticks = defaultdict(lambda: deque(maxlen=5000))
        self.assertEqual(client.ticks_for("UNKNOWN", 10), [])
        self.assertEqual(len(client._ticks), 0)


if __name__ == "__main__":
    unittest.main()
