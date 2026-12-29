import time
import unittest

from nova_auto_agent import DemoAutoAgent


class SignalQualityTests(unittest.TestCase):
    def test_requires_at_least_50_closed_candles(self):
        result = DemoAutoAgent._quality_signal([{"open": 1, "high": 1, "low": 1, "close": 1}] * 49)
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
            self.assertGreaterEqual(result["buy_votes"], 30)
            self.assertLessEqual(result["sell_votes"], 5)
            self.assertGreaterEqual(result["quality_score"], 80)
        if result["signal"] == "SELL":
            self.assertGreaterEqual(result["sell_votes"], 30)
            self.assertLessEqual(result["buy_votes"], 5)
            self.assertGreaterEqual(result["quality_score"], 80)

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

    def test_legacy_trade_start_is_hard_disabled(self):
        agent = DemoAutoAgent()
        calls = []
        agent.configure(
            get_client=lambda: calls.append("client"),
            get_markets=lambda: calls.append("markets"),
            get_candles=lambda *args, **kwargs: calls.append("candles"),
            analyze=lambda rows: {},
        )
        with self.assertRaisesRegex(RuntimeError, "READ-ONLY"):
            agent.start(asset="EURUSD", timeframe="1m")
        self.assertEqual(calls, [])
        self.assertFalse(agent.snapshot()["running"])
        self.assertEqual(agent.snapshot()["mode"], "READ_ONLY")

    def test_legacy_execution_loop_is_hard_disabled(self):
        with self.assertRaisesRegex(RuntimeError, "READ-ONLY"):
            DemoAutoAgent()._run()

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
        self.assertEqual(scanned, 5)
        self.assertEqual({timeframe for _, timeframe, _, _ in calls}, {"5s", "10s", "15s", "1m"})
        self.assertEqual({symbol for symbol, _, _, _ in calls}, {"EURUSD", "GBPJPY", "EURUSD_otc"})
        self.assertTrue(all(count == 300 and not deep for _, _, count, deep in calls))


    def test_auto_scanner_finishes_full_catalogue_before_selecting_best(self):
        agent = DemoAutoAgent()
        calls = []
        markets = [
            {"symbol": "FX%02d" % index, "name": "Forex %02d" % index,
             "assetType": "FOREX", "payout": 90}
            for index in range(13)
        ]
        agent.configure(
            get_client=lambda: None,
            get_markets=lambda: markets,
            get_candles=lambda symbol, timeframe, count, deep=False:
                calls.append((symbol, timeframe, count, deep)) or [],
            analyze=lambda rows: {},
        )
        best, scanned = agent._scan_best_market()
        self.assertIsNone(best)
        self.assertEqual(scanned, 8)
        self.assertEqual(agent.snapshot()["scan_cycle_asset_offset"], 8)
        self.assertEqual(len(calls), 8)

        best, scanned = agent._scan_best_market()
        self.assertIsNone(best)
        self.assertEqual(scanned, 5)
        state = agent.snapshot()
        self.assertTrue(state["scan_cycle_complete"])
        self.assertEqual(state["last_full_scan_combinations"], 13)
        self.assertEqual(len(calls), 13)

    def test_fast_initial_m1_scan_selects_best_fresh_indicator_candidate(self):
        agent = DemoAutoAgent()
        calls = []
        now = int(time.time())
        markets = [
            {"symbol": "EURUSD", "name": "EUR/USD", "assetType": "FOREX", "payout": 90},
            {"symbol": "GBPJPY_otc", "name": "GBP/JPY OTC", "assetType": "OTC", "payout": 85},
            {"symbol": "AAPL", "name": "Apple", "assetType": "STOCK", "payout": 95},
        ]

        def candles(symbol, timeframe, count, deep=False):
            calls.append((symbol, timeframe, count, deep))
            return [
                {"time": now - (61 - index) * 60, "open": 1.0, "high": 1.01,
                 "low": 0.99, "close": 1.0 if symbol == "EURUSD" else 2.0,
                 "volume": 100}
                for index in range(60)
            ]

        agent.configure(
            get_client=lambda: None,
            get_markets=lambda: markets,
            get_candles=candles,
            analyze=lambda rows: {},
        )
        agent._candles_are_fresh = lambda rows, timeframe: True
        agent._quality_signal = lambda rows: {
            "signal": "BUY", "quality_score": 85 if rows[-1]["close"] == 1.0 else 92,
            "buy_votes": 45, "sell_votes": 2, "neutral_votes": 3,
            "indicator_count": 50, "available_factors": 50,
            "price": rows[-1]["close"], "candleTime": rows[-1]["time"],
        }

        best, scanned = agent._scan_initial_m1()

        self.assertEqual(scanned, 2)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(call[1:] == ("1m", 300, False) for call in calls))
        self.assertEqual(best["asset"], "GBPJPY_otc")
        self.assertEqual(best["timeframe"], "1m")
        self.assertEqual(best["signal"], "BUY")
        self.assertEqual(best["quality_score"], 92)

    def test_auto_scanner_respects_selected_timeframes(self):
        agent = DemoAutoAgent()
        calls = []
        agent.configure(
            get_client=lambda: None,
            get_markets=lambda: [
                {"symbol": "EURUSD", "name": "Euro / U.S. Dollar", "assetType": "FOREX", "payout": 90},
                {"symbol": "EURUSD_otc", "name": "EUR/USD OTC", "assetType": "OTC", "payout": 92},
            ],
            get_candles=lambda symbol, timeframe, count, deep=False: calls.append(timeframe) or [],
            analyze=lambda rows: {},
        )
        with agent._lock:
            agent._state["scan_timeframes"] = ["15s", "1m"]
        best, scanned = agent._scan_best_market()
        self.assertIsNone(best)
        self.assertEqual(scanned, 2)
        self.assertEqual(set(calls), {"15s", "1m"})


if __name__ == "__main__":
    unittest.main()
