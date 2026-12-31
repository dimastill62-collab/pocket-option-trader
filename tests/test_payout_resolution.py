import unittest
from unittest.mock import patch

from app import broker_payout_for_market


class PayoutResolutionTests(unittest.TestCase):
    def test_prefers_live_broker_payout(self):
        class Client:
            def payout(self, symbol):
                return 92

        with patch("app.get_client", return_value=Client()):
            self.assertEqual(
                broker_payout_for_market("EURUSD", {"payout": 85}), 92
            )

    def test_falls_back_to_pocket_option_catalogue_payout(self):
        class Client:
            def payout(self, symbol):
                return None

        with patch("app.get_client", return_value=Client()):
            self.assertEqual(
                broker_payout_for_market("EURUSD_otc", {"payout": 87}), 87
            )

    def test_falls_back_when_live_payout_lookup_raises(self):
        class Client:
            def payout(self, symbol):
                raise RuntimeError("temporarily unavailable")

        with patch("app.get_client", return_value=Client()):
            self.assertEqual(
                broker_payout_for_market("EURUSD", {"payout": 80}), 80
            )

    def test_live_stream_uses_cached_broker_payout_instead_of_blank_value(self):
        from pathlib import Path
        source = (Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8")
        stream = source[source.index('@app.get("/api/stream")'):source.index('@app.get("/api/analyze")')]
        self.assertIn("payout_checked_at = 0.0", stream)
        self.assertIn("now - payout_checked_at >= 60", stream)
        self.assertIn("broker_payout_for_market(symbol, market_info)", stream)
        self.assertIn('payload["payout"] = payout_value', stream)
        self.assertLess(stream.index('payload["payout"] = payout_value'), stream.index("if len(closed_rows) >= 50"))
        self.assertNotIn('payload["payout"] = None', stream)

    def test_live_stream_caches_broker_history_for_ten_seconds(self):
        from pathlib import Path
        source = (Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8")
        stream = source[source.index('@app.get("/api/stream")'):source.index('@app.get("/api/analyze")')]
        self.assertIn("cached_rows = []", stream)
        self.assertIn("last_history_refresh = 0.0", stream)
        self.assertIn("history_refresh_interval = 2 if seconds < 60 else 10", stream)
        self.assertIn("history_clock - last_history_refresh >= history_refresh_interval", stream)
        self.assertIn("rows = cached_rows", stream)
        self.assertIn("latest_quote = get_fresh_quote(symbol, max_age=30)", stream)

    def test_returns_unavailable_when_both_sources_are_missing(self):
        class Client:
            def payout(self, symbol):
                return None

        with patch("app.get_client", return_value=Client()):
            self.assertIsNone(broker_payout_for_market("EURUSD", {}))


if __name__ == "__main__":
    unittest.main()
