import unittest

from app import analyze_rows


class AnalyzeRowsInputGuardTests(unittest.TestCase):
    def make_rows(self, count=55):
        return [
            {
                "time": 1_700_000_000 + index * 60,
                "open": 100.0 + index,
                "high": 102.0 + index,
                "low": 99.0 + index,
                "close": 101.0 + index,
                "volume": 1000.0,
            }
            for index in range(count)
        ]

    def test_short_history_fails_closed(self):
        result = analyze_rows(self.make_rows(49))
        self.assertEqual(result["signal"], "WAIT")
        self.assertFalse(result["historyReady"])
        self.assertIsNone(result["price"])

    def test_non_finite_price_fails_closed(self):
        rows = self.make_rows()
        rows[-1]["close"] = float("nan")
        result = analyze_rows(rows)
        self.assertEqual(result["signal"], "WAIT")
        self.assertIn("некорректная", result["reasons"][0].lower())
        self.assertFalse(result["historyReady"])

    def test_impossible_ohlc_range_fails_closed(self):
        rows = self.make_rows()
        rows[-1]["high"] = rows[-1]["low"] - 1
        result = analyze_rows(rows)
        self.assertEqual(result["signal"], "WAIT")
        self.assertFalse(result["historyReady"])

    def test_duplicate_or_out_of_order_timestamps_fail_closed(self):
        rows = self.make_rows()
        rows[-1]["time"] = rows[-2]["time"]
        result = analyze_rows(rows)
        self.assertEqual(result["signal"], "WAIT")
        self.assertFalse(result["historyReady"])

    def test_invalid_supplied_volume_fails_closed(self):
        rows = self.make_rows()
        rows[-1]["volume"] = float("inf")
        result = analyze_rows(rows)
        self.assertEqual(result["signal"], "WAIT")
        self.assertFalse(result["historyReady"])


if __name__ == "__main__":
    unittest.main()
