import math
import unittest

from nova_auto_agent import DemoAutoAgent


class FiftyFactorEngineTests(unittest.TestCase):
    def make_rows(self, count=180, with_volume=True, flat=False):
        rows = []
        for index in range(count):
            base = 1.1 if flat else 1.1 + index * 0.00008 + math.sin(index / 5.0) * 0.0007
            open_price = base - math.cos(index / 3.0) * 0.00015
            close = base + math.sin(index / 2.7) * 0.0002
            high = max(open_price, close) + 0.00025
            low = min(open_price, close) - 0.00025
            rows.append({
                "time": 1_800_000_000 + index * 60,
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": 1000 + (index % 17) * 13 if with_volume else 0,
            })
        return rows

    def assert_vote_accounting(self, result):
        self.assertEqual(result["indicator_count"], 50)
        self.assertEqual(len(result["factors"]), 50)
        self.assertEqual([item["id"] for item in result["factors"]], list(range(1, 51)))
        self.assertEqual(
            result["buy_votes"] + result["sell_votes"] +
            result["neutral_votes"] + result["unavailable_factors"],
            50
        )
        self.assertEqual(
            result["available_factors"] + result["unavailable_factors"], 50
        )

    def test_all_50_factors_are_available_when_real_volume_is_present(self):
        result = DemoAutoAgent._quality_signal(self.make_rows(with_volume=True))
        self.assert_vote_accounting(result)
        self.assertEqual(result["available_factors"], 50)
        self.assertEqual(result["unavailable_factors"], 0)

    def test_volume_factors_are_unavailable_not_fabricated_when_volume_is_zero(self):
        result = DemoAutoAgent._quality_signal(self.make_rows(with_volume=False))
        self.assert_vote_accounting(result)
        self.assertEqual(result["available_factors"], 40)
        self.assertEqual(result["unavailable_factors"], 10)
        unavailable_ids = [
            item["id"] for item in result["factors"]
            if item["vote"] == "UNAVAILABLE"
        ]
        self.assertEqual(unavailable_ids, [5, 20, 33, 34, 35, 36, 37, 38, 39, 40])

    def test_insufficient_candles_never_generate_entry(self):
        result = DemoAutoAgent._quality_signal(self.make_rows(count=49))
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["available_factors"], 0)
        self.assertEqual(result["unavailable_factors"], 50)

    def test_flat_market_does_not_crash_on_zero_ranges_or_volatility(self):
        result = DemoAutoAgent._quality_signal(self.make_rows(flat=True))
        self.assert_vote_accounting(result)
        self.assertEqual(result["signal"], "WAIT")

    def test_ichimoku_cloud_uses_displaced_history_and_waits_for_full_span(self):
        short_rows = self.make_rows(count=50, with_volume=True)
        short_result = DemoAutoAgent._quality_signal(short_rows)
        self.assertEqual(short_result["factors"][10]["vote"], "NEUTRAL")

        rising = []
        for index in range(120):
            price = 1.0 + index * 0.001
            rising.append({
                "time": 1_800_000_000 + index * 60,
                "open": price, "high": price + 0.0004,
                "low": price - 0.0002, "close": price + 0.0002,
                "volume": 1000 + index,
            })
        result = DemoAutoAgent._quality_signal(rising)
        self.assertEqual(result["factors"][10]["vote"], "BUY")
        self.assertEqual(result["factors"][10]["name"], "Ichimoku Cloud (displaced)")

    def test_factor_names_disclose_proxy_based_methods(self):
        result = DemoAutoAgent._quality_signal(self.make_rows())
        self.assertEqual(result["factors"][44]["name"], "ZigZag swing proxy")


if __name__ == "__main__":
    unittest.main()
