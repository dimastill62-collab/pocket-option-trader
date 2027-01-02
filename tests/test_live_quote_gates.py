import time
import unittest
from unittest.mock import patch

import app as app_module


class _FakeQuoteClient:
    def __init__(self, quote):
        self.quote = quote
        self.subscriptions = []

    def ticks(self, symbol, limit=1):
        self.subscriptions.append((symbol, limit))
        return []

    def latest_tick(self, symbol, max_age=30):
        return self.quote


class FreshQuoteGateTests(unittest.TestCase):
    def test_fresh_shared_quote_avoids_unnecessary_chart_switch(self):
        client = _FakeQuoteClient({
            "time": time.time() - 0.2, "price": 1.08, "ageSeconds": 0.2
        })
        with patch.object(app_module, "get_client", return_value=client):
            result = app_module.get_fresh_quote("EURUSD", max_age=30)
        self.assertEqual(result["price"], 1.08)
        self.assertEqual(client.subscriptions, [])

    def test_missing_or_stale_quote_blocks_signal_data(self):
        client = _FakeQuoteClient(None)
        with patch.object(app_module, "get_client", return_value=client):
            self.assertIsNone(app_module.get_fresh_quote("EURUSD", max_age=30))

    def test_analyze_endpoint_returns_wait_when_quote_is_stale(self):
        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]), patch.object(app_module, "get_fresh_quote", return_value=None):
            response = app_module.app.test_client().get(
                "/api/analyze?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["signal"], "WAIT")
        self.assertFalse(response.get_json()["quoteReady"])

    def test_mtf_endpoint_returns_wait_when_quote_is_stale(self):
        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]), patch.object(app_module, "get_fresh_quote", return_value=None):
            response = app_module.app.test_client().get(
                "/api/mtf?symbol=EURUSD&timeframes=1m,5m"
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["signal"], "WAIT")
        self.assertFalse(response.get_json()["quoteReady"])

    def test_subminute_stream_sends_real_history_before_fresh_quote(self):
        class Client:
            def ticks(self, symbol, limit=1):
                return []

        now = time.time()
        rows = [{
            "time": now - 12, "open": 1.08, "high": 1.081,
            "low": 1.079, "close": 1.0805, "volume": 4
        }]
        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD", "assetType": "FOREX"}]), \
             patch.object(app_module, "get_client", return_value=Client()), \
             patch.object(app_module, "get_fresh_quote", return_value=None), \
             patch.object(app_module, "get_candles", return_value=rows), \
             patch.object(app_module.time, "sleep"):
            response = app_module.app.test_client().get(
                "/api/stream?symbol=EURUSD&interval=3s", buffered=False
            )
            try:
                first_event = next(response.response).decode("utf-8")
            finally:
                response.close()
        self.assertIn("event: chart_data", first_event)
        self.assertIn('"liveQuoteReady": false', first_event)
        self.assertIn('"close": 1.0805', first_event)

    def test_client_without_fresh_tick_api_is_not_treated_as_live(self):
        class LegacyClient:
            def ticks(self, symbol, limit=1):
                return [(1, 1.08)]

        with patch.object(app_module, "get_client", return_value=LegacyClient()):
            self.assertIsNone(app_module.get_fresh_quote("EURUSD", max_age=30))


if __name__ == "__main__":
    unittest.main()
