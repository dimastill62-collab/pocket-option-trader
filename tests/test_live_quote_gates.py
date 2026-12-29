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
    def test_fresh_quote_gate_refreshes_selected_symbol_subscription(self):
        client = _FakeQuoteClient({
            "time": 1_800_000_000.0, "price": 1.08, "ageSeconds": 0.2
        })
        with patch.object(app_module, "get_client", return_value=client):
            result = app_module.get_fresh_quote("EURUSD", max_age=30)
        self.assertEqual(result["price"], 1.08)
        self.assertEqual(client.subscriptions, [("EURUSD", 1)])

    def test_missing_or_stale_quote_blocks_signal_data(self):
        client = _FakeQuoteClient(None)
        with patch.object(app_module, "get_client", return_value=client):
            self.assertIsNone(app_module.get_fresh_quote("EURUSD", max_age=30))

    def test_client_without_fresh_tick_api_is_not_treated_as_live(self):
        class LegacyClient:
            def ticks(self, symbol, limit=1):
                return [(1, 1.08)]

        with patch.object(app_module, "get_client", return_value=LegacyClient()):
            self.assertIsNone(app_module.get_fresh_quote("EURUSD", max_age=30))


if __name__ == "__main__":
    unittest.main()
