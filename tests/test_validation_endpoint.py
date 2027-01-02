import time
import unittest
from unittest.mock import patch

import app as app_module


class ValidationEndpointTests(unittest.TestCase):
    def make_rows(self, count=400):
        start = int(time.time()) - count * 60 - 120
        return [{
            "time": start + index * 60,
            "open": 1.0 + index * 0.0001,
            "high": 1.0 + index * 0.0001 + 0.0002,
            "low": 1.0 + index * 0.0001,
            "close": 1.0 + index * 0.0001 + 0.0001,
            "volume": 0,
        } for index in range(count)]

    def test_validate_returns_all_four_modes_with_out_of_sample_results(self):
        rows = self.make_rows()
        fake_analysis = {
            "signal": "BUY", "quality_score": 99, "available_factors": 50, "adx": 30, "extension_atr": 0.5, "trendState": "UP",
            "buy_votes": 40, "sell_votes": 0, "price": rows[-1]["close"],
        }
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", return_value={
            "time": time.time() - 1, "price": 1.2, "ageSeconds": 1
        }), patch.object(app_module, "get_candles", return_value=rows), patch.object(
            app_module, "analyze_rows", return_value=fake_analysis
        ):
            response = app_module.app.test_client().get(
                "/api/validate?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["status"], "COMPLETE")
        self.assertEqual(set(data["modes"]), {"scalping", "trend", "safe", "sniper"})
        self.assertGreater(data["analysisPrefixesCalculated"], 0)
        self.assertTrue(all(
            item["method"].startswith("decision after closed candle")
            for item in data["modes"].values()
        ))

    def test_validate_stops_when_quote_is_not_fresh(self):
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", return_value=None), patch.object(
            app_module, "get_candles"
        ) as candle_fetch:
            response = app_module.app.test_client().get(
                "/api/validate?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["status"], "NO_FRESH_QUOTE")
        candle_fetch.assert_not_called()

    def test_validate_rechecks_live_quote_after_walk_forward_analysis(self):
        rows = self.make_rows()
        fake_analysis = {
            "signal": "BUY", "quality_score": 99, "available_factors": 50,
            "adx": 30, "extension_atr": 0.5, "trendState": "UP",
            "buy_votes": 40, "sell_votes": 0, "price": rows[-1]["close"],
        }
        fresh_quote = {"time": time.time() - 1, "price": 1.2, "ageSeconds": 1}
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", side_effect=[fresh_quote, None]) as quote_check, patch.object(
            app_module, "get_candles", return_value=rows
        ), patch.object(app_module, "analyze_rows", return_value=fake_analysis):
            response = app_module.app.test_client().get(
                "/api/validate?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(quote_check.call_count, 2)
        self.assertEqual(response.status_code, 503)
        data = response.get_json()
        self.assertEqual(data["status"], "NO_FRESH_QUOTE")
        self.assertFalse(data["quoteReady"])
        self.assertEqual(data["modes"], {})

    def test_analyze_blocks_malformed_history_before_running_signal_engine(self):
        rows = self.make_rows(60)
        rows[-1]["high"] = rows[-1]["low"] - 0.5
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", return_value={
            "time": time.time() - 1, "price": 1.2, "ageSeconds": 1
        }), patch.object(app_module, "get_candles", return_value=rows), patch.object(
            app_module, "analyze_rows"
        ) as analysis:
            response = app_module.app.test_client().get(
                "/api/analyze?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["signal"], "WAIT")
        self.assertFalse(data["historyReady"])
        self.assertIn("некорректные OHLCV", data["reasons"][0])
        analysis.assert_not_called()

    def test_analyze_blocks_signal_if_quote_expires_during_analysis(self):
        rows = self.make_rows(60)
        fresh_quote = {"time": time.time() - 1, "price": 1.2, "ageSeconds": 1}
        fake_analysis = {
            "signal": "BUY", "strength": 90, "quality_score": 90,
            "available_factors": 45, "price": rows[-1]["close"],
            "reasons": ["test"],
        }
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", side_effect=[fresh_quote, None]) as quote_check, patch.object(
            app_module, "get_candles", return_value=rows
        ), patch.object(app_module, "analyze_rows", return_value=fake_analysis):
            response = app_module.app.test_client().get(
                "/api/analyze?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(quote_check.call_count, 2)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["signal"], "WAIT")
        self.assertFalse(response.get_json()["quoteReady"])

    def test_market_probe_checks_real_quote_and_history_without_signal_analysis(self):
        rows = self.make_rows(60)
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", return_value={
            "time": time.time() - 1, "price": 1.2, "ageSeconds": 1
        }), patch.object(app_module, "get_candles", return_value=rows), patch.object(
            app_module, "analyze_rows"
        ) as analysis:
            response = app_module.app.test_client().get(
                "/api/market_probe?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["quoteReady"])
        self.assertTrue(data["historyReady"])
        self.assertEqual(data["candleCount"], 60)
        analysis.assert_not_called()

    def test_market_probe_stops_without_a_fresh_broker_quote(self):
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", return_value=None), patch.object(
            app_module, "get_candles"
        ) as candle_fetch:
            response = app_module.app.test_client().get(
                "/api/market_probe?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.get_json()["quoteReady"])
        candle_fetch.assert_not_called()

    def test_market_probe_reports_history_gap_without_fabricating_data(self):
        rows = self.make_rows(20)
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", return_value={
            "time": time.time() - 1, "price": 1.2, "ageSeconds": 1
        }), patch.object(app_module, "get_candles", return_value=rows):
            response = app_module.app.test_client().get(
                "/api/market_probe?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["quoteReady"])
        self.assertFalse(data["historyReady"])
        self.assertEqual(data["candleCount"], 20)

    def test_market_probe_rejects_malformed_ohlc_even_with_50_fresh_candles(self):
        rows = self.make_rows(60)
        rows[-1]["high"] = rows[-1]["low"] - 1
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", return_value={
            "time": time.time() - 1, "price": 1.2, "ageSeconds": 1
        }), patch.object(app_module, "get_candles", return_value=rows):
            response = app_module.app.test_client().get(
                "/api/market_probe?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["quoteReady"])
        self.assertFalse(data["historyReady"])
        self.assertIn("некорректные OHLCV", data["error"])

    def test_scan_blocks_signal_if_quote_expires_during_analysis(self):
        count = 60
        start = int(time.time()) - count * 5 - 1
        rows = [{
            "time": start + index * 5,
            "open": 1.0 + index * 0.0001,
            "high": 1.0 + index * 0.0001 + 0.0002,
            "low": 1.0 + index * 0.0001,
            "close": 1.0 + index * 0.0001 + 0.0001,
            "volume": 0,
        } for index in range(count)]
        fresh_quote = {"time": time.time() - 1, "price": 1.2, "ageSeconds": 1}
        fake_analysis = {
            "signal": "BUY", "strength": 95, "score": 90,
            "available_factors": 50, "candleTime": rows[-1]["time"],
            "reasons": ["test signal"],
        }
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "name": "EUR/USD", "assetType": "FOREX"
        }]), patch.object(
            app_module, "get_fresh_quote", side_effect=[fresh_quote, None]
        ) as quote_check, patch.object(
            app_module, "get_candles", return_value=rows
        ), patch.object(
            app_module, "analyze_rows", return_value=fake_analysis
        ), patch.object(
            app_module, "apply_news_guard", side_effect=lambda value, *_args: value
        ):
            response = app_module.app.test_client().get(
                "/api/scan?symbol=EURUSD&interval=5s&mode=scalping"
            )
        self.assertEqual(quote_check.call_count, 2)
        self.assertEqual(response.status_code, 200)
        result = response.get_json()["results"][0]
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["strength"], 0)
        self.assertIn("устарела во время сканирования", result["error"])

    def test_mtf_blocks_consensus_if_quote_expires_during_analysis(self):
        count = 60
        start = int(time.time()) - count * 5 - 1
        rows = [{
            "time": start + index * 5,
            "open": 1.0 + index * 0.0001,
            "high": 1.0 + index * 0.0001 + 0.0002,
            "low": 1.0 + index * 0.0001,
            "close": 1.0 + index * 0.0001 + 0.0001,
            "volume": 0,
        } for index in range(count)]
        fresh_quote = {"time": time.time() - 1, "price": 1.2, "ageSeconds": 1}
        fake_analysis = {
            "historyReady": True, "signal": "BUY", "strength": 90,
            "buy_votes": 40, "sell_votes": 0, "price": rows[-1]["close"],
            "reasons": [],
        }
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", side_effect=[fresh_quote, None]) as quote_check, patch.object(
            app_module, "get_candles", return_value=rows
        ), patch.object(app_module, "analyze_rows", return_value=fake_analysis), patch.object(
            app_module, "apply_news_guard", side_effect=lambda value, *_args: value
        ):
            response = app_module.app.test_client().get(
                "/api/mtf?symbol=EURUSD&timeframes=5s"
            )
        self.assertEqual(quote_check.call_count, 2)
        self.assertEqual(response.status_code, 503)
        data = response.get_json()
        self.assertEqual(data["signal"], "WAIT")
        self.assertFalse(data["quoteReady"])
        self.assertFalse(data["complete"])
        self.assertEqual(data["results"][0]["signal"], "WAIT")
        self.assertEqual(data["results"][0]["strength"], 0)

    def test_validate_rejects_unsupported_timeframe(self):
        response = app_module.app.test_client().get(
            "/api/validate?symbol=EURUSD&interval=45s"
        )
        self.assertEqual(response.status_code, 400)


    def test_health_distinguishes_socket_connected_from_live_feed_ready(self):
        class FakeClient:
            authenticated = True
            def is_connected(self):
                return True
            def quote_status(self, max_age=30):
                return {"ready": False, "lastQuoteAt": None, "freshSymbols": 0}

        with patch.object(app_module, "get_client", return_value=FakeClient()):
            response = app_module.app.test_client().get("/api/health")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["status"], "waiting")
        self.assertEqual(data["socketStatus"], "connected")
        self.assertFalse(data["marketFeedReady"])
        self.assertFalse(data["quoteStreamReady"])
        self.assertEqual(data["freshQuoteSymbols"], 0)

    def test_health_reports_ready_only_when_fresh_quote_exists(self):
        class FakeClient:
            authenticated = True
            def is_connected(self):
                return True
            def quote_status(self, max_age=30):
                return {"ready": True, "lastQuoteAt": 1234567890, "freshSymbols": 2}

        with patch.object(app_module, "get_client", return_value=FakeClient()):
            response = app_module.app.test_client().get("/api/health")
        data = response.get_json()
        self.assertEqual(data["status"], "ready")
        self.assertTrue(data["marketFeedReady"])
        self.assertEqual(data["freshQuoteSymbols"], 2)


    def test_mtf_success_response_matches_frontend_contract_and_requires_full_consensus(self):
        def rows_for(interval):
            seconds = app_module.TIMEFRAMES[interval]
            count = 60
            start = int(time.time()) - count * seconds - 2
            return [{
                "time": start + index * seconds,
                "open": 1.0 + index * 0.0001,
                "high": 1.0 + index * 0.0001 + 0.0002,
                "low": 1.0 + index * 0.0001,
                "close": 1.0 + index * 0.0001 + 0.0001,
                "volume": 0,
            } for index in range(count)]

        fresh_quote = {"time": time.time() - 1, "price": 1.2, "ageSeconds": 1}
        fake_analysis = {
            "historyReady": True, "signal": "BUY", "strength": 88,
            "buy_votes": 36, "sell_votes": 4, "price": 1.006,
            "reasons": ["trend aligned"],
        }
        with patch.object(app_module, "markets", return_value=[{
            "symbol": "EURUSD", "assetType": "FOREX"
        }]), patch.object(app_module, "get_fresh_quote", return_value=fresh_quote), patch.object(
            app_module, "get_candles", side_effect=lambda _symbol, interval, *_args, **_kwargs: rows_for(interval)
        ), patch.object(app_module, "analyze_rows", return_value=fake_analysis), patch.object(
            app_module, "apply_news_guard", side_effect=lambda value, *_args: value
        ):
            response = app_module.app.test_client().get(
                "/api/mtf?symbol=EURUSD&timeframes=5s,1m"
            )

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["requestedTimeframes"], ["5s", "1m"])
        self.assertEqual(data["readyCount"], 2)
        self.assertEqual(data["buyCount"], 2)
        self.assertEqual(data["sellCount"], 0)
        self.assertEqual(data["waitCount"], 0)
        self.assertTrue(data["complete"])
        self.assertTrue(data["quoteReady"])
        self.assertEqual(data["signal"], "BUY")
        self.assertEqual([item["status"] for item in data["results"]], ["ready", "ready"])
        self.assertTrue(all(item["closedCandles"] >= 50 for item in data["results"]))



class AnalysisModeGateTests(unittest.TestCase):
    def test_scanner_mode_gate_keeps_or_blocks_signal_by_mode(self):
        candidate = {
            "signal": "BUY", "quality_score": 80, "strength": 80,
            "available_factors": 42, "adx": 30, "extension_atr": 0.5, "trendState": "UP",
            "reasons": ["base consensus"],
        }
        scalping = app_module.apply_analysis_mode(candidate, "scalping")
        trend = app_module.apply_analysis_mode(candidate, "trend")
        safe = app_module.apply_analysis_mode(candidate, "safe")
        sniper = app_module.apply_analysis_mode(candidate, "sniper")
        self.assertEqual(scalping["signal"], "BUY")
        self.assertEqual(trend["signal"], "BUY")
        self.assertEqual(safe["signal"], "WAIT")
        self.assertEqual(sniper["signal"], "WAIT")
        self.assertIn("Фильтр режима safe", safe["mode_guard_reason"])
        self.assertEqual(candidate["signal"], "BUY")

    def test_explicit_zero_quality_does_not_fall_back_to_strength(self):
        candidate = {
            "signal": "BUY", "quality_score": 0, "strength": 99,
            "available_factors": 50, "adx": 30, "extension_atr": 0.5, "trendState": "UP", "reasons": [],
        }
        result = app_module.apply_analysis_mode(candidate, "scalping")
        self.assertEqual(result["signal"], "WAIT")
        self.assertIn("качество 0/100", result["mode_guard_reason"])

    def test_scanner_mode_gate_rejects_unknown_mode(self):
        with self.assertRaises(ValueError):
            app_module.apply_analysis_mode({"signal": "BUY"}, "turbo")


if __name__ == "__main__":
    unittest.main()
