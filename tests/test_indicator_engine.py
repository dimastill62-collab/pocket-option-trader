import math
import unittest

from nova_auto_agent import DemoAutoAgent


class IndicatorEngineTests(unittest.TestCase):
    def make_rows(self, count=180, volume=False):
        rows = []
        previous = 1.0
        for i in range(count):
            close = 1.0 + i * 0.0002 + math.sin(i / 5.0) * 0.001
            open_price = previous
            high = max(open_price, close) + 0.0004
            low = min(open_price, close) - 0.0004
            row = {
                "time": 1_700_000_000 + i * 60,
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
            }
            if volume:
                row["volume"] = 1000 + (i % 17) * 10
            rows.append(row)
            previous = close
        return rows

    def test_engine_reports_exactly_50_factors_and_consistent_accounting(self):
        result = DemoAutoAgent._quality_signal(self.make_rows())
        self.assertEqual(result["indicator_count"], 50)
        self.assertEqual(
            result["buy_votes"] + result["sell_votes"] +
            result["neutral_votes"] + result["unavailable_factors"],
            50,
        )
        self.assertEqual(
            result["available_factors"],
            50 - result["unavailable_factors"],
        )
        self.assertIn(result["signal"], ("BUY", "SELL", "WAIT"))

    def test_volume_factors_become_available_only_with_real_volume(self):
        without_volume = DemoAutoAgent._quality_signal(self.make_rows(volume=False))
        with_volume = DemoAutoAgent._quality_signal(self.make_rows(volume=True))
        self.assertEqual(without_volume["unavailable_factors"], 10)
        self.assertEqual(with_volume["unavailable_factors"], 0)
        self.assertEqual(with_volume["available_factors"], 50)

    def test_insufficient_closed_candles_never_produce_entry(self):
        result = DemoAutoAgent._quality_signal(self.make_rows(count=119))
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["available_factors"], 0)


if __name__ == "__main__":
    unittest.main()
