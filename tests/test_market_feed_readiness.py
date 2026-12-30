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
        client.catalog_ready = False
        client._logged_tick_symbols = set()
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

    def test_browser_session_token_auth_payload_matches_observed_frame(self):
        from unittest.mock import patch
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.token = "REDACTED"
        client.uid = "12345"
        client.lang = "ru"
        client.current_url = "cabinet/demo-quick-high-low"
        client.auth_format = "sessiontoken"
        client.is_chart_auth = "1"
        with patch.dict("os.environ", {"POCKET_OPTION_AUTH_FORMAT": "sessionToken"}):
            payload = client._build_auth_payload()
        self.assertEqual(payload, {
            "sessionToken": "REDACTED",
            "uid": 12345,
            "lang": "ru",
            "currentUrl": "cabinet/demo-quick-high-low",
            "isChart": 1,
        })
        self.assertNotIn("session", payload)
        self.assertNotIn("isDemo", payload)

    def test_current_session_auth_payload_remains_supported(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        client.token = "REDACTED"
        client.uid = "12345"
        client.auth_format = "session"
        client.is_demo_auth = True
        client.platform = 2
        payload = client._build_auth_payload()
        self.assertEqual(payload, {
            "session": "REDACTED",
            "isDemo": 1,
            "uid": 12345,
            "platform": 2,
            "isFastHistory": True,
            "isOptimized": True,
        })

    def test_asset_catalog_does_not_mistake_metadata_for_live_feed(self):
        client = self.make_client()
        asyncio.run(client._event("updateAssets", [{"symbol": "EURUSD"}]))
        self.assertTrue(client.catalog_ready)
        self.assertFalse(client.feed_ready)
        self.assertFalse(client.is_connected())
        self.assertFalse(client.authenticated)
        self.assertEqual(len(client.active_assets()), 1)
        self.assertFalse(client.quote_status()["ready"])

    def test_stream_packet_marks_feed_ready(self):
        client = self.make_client()
        asyncio.run(client._event("updateStream", [["EURUSD", 1.08, time.time()]]))
        self.assertTrue(client.feed_ready)
        self.assertFalse(client.is_connected())
        self.assertTrue(client.quote_status()["ready"])
        self.assertEqual(client.quote_status()["freshSymbols"], 1)
        self.assertIsNotNone(client.latest_tick("EURUSD", max_age=30))

    def test_out_of_order_packets_do_not_regress_latest_quote(self):
        client = self.make_client()
        now = time.time()
        asyncio.run(client._event("updateStream", [
            ["EURUSD", 1.0800, now - 20],
            ["EURUSD", 1.0810, now - 1],
            ["EURUSD", 1.0790, now - 10],
        ]))
        quote = client.latest_tick("EURUSD", max_age=30)
        self.assertAlmostEqual(quote["price"], 1.0810)
        self.assertAlmostEqual(quote["time"], now - 1, delta=0.1)
        self.assertAlmostEqual(client.last_quote_by_symbol["EURUSD"], now - 1, delta=0.1)
        self.assertAlmostEqual(client.last_quote_at, now - 1, delta=0.1)

    def test_stream_rejects_nonfinite_and_future_ticks_at_ingestion(self):
        client = self.make_client()
        now = time.time()
        asyncio.run(client._event("updateStream", [
            ["FUTURE", 1.25, now + 3600],
            ["INFINITY", float("inf"), now],
            ["NAN", 1.25, float("nan")],
        ]))
        self.assertEqual(client.ticks_for("FUTURE", limit=10), [])
        self.assertEqual(client.ticks_for("INFINITY", limit=10), [])
        self.assertEqual(client.ticks_for("NAN", limit=10), [])
        self.assertEqual(client.quote_status()["freshSymbols"], 0)

    def test_auth_rejection_after_catalog_clears_previous_feed_readiness(self):
        client = self.make_client()
        asyncio.run(client._event("updateAssets", [{"symbol": "EURUSD"}]))
        self.assertTrue(client.catalog_ready)
        self.assertFalse(client.feed_ready)
        asyncio.run(client._event("auth/fail", {"reason": "rejected"}))
        self.assertFalse(client.feed_ready)
        self.assertFalse(client.is_connected())
        self.assertFalse(client.authenticated)

    def test_explicit_auth_error_does_not_mark_feed_ready(self):
        client = self.make_client()
        asyncio.run(client._event("auth/fail", {"reason": "rejected"}))
        asyncio.run(client._event("updateAssets", [{"symbol": "EURUSD"}]))
        self.assertFalse(client.feed_ready)
        self.assertFalse(client.is_connected())


if __name__ == "__main__":
    unittest.main()
