import unittest
from unittest.mock import patch

import app as app_module


class TrendNoiseToleranceTests(unittest.TestCase):
    def test_sub_precision_price_noise_is_sideways(self):
        rows = []
        for index in range(60):
            close = 1.0 + (1e-12 if index % 2 else -1e-12)
            rows.append({
                "time": 1_700_000_000 + index * 60,
                "open": close, "high": close + 0.001,
                "low": close - 0.001, "close": close, "volume": 0,
            })
        engine_result = {
            "signal": "WAIT", "quality_score": 20, "available_factors": 20,
            "indicator_available": 20, "ta_available": 0,
            "indicator_buy_votes": 5, "indicator_sell_votes": 5,
            "ta_buy_votes": 0, "ta_sell_votes": 0,
            "buy_votes": 5, "sell_votes": 5, "neutral_votes": 10,
            "unavailable_factors": 30, "factors": [], "rsi": 50.0,
            "adx": 0.0, "candleTime": rows[-1]["time"], "reason": "test",
        }
        with patch("nova_auto_agent.DemoAutoAgent._quality_signal", return_value=engine_result):
            result = app_module.analyze_rows(rows)
        self.assertEqual(result["trendState"], "SIDEWAYS")


if __name__ == "__main__":
    unittest.main()
