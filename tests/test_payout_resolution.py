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

    def test_returns_unavailable_when_both_sources_are_missing(self):
        class Client:
            def payout(self, symbol):
                return None

        with patch("app.get_client", return_value=Client()):
            self.assertIsNone(broker_payout_for_market("EURUSD", {}))


if __name__ == "__main__":
    unittest.main()
