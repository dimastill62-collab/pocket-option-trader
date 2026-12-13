import time
import unittest

from nova_auto_agent import DemoAutoAgent


class SignalQualityTests(unittest.TestCase):
    def test_requires_at_least_120_closed_candles(self):
        result = DemoAutoAgent._quality_signal([{"open": 1, "high": 1, "low": 1, "close": 1}] * 119)
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["quality_score"], 0)

    def test_flat_market_does_not_create_directional_signal(self):
        rows = []
        start = int(time.time()) - 121 * 60
        for i in range(120):
            rows.append({
                "time": start + i * 60,
                "open": 1.0,
                "high": 1.001,
                "low": 0.999,
                "close": 1.0,
                "volume": 0,
            })
        result = DemoAutoAgent._quality_signal(rows)
        self.assertEqual(result["signal"], "WAIT")

    def test_open_candle_is_excluded(self):
        now = time.time()
        rows = [
            {"time": now - 120, "open": 1, "high": 1, "low": 1, "close": 1},
            {"time": now - 60, "open": 1, "high": 1, "low": 1, "close": 1},
            {"time": now, "open": 1, "high": 1, "low": 1, "close": 1},
        ]
        closed = DemoAutoAgent._closed_candles(rows, "1m")
        self.assertEqual(len(closed), 1)


if __name__ == "__main__":
    unittest.main()
