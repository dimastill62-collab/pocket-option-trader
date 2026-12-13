import unittest
from trade_stats import TradeStatsStore


class TradeStatsStoreTests(unittest.TestCase):
    def test_records_and_aggregates_without_external_database(self):
        store = TradeStatsStore.from_environment()
        self.assertEqual(store.status, "SESSION_MEMORY_ONLY")
        trade = {
            "trade_id": "demo-1", "asset": "EURUSD_otc", "timeframe": "15s",
            "direction": "BUY", "stake": 1, "outcome": "WIN", "profit": 0.9,
            "quality_score": 88, "closed_at": "2026-12-13T00:00:00+00:00"
        }
        self.assertTrue(store.record_trade(trade))
        self.assertFalse(store.record_trade(trade))
        store.record_trade({
            **trade, "trade_id": "demo-2", "outcome": "LOSS", "profit": -1,
            "quality_score": 80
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

    def test_draws_do_not_dilute_resolved_trade_win_rate(self):
        store = TradeStatsStore()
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


if __name__ == "__main__":
    unittest.main()
