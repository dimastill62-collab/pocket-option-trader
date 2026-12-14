import unittest

from nova_auto_agent import DemoAutoAgent


def candles(count=180, direction=1):
    rows = []
    start = 1_700_000_000
    for i in range(count):
        close = 1.0 + direction * i * 0.001
        previous = 1.0 + direction * max(0, i - 1) * 0.001
        rows.append({
            "time": start + i * 60,
            "open": previous,
            "high": max(previous, close) + 0.0005,
            "low": min(previous, close) - 0.0005,
            "close": close,
        })
    return rows


class WilderIndicatorTests(unittest.TestCase):
    def test_rsi_is_100_in_pure_uptrend_and_adx_confirms_trend(self):
        result = DemoAutoAgent._quality_signal(candles(direction=1))
        self.assertEqual(result["rsi"], 100.0)
        self.assertGreaterEqual(result["adx"], 99.0)

    def test_rsi_is_zero_in_pure_downtrend_and_adx_confirms_trend(self):
        result = DemoAutoAgent._quality_signal(candles(direction=-1))
        self.assertEqual(result["rsi"], 0.0)
        self.assertGreaterEqual(result["adx"], 99.0)

    def test_flat_series_has_neutral_rsi_and_zero_adx(self):
        rows = [{
            "time": 1_700_000_000 + i * 60,
            "open": 1.0, "high": 1.001, "low": 0.999, "close": 1.0,
        } for i in range(180)]
        result = DemoAutoAgent._quality_signal(rows)
        self.assertEqual(result["rsi"], 50.0)
        self.assertEqual(result["adx"], 0.0)


if __name__ == "__main__":
    unittest.main()
