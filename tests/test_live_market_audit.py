import unittest
import urllib.error
from unittest.mock import patch

from scripts.live_market_audit import INTERVALS, classify_market_probe, classify_news_guard, classify_validation, market_feed_ready, retryable_http_error, retryable_network_error


class LiveMarketAuditClassificationTests(unittest.TestCase):
    def test_audit_covers_all_eighteen_project_timeframes_in_order(self):
        self.assertEqual(INTERVALS, (
            "3s", "5s", "10s", "15s", "30s", "1m", "2m", "3m", "5m",
            "10m", "15m", "20m", "30m", "1h", "2h", "3h", "4h", "5h",
        ))

    def test_full_catalogue_skips_repeated_probes_after_asset_has_no_fresh_quote(self):
        from scripts import full_catalog_timeframe_audit as audit

        calls = []

        def no_quote(path, timeout=20):
            calls.append(path)
            return 503, {"quoteReady": False, "error": "No fresh quote"}

        with patch.object(audit, "request_json", side_effect=no_quote), \
             patch.object(audit.time, "sleep"):
            rows, summary = audit.check_symbol({"symbol": "CLOSED_otc", "assetType": "OTC"})

        self.assertEqual(len(calls), 1)
        self.assertIn("interval=1m", calls[0])
        self.assertEqual(len(rows), 18)
        self.assertEqual([row["interval"] for row in rows], list(audit.INTERVALS))
        self.assertTrue(all(row["status"] == "NO_FRESH_QUOTE" for row in rows))
        self.assertEqual(summary["no_fresh_quote"], 18)
        self.assertIsNone(next(row for row in rows if row["interval"] == "3s")["http_status"])

    def test_full_catalogue_checks_every_timeframe_when_initial_quote_is_fresh(self):
        from scripts import full_catalog_timeframe_audit as audit

        calls = []

        def fresh_quote(path, timeout=20):
            calls.append(path)
            return 200, {"quoteReady": True, "historyReady": True, "candleCount": 60}

        with patch.object(audit, "request_json", side_effect=fresh_quote), \
             patch.object(audit.time, "sleep"):
            rows, summary = audit.check_symbol({"symbol": "EURUSD", "assetType": "FOREX"})

        self.assertEqual(len(calls), 18)
        self.assertIn("interval=1m", calls[0])
        self.assertEqual(len(rows), 18)
        self.assertTrue(all(row["status"] == "READY" for row in rows))
        self.assertEqual(summary["ready"], 18)


    def test_full_catalogue_continues_other_timeframes_when_quote_is_fresh_but_history_is_missing(self):
        from scripts import full_catalog_timeframe_audit as audit

        calls = []

        def missing_history(path, timeout=20):
            calls.append(path)
            return 200, {"quoteReady": True, "historyReady": False, "candleCount": 12}

        with patch.object(audit, "request_json", side_effect=missing_history), \
             patch.object(audit.time, "sleep"):
            rows, summary = audit.check_symbol({"symbol": "EURUSD", "assetType": "FOREX"})

        self.assertEqual(len(calls), 18)
        self.assertEqual(len(rows), 18)
        self.assertTrue(all(row["status"] == "HISTORY_GAP" for row in rows))
        self.assertEqual(summary["history_gap"], 18)
        self.assertEqual(summary["no_fresh_quote"], 0)


    def test_validation_audit_preserves_required_candle_count(self):
        from pathlib import Path
        source = (Path(__file__).parents[1] / "scripts" / "live_market_audit.py").read_text(encoding="utf-8")
        self.assertIn('"required_candles": payload.get("requiredCandles")', source)
        self.assertIn('"required_candles": row["required_candles"]', source)

    def test_new_audits_replace_stale_runs_and_have_bounded_timeouts(self):
        from pathlib import Path
        workflow = (Path(__file__).parents[1] / ".github" / "workflows" / "live-market-audit.yml").read_text(encoding="utf-8")
        self.assertIn("cancel-in-progress: true", workflow)
        self.assertIn("timeout-minutes: 360", workflow)
        self.assertIn("timeout-minutes: 300", workflow)


    def test_signal_validation_covers_every_catalogue_asset_at_one_minute(self):
        from scripts.live_market_audit import build_validation_checks, INTERVALS
        catalogue = [
            {"symbol": "EURUSD", "assetType": "FOREX"},
            {"symbol": "GBPUSD", "assetType": "FOREX"},
            {"symbol": "EURUSD_otc", "assetType": "OTC"},
            {"symbol": "EURUSD", "assetType": "FOREX"},
        ]
        samples = catalogue[:2] + [catalogue[2]]
        checks = build_validation_checks(catalogue, samples)
        one_minute = [market["symbol"] for market, interval in checks if interval == "1m"]
        self.assertEqual(one_minute, ["EURUSD", "GBPUSD", "EURUSD_otc"])
        self.assertEqual(len(checks), 3 + 3 * (len(INTERVALS) - 1))
        self.assertEqual(len({(market["symbol"], interval) for market, interval in checks}), len(checks))

    def test_validation_sweep_serializes_requests_on_the_free_render_instance(self):
        from scripts.live_market_audit import VALIDATION_WORKERS
        self.assertEqual(VALIDATION_WORKERS, 1)

    def test_full_catalogue_audit_uses_one_worker_for_single_broker_chart_stream(self):
        from scripts.full_catalog_timeframe_audit import MAX_WORKERS
        self.assertEqual(MAX_WORKERS, 1)

    def test_complete_validation_is_complete(self):
        self.assertEqual(classify_validation(200, {"status": "COMPLETE"}), "complete")

    def test_insufficient_history_is_a_coverage_gap_not_an_api_failure(self):
        self.assertEqual(
            classify_validation(200, {"status": "INSUFFICIENT_HISTORY", "closedCandles": 42}),
            "history_gap",
        )

    def test_stale_history_is_a_coverage_gap_not_an_api_failure(self):
        self.assertEqual(classify_validation(200, {"status": "STALE_HISTORY"}), "history_gap")

    def test_invalid_data_is_reported_as_an_issue(self):
        self.assertEqual(classify_validation(200, {"status": "INVALID_DATA"}), "issue")

    def test_http_errors_are_reported_as_issues(self):
        self.assertEqual(classify_validation(503, {"status": "NO_FRESH_QUOTE"}), "issue")

    def test_feed_wait_requires_an_accepted_real_quote(self):
        self.assertFalse(market_feed_ready(200, {"status": "waiting", "marketFeedReady": False, "freshQuoteSymbols": 0}))
        self.assertTrue(market_feed_ready(200, {"status": "ready", "marketFeedReady": True}))
        self.assertTrue(market_feed_ready(200, {"status": "ready", "freshQuoteSymbols": 1}))
        self.assertTrue(market_feed_ready(200, {"status": "connected", "marketFeedReady": True}))
        self.assertFalse(market_feed_ready(503, {"status": "ready", "marketFeedReady": True}))


    def test_market_probe_uses_deep_broker_history_for_every_subminute_interval(self):
        from pathlib import Path
        root = Path(__file__).parents[1]
        app_source = (root / "app.py").read_text(encoding="utf-8")
        audit_source = (root / "scripts" / "full_catalog_timeframe_audit.py").read_text(encoding="utf-8")
        self.assertIn('deep_short_history = seconds < 60 and request.args.get("deep") == "1"', app_source)
        self.assertIn("deep=(seconds >= 60 or deep_short_history)", app_source)
        self.assertIn('if interval in ("3s", "5s", "10s", "15s", "30s"):', audit_source)
        self.assertIn('params["deep"] = "1"', audit_source)
        self.assertIn("SHORT_INTERVAL_TIMEOUT = 55", audit_source)
        self.assertIn("SLOW_INTERVAL_TIMEOUT = 55", audit_source)
        self.assertIn('"catalog_policy": "all unique symbols returned by /api/bootstrap; no representative sampling"', audit_source)
        self.assertIn("audited_asset_count", audit_source)

    def test_live_market_probe_requires_fresh_quote_and_fresh_history(self):
        self.assertEqual(
            classify_market_probe(200, {"quoteReady": True, "historyReady": True}),
            "ready",
        )
        self.assertEqual(
            classify_market_probe(200, {"quoteReady": True, "historyReady": False}),
            "history_gap",
        )
        self.assertEqual(
            classify_market_probe(503, {"quoteReady": False}),
            "no_fresh_quote",
        )
        self.assertEqual(classify_market_probe(500, {"error": "server"}), "issue")




    def test_market_probe_api_does_not_request_history_without_a_fresh_quote(self):
        import app as app_module

        client = app_module.app.test_client()
        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD", "assetType": "FOREX"}]), \
             patch.object(app_module, "get_fresh_quote", return_value=None), \
             patch.object(app_module, "get_candles") as candles:
            response = client.get("/api/market_probe?symbol=EURUSD&interval=1m")

        self.assertEqual(response.status_code, 503)
        payload = response.get_json()
        self.assertFalse(payload["quoteReady"])
        self.assertFalse(payload["historyReady"])
        candles.assert_not_called()

    def test_market_probe_api_reports_quote_and_history_readiness_separately(self):
        import app as app_module

        client = app_module.app.test_client()
        quote = {"time": 1700000000, "ageSeconds": 1}
        closed = [{"time": 1699999000, "open": 1.1, "high": 1.2,
                   "low": 1.0, "close": 1.15, "volume": 0}]
        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD", "assetType": "FOREX"}]), \
             patch.object(app_module, "get_fresh_quote", return_value=quote), \
             patch.object(app_module, "get_candles", return_value=closed), \
             patch.object(app_module, "closed_candle_suffix", return_value=closed), \
             patch.object(app_module, "closed_candle_history_is_fresh", return_value=(False, 90)):
            response = client.get("/api/market_probe?symbol=EURUSD&interval=1m")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["quoteReady"])
        self.assertFalse(payload["historyReady"])
        self.assertEqual(payload["candleCount"], 1)
        self.assertEqual(payload["status"], "HISTORY_UNAVAILABLE")


    def test_forex_news_guard_requires_live_calendar_status(self):
        self.assertEqual(classify_news_guard(200, {"newsGuard": {"status": "CLEAR"}}, "FOREX"), "available")
        self.assertEqual(classify_news_guard(200, {"newsGuard": {"status": "BLOCKED"}}, "FOREX"), "available")
        self.assertEqual(classify_news_guard(200, {"newsGuard": {"status": "UNKNOWN"}}, "FOREX"), "issue")
        self.assertEqual(classify_news_guard(503, {}, "FOREX"), "issue")

    def test_otc_news_guard_must_be_explicitly_not_applicable(self):
        self.assertEqual(classify_news_guard(200, {"newsGuard": {"status": "NOT_APPLICABLE"}}, "OTC"), "not_applicable")
        self.assertEqual(classify_news_guard(200, {"newsGuard": {"status": "UNKNOWN"}}, "OTC"), "issue")

    def test_transient_transport_errors_are_retried(self):
        self.assertTrue(retryable_network_error(TimeoutError("read timed out")))
        self.assertTrue(retryable_network_error(ConnectionResetError("connection reset")))
        self.assertTrue(retryable_network_error(urllib.error.URLError(TimeoutError("timed out"))))
        self.assertFalse(retryable_network_error(ValueError("invalid payload")))
        self.assertFalse(retryable_network_error(urllib.error.URLError("name not known")))

    def test_only_transient_http_errors_are_retried(self):
        self.assertTrue(retryable_http_error(503, {"status": "NO_FRESH_QUOTE", "quoteReady": False}))
        self.assertFalse(retryable_http_error(503, {"status": "ERROR", "quoteReady": False}))
        self.assertFalse(retryable_http_error(503, {"status": "NO_FRESH_QUOTE", "quoteReady": True}))
        self.assertTrue(retryable_http_error(502, {"error": "bad gateway"}))
        self.assertTrue(retryable_http_error(504, {"error": "gateway timeout"}))
        self.assertTrue(retryable_http_error(400, {"error": ""}))
        self.assertFalse(retryable_http_error(400, {"error": "Unsupported timeframe"}))
        self.assertFalse(retryable_http_error(404, {"error": "Not found"}))


if __name__ == "__main__":
    unittest.main()
