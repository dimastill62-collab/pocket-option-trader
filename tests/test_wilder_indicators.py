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

    def test_hull_moving_average_vote_tracks_up_and_down_trends(self):
        up = DemoAutoAgent._quality_signal(candles(direction=1))
        down = DemoAutoAgent._quality_signal(candles(direction=-1))
        self.assertEqual(up["factors"][3]["vote"], "BUY")
        self.assertEqual(down["factors"][3]["vote"], "SELL")
        self.assertEqual(up["factors"][3]["name"], "Hull Moving Average")

    def test_volume_factors_are_unavailable_without_broker_volume(self):
        result = DemoAutoAgent._quality_signal(candles(direction=1))
        self.assertEqual(result["factors"][19]["vote"], "UNAVAILABLE")
        self.assertTrue(all(
            result["factors"][index]["vote"] == "UNAVAILABLE"
            for index in range(32, 40)
        ))

    def test_atr_uses_wilder_smoothing_with_fourteen_period_seed(self):
        result = DemoAutoAgent._quality_signal(candles(direction=1))
        self.assertAlmostEqual(result["atr"], 0.002, places=10)

    def test_unavailable_volume_factors_leave_forty_one_real_factors(self):
        result = DemoAutoAgent._quality_signal(candles(direction=1))
        self.assertEqual(result["indicator_count"], 50)
        self.assertEqual(result["available_factors"], 41)
        self.assertEqual(result["unavailable_factors"], 9)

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
