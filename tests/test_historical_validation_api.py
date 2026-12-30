import time
import unittest
from unittest.mock import patch

import app as app_module


class HistoricalValidationApiTests(unittest.TestCase):
    def make_rows(self, count=240, interval_seconds=60, start=None):
        now = time.time()
        first = int(start if start is not None else now - count * interval_seconds)
        return [{
            "time": first + index * interval_seconds,
            "open": 1.1000 + index * 0.00001,
            "high": 1.1010 + index * 0.00001,
            "low": 1.0990 + index * 0.00001,
            "close": 1.1005 + index * 0.00001,
            "volume": 0,
        } for index in range(count)]

    @staticmethod
    def market():
        return [{"symbol": "EURUSD", "name": "EUR/USD", "assetType": "FOREX"}]

    @staticmethod
    def quote():
        return {"time": time.time() - 0.5, "price": 1.102, "ageSeconds": 0.5}

    def test_validation_requires_fresh_broker_quote(self):
        with patch.object(app_module, "markets", return_value=self.market()), patch.object(
            app_module, "get_fresh_quote", return_value=None
        ), patch.object(app_module, "get_candles") as candles:
            response = app_module.app.test_client().get(
                "/api/validate?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["status"], "NO_FRESH_QUOTE")
        candles.assert_not_called()

    def test_validation_refuses_stale_history_even_with_fresh_quote(self):
        stale_start = int(time.time()) - 24 * 3600
        rows = self.make_rows(start=stale_start)
        with patch.object(app_module, "markets", return_value=self.market()), patch.object(
            app_module, "get_fresh_quote", return_value=self.quote()
        ), patch.object(app_module, "get_candles", return_value=rows), patch.object(
            app_module, "analyze_rows"
        ) as analyze:
            response = app_module.app.test_client().get(
                "/api/validate?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["status"], "STALE_HISTORY")
        analyze.assert_not_called()

    def test_validation_requires_exactly_123_closed_candles(self):
        rows = self.make_rows(122, start=int(time.time()) - 122 * 60 - 120)
        with patch.object(app_module, "markets", return_value=self.market()), patch.object(
            app_module, "get_fresh_quote", return_value=self.quote()
        ), patch.object(app_module, "get_candles", return_value=rows), patch.object(
            app_module, "analyze_rows"
        ) as analyze:
            response = app_module.app.test_client().get(
                "/api/validate?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["status"], "INSUFFICIENT_HISTORY")
        self.assertEqual(data["closedCandles"], 122)
        self.assertEqual(data["requiredCandles"], 123)
        analyze.assert_not_called()
    def test_validation_runs_all_four_mode_gates_on_shared_prefix_cache(self):
        rows = self.make_rows()
        deterministic = {
            "signal": "BUY", "quality_score": 99,
            "available_factors": 50, "adx": 30, "extension_atr": 0.5, "trendState": "UP",
        }
        with patch.object(app_module, "markets", return_value=self.market()), patch.object(
            app_module, "get_fresh_quote", return_value=self.quote()
        ), patch.object(app_module, "get_candles", return_value=rows), patch.object(
            app_module, "analyze_rows", return_value=deterministic
        ) as analyze:
            response = app_module.app.test_client().get(
                "/api/validate?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["status"], "COMPLETE")
        self.assertEqual(set(data["modes"]), {"scalping", "trend", "safe", "sniper"})
        self.assertEqual(data["modeRules"], app_module.ANALYSIS_MODE_RULES)
        self.assertLessEqual(data["analysisPrefixesCalculated"], 120)
        self.assertEqual(analyze.call_count, data["analysisPrefixesCalculated"])
        for mode in data["modes"].values():
            self.assertEqual(mode["status"], "PASS")
            self.assertGreaterEqual(mode["resolved_trades"], 30)
            self.assertGreaterEqual(mode["win_rate"], 85.0)

    def test_two_to_five_hour_validation_requests_deep_history(self):
        for frame, seconds in (("2h", 7200), ("3h", 10800), ("4h", 14400), ("5h", 18000)):
            rows = self.make_rows(200, interval_seconds=seconds)
            deterministic = {
                "signal": "BUY", "quality_score": 99,
                "available_factors": 50, "adx": 30, "extension_atr": 0.5, "trendState": "UP",
            }
            with patch.object(app_module, "markets", return_value=self.market()), patch.object(
                app_module, "get_fresh_quote", return_value=self.quote()
            ), patch.object(app_module, "get_candles", return_value=rows) as candles, patch.object(
                app_module, "analyze_rows", return_value=deterministic
            ):
                response = app_module.app.test_client().get(
                    "/api/validate?symbol=EURUSD&interval=" + frame
                )
            self.assertEqual(response.status_code, 200, frame)
            data = response.get_json()
            self.assertEqual(data["status"], "COMPLETE", frame)
            self.assertTrue(candles.call_args.kwargs["deep"], frame)
            for mode in data["modes"].values():
                self.assertGreaterEqual(mode["resolved_trades"], 30, frame)

    def test_validation_rejects_unknown_symbol_and_timeframe(self):
        with patch.object(app_module, "markets", return_value=self.market()):
            bad_symbol = app_module.app.test_client().get(
                "/api/validate?symbol=NOTREAL&interval=1m"
            )
            bad_frame = app_module.app.test_client().get(
                "/api/validate?symbol=EURUSD&interval=45s"
            )
        self.assertEqual(bad_symbol.status_code, 400)
        self.assertEqual(bad_frame.status_code, 400)


    def test_validation_requests_paginated_history_for_aggregated_timeframes(self):
        frames = {
            "3s": 3, "5s": 5, "10s": 10, "15s": 15, "30s": 30,
            "1m": 60, "2m": 120, "3m": 180, "5m": 300,
            "10m": 600, "15m": 900, "20m": 1200, "30m": 1800,
            "1h": 3600, "2h": 7200, "3h": 10800,
            "4h": 14400, "5h": 18000,
        }
        deterministic = {
            "signal": "BUY", "quality_score": 99,
            "available_factors": 50, "adx": 30, "extension_atr": 0.5, "trendState": "UP",
        }
        for frame, seconds in frames.items():
            with self.subTest(frame=frame):
                rows = self.make_rows(240, interval_seconds=seconds)
                with patch.object(app_module, "markets", return_value=self.market()), patch.object(
                    app_module, "get_fresh_quote", return_value=self.quote()
                ), patch.object(app_module, "get_candles", return_value=rows) as candles, patch.object(
                    app_module, "analyze_rows", return_value=deterministic
                ):
                    response = app_module.app.test_client().get(
                        "/api/validate?symbol=EURUSD&interval=" + frame
                    )
                self.assertEqual(response.status_code, 200, frame)
                self.assertTrue(candles.call_args.kwargs["deep"], frame)
                self.assertEqual(candles.call_args.args[2], app_module.validation_history_limit(frame), frame)

    def test_validation_history_budget_scales_with_timeframe_cooldown(self):
        expected = {
            "3s": 1600, "5s": 1170, "10s": 630, "15s": 450,
            "30s": 270, "1m": 1600, "2m": 1600, "5h": 1600,
        }
        for frame, count in expected.items():
            with self.subTest(frame=frame):
                self.assertEqual(app_module.validation_history_limit(frame), count)


if __name__ == "__main__":
    unittest.main()
