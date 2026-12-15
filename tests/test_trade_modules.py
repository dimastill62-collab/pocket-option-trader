import os
import tempfile
import unittest

from signal_accuracy import walk_forward_validate
from trade_stats import TradeStatsStore


class TradeStatsStoreTests(unittest.TestCase):
    def test_records_and_deduplicates_trade_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            store = TradeStatsStore(os.path.join(directory, "trades.jsonl"))
            trade = {
                "trade_id": "demo-1", "asset": "EURUSD_otc", "timeframe": "5s",
                "outcome": "WIN", "profit": 0.8
            }
            self.assertTrue(store.record_trade(trade))
            self.assertFalse(store.record_trade(trade))
            summary = store.summary()
            self.assertEqual(len(summary), 1)
            self.assertEqual(summary[0]["wins"], 1)
            self.assertEqual(summary[0]["win_rate"], 100.0)


class WalkForwardTests(unittest.TestCase):
    def test_walk_forward_uses_only_past_rows_and_reports_sample_size(self):
        rows = []
        for index in range(500):
            price = 100.0 + index
            rows.append({
                "time": index * 60, "open": price - 0.2, "high": price + 0.3,
                "low": price - 0.3, "close": price
            })

        seen_lengths = []
        def always_buy(prefix):
            seen_lengths.append(len(prefix))
            return {"signal": "BUY"}

        result = walk_forward_validate(rows, always_buy, min_trades=30, min_win_rate=85)
        self.assertEqual(result["status"], "PASS")
        self.assertGreaterEqual(result["trades"], 30)
        self.assertTrue(all(length < len(rows) for length in seen_lengths))
        self.assertEqual(result["win_rate"], 100.0)

    def test_insufficient_history_is_not_pass(self):
        result = walk_forward_validate([], lambda prefix: {"signal": "BUY"})
        self.assertEqual(result["status"], "INSUFFICIENT")
        self.assertIsNone(result["win_rate"])


if __name__ == "__main__":
    unittest.main()
