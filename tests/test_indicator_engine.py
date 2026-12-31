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

    def test_heikin_ashi_vote_uses_recursive_prior_ha_values(self):
        rows = self.make_rows()
        ha_open = (rows[0]["open"] + rows[0]["close"]) / 2.0
        ha_close = (rows[0]["open"] + rows[0]["high"] +
                    rows[0]["low"] + rows[0]["close"]) / 4.0
        for row in rows[1:]:
            next_open = (ha_open + ha_close) / 2.0
            next_close = (row["open"] + row["high"] +
                          row["low"] + row["close"]) / 4.0
            ha_open, ha_close = next_open, next_close
        expected = "BUY" if ha_close > ha_open else "SELL" if ha_close < ha_open else "NEUTRAL"
        result = DemoAutoAgent._quality_signal(rows)
        self.assertEqual(result["factors"][46]["name"], "Heikin-Ashi")
        self.assertEqual(result["factors"][46]["vote"], expected)

    def test_insufficient_closed_candles_never_produce_entry(self):
        result = DemoAutoAgent._quality_signal(self.make_rows(count=49))
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["available_factors"], 0)


    def test_terminal_analysis_exposes_real_macd_adx_and_atr_metrics(self):
        from app import analyze_rows

        result = analyze_rows(self.make_rows())

        self.assertEqual(result["candleCount"], 180)
        self.assertTrue(math.isfinite(result["macd"]))
        self.assertTrue(math.isfinite(result["macdSignal"]))
        self.assertIsNotNone(result["adx"])
        self.assertGreaterEqual(result["adx"], 0)
        self.assertTrue(math.isfinite(result["atr14"]))
        self.assertTrue(math.isfinite(result["atrPercent"]))
        self.assertIn(result["trendState"], ("UP", "DOWN", "SIDEWAYS"))


if __name__ == "__main__":
    unittest.main()
