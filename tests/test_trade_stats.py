import unittest
from unittest.mock import patch

from trade_stats import TradeStatsStore


class TradeStatsStoreTests(unittest.TestCase):
    def test_without_database_is_explicitly_non_persistent(self):
        with patch.dict("os.environ", {}, clear=True):
            store = TradeStatsStore.from_environment()
        self.assertEqual(store.status, "POSTGRES_NOT_CONFIGURED")
        self.assertEqual(store.summary(), [])
        self.assertFalse(store.record_trade({
            "trade_id": "demo-1", "asset": "EURUSD_otc", "timeframe": "15s",
            "direction": "BUY", "stake": 1, "outcome": "WIN", "profit": 0.9,
            "closed_at": "2026-12-13T00:00:00+00:00"
        }))
        self.assertEqual(store.status, "MEMORY_ONLY_DATABASE_URL_MISSING")


if __name__ == "__main__":
    unittest.main()
