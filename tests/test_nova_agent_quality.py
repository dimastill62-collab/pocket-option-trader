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

    def test_engine_reports_50_factors_and_marks_missing_volume_unavailable(self):
        rows = []
        start = int(time.time()) - 161 * 60
        for i in range(160):
            price = 1.0 + i * 0.0001 + (0.0002 if i % 3 == 0 else -0.00005)
            rows.append({
                "time": start + i * 60,
                "open": price - 0.00004,
                "high": price + 0.00008,
                "low": price - 0.00008,
                "close": price,
                "volume": 0,
            })
        result = DemoAutoAgent._quality_signal(rows)
        self.assertEqual(result["indicator_count"], 50)
        self.assertEqual(result["available_factors"], 40)
        self.assertEqual(result["unavailable_factors"], 10)
        self.assertEqual(result["buy_votes"] + result["sell_votes"] + result["neutral_votes"], 40)
        if result["signal"] == "BUY":
            self.assertGreaterEqual(result["buy_votes"], 40)
            self.assertLessEqual(result["sell_votes"], 5)
        if result["signal"] == "SELL":
            self.assertGreaterEqual(result["sell_votes"], 40)
            self.assertLessEqual(result["buy_votes"], 5)

    def test_volume_factors_are_available_when_broker_supplies_positive_volume(self):
        rows = []
        start = int(time.time()) - 161 * 60
        for i in range(160):
            price = 1.0 + i * 0.0001 + (0.0002 if i % 3 == 0 else -0.00005)
            rows.append({
                "time": start + i * 60,
                "open": price - 0.00004,
                "high": price + 0.00008,
                "low": price - 0.00008,
                "close": price,
                "volume": 1000 + i,
            })
        result = DemoAutoAgent._quality_signal(rows)
        self.assertEqual(result["indicator_count"], 50)
        self.assertEqual(result["available_factors"], 50)
        self.assertEqual(result["unavailable_factors"], 0)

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
            get_candles=lambda symbol, timeframe, count, deep=False: calls.append((symbol, timeframe, count, deep)) or [],
            analyze=lambda rows: {},
        )
        best, scanned = agent._scan_best_market()
        self.assertIsNone(best)
        self.assertEqual(scanned, 12)
        self.assertEqual({timeframe for _, timeframe, _, _ in calls}, {"5s", "15s", "30s", "1m"})
        self.assertEqual({symbol for symbol, _, _, _ in calls}, {"EURUSD", "GBPJPY", "EURUSD_otc"})
        self.assertEqual(sum(1 for _, _, count, deep in calls if count == 300 and not deep), 12)
        self.assertEqual(sum(1 for _, _, count, deep in calls if count == 300 and deep), 12)

    def test_agent_retries_deep_history_when_shallow_request_raises(self):
        import time

        agent = DemoAutoAgent()
        calls = []
        markets = [{
            "symbol": "EURUSD_otc", "name": "EUR/USD OTC",
            "assetType": "OTC", "payout": 90
        }]

        def get_candles(symbol, timeframe, count, deep=False):
            calls.append((symbol, timeframe, count, deep))
            if not deep:
                raise RuntimeError("short history timeout")
            seconds = {"5s": 5, "15s": 15, "30s": 30, "1m": 60}[timeframe]
            now = int(time.time())
            return [{
                "time": now - seconds * 200 + index * seconds,
                "open": 1.0, "high": 1.0, "low": 1.0,
                "close": 1.0, "volume": 0
            } for index in range(140)]

        agent.configure(
            get_client=lambda: None,
            get_markets=lambda: markets,
            get_candles=get_candles,
            analyze=lambda rows: {}
        )
        best, scanned = agent._scan_best_market()

        self.assertIsNone(best)
        self.assertEqual(scanned, 4)
        self.assertEqual(len(calls), 8)
        self.assertEqual(
            [(timeframe, deep) for _, timeframe, _, deep in calls],
            [(timeframe, deep) for timeframe in ("5s", "15s", "30s", "1m")
             for deep in (False, True)]
        )

    def test_balance_reader_rounds_real_balance_and_rejects_unknown_value(self):
        class BalanceClient:
            def __init__(self, value):
                self.value = value

            def balance(self):
                return self.value

        self.assertEqual(DemoAutoAgent._read_balance(BalanceClient(123.456)), 123.46)
        self.assertIsNone(DemoAutoAgent._read_balance(BalanceClient(-1)))


if __name__ == "__main__":
    unittest.main()
