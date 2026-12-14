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
        self.assertEqual(len(closed), 2)

    def test_stake_is_limited_to_supported_demo_range(self):
        with self.assertRaises(ValueError):
            DemoAutoAgent().start(stake=0.5)
        with self.assertRaises(ValueError):
            DemoAutoAgent().start(stake=101)

    def test_auto_scanner_checks_forex_and_otc_on_5s_to_1m(self):
        agent = DemoAutoAgent()
        calls = []
        agent.configure(
            get_client=lambda: None,
            get_markets=lambda: [
                {"symbol": "EURUSD", "name": "Euro / U.S. Dollar", "assetType": "FOREX", "payout": 90},
                {"symbol": "GBPJPY", "name": "British Pound / Japanese Yen", "assetType": "FOREX", "payout": 88},
                {"symbol": "EURUSD_otc", "name": "EUR/USD OTC", "assetType": "OTC", "payout": 92},
                {"symbol": "AAPL", "name": "Apple", "assetType": "STOCK", "payout": 90},
            ],
            get_candles=lambda symbol, timeframe, count: calls.append((symbol, timeframe, count)) or [],
            analyze=lambda rows: {},
        )
        best, scanned = agent._scan_best_market()
        self.assertIsNone(best)
        self.assertEqual(scanned, 12)
        self.assertEqual({timeframe for _, timeframe, _ in calls}, {"5s", "15s", "30s", "1m"})
        self.assertEqual({symbol for symbol, _, _ in calls}, {"EURUSD", "GBPJPY", "EURUSD_otc"})
        self.assertTrue(all(count == 1500 for _, _, count in calls))


if __name__ == "__main__":
    unittest.main()
