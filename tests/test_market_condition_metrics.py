import unittest
from unittest.mock import patch

import app as app_module


class MarketConditionMetricsTests(unittest.TestCase):
    def test_metrics_are_derived_from_closed_candles(self):
        rows = []
        for index in range(60):
            close = 1.0 + index * 0.001
            rows.append({
                "time": 1_700_000_000 + index * 60,
                "open": close - 0.0005,
                "high": close + 0.002,
                "low": close - 0.002,
                "close": close,
                "volume": 0,
            })
        engine_result = {
            "signal": "BUY", "quality_score": 70, "available_factors": 45,
            "indicator_available": 45, "ta_available": 0,
            "indicator_buy_votes": 30, "indicator_sell_votes": 10,
            "ta_buy_votes": 0, "ta_sell_votes": 0,
            "buy_votes": 30, "sell_votes": 10, "neutral_votes": 5,
            "unavailable_factors": 5, "factors": [], "rsi": 65.0,
            "adx": 25.0, "candleTime": rows[-1]["time"],
            "reason": "test",
        }
        with patch("nova_auto_agent.DemoAutoAgent._quality_signal", return_value=engine_result):
            result = app_module.analyze_rows(rows)

        self.assertEqual(result["candleCount"], 60)
        self.assertEqual(result["trendState"], "UP")
        self.assertAlmostEqual(result["atr14"], 0.004)
        self.assertGreater(result["atrPercent"], 0)
        self.assertEqual(result["rsi"], 65.0)
        self.assertEqual(result["candleTime"], rows[-1]["time"])
        self.assertNotIn("winRate", result)
        self.assertNotIn("accuracy", result)

    def test_sideways_trend_is_not_forced_into_buy_or_sell(self):
        rows = []
        for index in range(60):
            close = 1.0 + (0.0001 if index % 2 else -0.0001)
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
            "adx": 10.0, "candleTime": rows[-1]["time"],
            "reason": "test",
        }
        with patch("nova_auto_agent.DemoAutoAgent._quality_signal", return_value=engine_result):
            result = app_module.analyze_rows(rows)

        self.assertEqual(result["trendState"], "SIDEWAYS")
        self.assertEqual(result["signal"], "WAIT")


if __name__ == "__main__":
    unittest.main()
