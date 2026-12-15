import json
import os
import tempfile
import unittest

from trade_stats import TradeStatsStore


class TradeStatsStoreTests(unittest.TestCase):
    def test_records_and_aggregates_json_trade_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "history.json")
            store = TradeStatsStore(path)
            self.assertEqual(store.status, "JSON_LOCAL_FILE")
            trade = {
                "trade_id": "demo-1", "asset": "EURUSD_otc", "timeframe": "15s",
                "direction": "BUY", "stake": 1, "outcome": "WIN", "profit": 0.9,
                "quality_score": 88, "closed_at": "2026-12-13T00:00:00+00:00",
                "balance_before": 100, "balance_after": 100.9
            }
            self.assertTrue(store.record_trade(trade))
            self.assertFalse(store.record_trade(trade))
            store.record_trade({
                **trade, "trade_id": "demo-2", "outcome": "LOSS", "profit": -1,
                "quality_score": 80, "balance_before": 100.9, "balance_after": 99.9
            })
            row = store.summary()[0]
            self.assertEqual(row["trades"], 2)
            self.assertEqual(row["wins"], 1)
            self.assertEqual(row["losses"], 1)
            self.assertEqual(row["draws"], 0)
            self.assertEqual(row["resolved_trades"], 2)
            self.assertEqual(row["win_rate"], 50.0)
            self.assertAlmostEqual(row["net_profit"], -0.1)
            self.assertEqual(row["avg_quality"], 84.0)

            reopened = TradeStatsStore(path)
            self.assertEqual(reopened.summary()[0]["trades"], 2)
            history = reopened.history()
            self.assertEqual(history[0]["trade_id"], "demo-2")
            self.assertEqual(history[0]["balance_before"], 100.9)
            with open(path, encoding="utf-8") as stream:
                self.assertIsInstance(json.load(stream), list)

    def test_draws_do_not_dilute_resolved_trade_win_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            store = TradeStatsStore(os.path.join(directory, "history.json"))
            store.record_trade({
                "trade_id": "w", "asset": "A_otc", "timeframe": "5s",
                "outcome": "WIN", "profit": 0.8, "quality_score": 90
            })
            store.record_trade({
                "trade_id": "d", "asset": "A_otc", "timeframe": "5s",
                "outcome": "DRAW", "profit": 0, "quality_score": 90
            })
            row = store.summary()[0]
            self.assertEqual(row["win_rate"], 100.0)
            self.assertEqual(row["resolved_trades"], 1)
            self.assertEqual(row["draws"], 1)

    def test_history_is_limited_and_newest_first(self):
        with tempfile.TemporaryDirectory() as directory:
            store = TradeStatsStore(os.path.join(directory, "history.json"))
            for index in range(4):
                store.record_trade({
                    "trade_id": str(index), "asset": "A", "timeframe": "1m",
                    "outcome": "WIN", "profit": 1
                })
            self.assertEqual([r["trade_id"] for r in store.history(2)], ["3", "2"])

    def test_corrupt_history_is_not_silently_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "history.json")
            original = "{not valid json"
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(original)
            store = TradeStatsStore(path)
            with self.assertRaisesRegex(RuntimeError, "refusing to overwrite"):
                store.record_trade({
                    "trade_id": "new", "asset": "A", "timeframe": "1m",
                    "outcome": "WIN", "profit": 1
                })
            with open(path, encoding="utf-8") as stream:
                self.assertEqual(stream.read(), original)


if __name__ == "__main__":
    unittest.main()
