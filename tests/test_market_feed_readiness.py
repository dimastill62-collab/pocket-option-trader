import asyncio
import threading
import time
import unittest
from collections import defaultdict, deque

from pocket_option_ws import PocketOptionWebSocketClient


class _Loop:
    def is_running(self):
        return True


class _Socket:
    closed = False


class MarketFeedReadinessTests(unittest.TestCase):
    def make_client(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.lock = threading.RLock()
        client.assets = []
        client._ticks = defaultdict(lambda: deque(maxlen=5000))
        client.connected = False
        client.authenticated = False
        client.feed_ready = False
        client.last_error = None
        client.last_quote_at = 0.0
        client.last_quote_by_symbol = {}
        client.loop = _Loop()
        client.ws = _Socket()
        return client

    def test_asset_catalog_marks_read_only_feed_ready_without_account_auth(self):
        client = self.make_client()
        asyncio.run(client._event("updateAssets", [{"symbol": "EURUSD"}]))
        self.assertTrue(client.feed_ready)
        self.assertTrue(client.is_connected())
        self.assertFalse(client.authenticated)
        self.assertEqual(len(client.active_assets()), 1)
        self.assertFalse(client.quote_status()["ready"])

    def test_stream_packet_marks_feed_ready(self):
        client = self.make_client()
        asyncio.run(client._event("updateStream", [["EURUSD", 1.08, time.time()]]))
        self.assertTrue(client.feed_ready)
        self.assertTrue(client.is_connected())
        self.assertTrue(client.quote_status()["ready"])
        self.assertEqual(client.quote_status()["freshSymbols"], 1)
        self.assertIsNotNone(client.latest_tick("EURUSD", max_age=30))

    def test_explicit_auth_error_does_not_mark_feed_ready(self):
        client = self.make_client()
        asyncio.run(client._event("auth/fail", {"reason": "rejected"}))
        asyncio.run(client._event("updateAssets", [{"symbol": "EURUSD"}]))
        self.assertFalse(client.feed_ready)
        self.assertFalse(client.is_connected())


if __name__ == "__main__":
    unittest.main()
