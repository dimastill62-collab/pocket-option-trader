import unittest
from unittest.mock import patch

import news_guard
import app as app_module


class NewsGuardTests(unittest.TestCase):
    def setUp(self):
        with news_guard._LOCK:
            news_guard._CACHE.clear()

    def payload(self, now, events=None):
        return {
            "server_time": now,
            "server_time_iso": "2026-01-01T00:00:00Z",
            "generated_at": now,
            "events": events or [],
        }

    def test_forex_pair_currency_parser_and_otc_not_applicable(self):
        self.assertEqual(news_guard._pair_currencies("EURUSD"), {"EUR", "USD"})
        self.assertEqual(news_guard._pair_currencies("EURUSD_otc"), {"EUR", "USD"})
        self.assertEqual(news_guard.get_news_status("EURUSD_otc", "OTC")["status"], "NOT_APPLICABLE")

    def test_high_impact_event_blocks_inside_five_minute_window(self):
        now = 2_000_000_000
        data = self.payload(now, [{
            "ts": now + 120, "currency": "USD", "impact": "high",
            "title": "Rate decision", "status": "scheduled", "confidence": "official",
        }])
        with patch.object(news_guard, "_fetch_calendar", return_value=(data, now)), \
             patch.object(news_guard.time, "monotonic", return_value=100):
            result = news_guard.get_news_status("EURUSD", "FOREX", now=now)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("Rate decision", result["reason"])

    def test_fresh_calendar_without_nearby_high_impact_event_is_clear(self):
        now = 2_000_000_000
        data = self.payload(now, [{
            "ts": now + 900, "currency": "USD", "impact": "high", "title": "Later",
        }])
        with patch.object(news_guard, "_fetch_calendar", return_value=(data, now)), \
             patch.object(news_guard.time, "monotonic", return_value=100):
            result = news_guard.get_news_status("EURUSD", "FOREX", now=now)
        self.assertEqual(result["status"], "CLEAR")

    def test_provider_failure_is_unknown_and_blocks_directional_signal(self):
        with patch.object(news_guard, "_fetch_calendar", side_effect=TimeoutError()):
            result = news_guard.apply_news_guard({"signal": "BUY", "reasons": []}, "EURUSD", "FOREX")
        self.assertEqual(result["signal"], "WAIT")
        self.assertEqual(result["newsGuard"]["status"], "UNKNOWN")
        self.assertIn("News Guard", result["reasons"][-1])

    def test_low_impact_and_other_currency_events_do_not_block(self):
        now = 2_000_000_000
        data = self.payload(now, [
            {"ts": now, "currency": "USD", "impact": "low", "title": "Low"},
            {"ts": now, "currency": "JPY", "impact": "high", "title": "Other pair"},
        ])
        with patch.object(news_guard, "_fetch_calendar", return_value=(data, now)), \
             patch.object(news_guard.time, "monotonic", return_value=100):
            result = news_guard.get_news_status("EURUSD", "FOREX", now=now)
        self.assertEqual(result["status"], "CLEAR")


    def test_malformed_high_impact_event_time_is_unknown_not_clear(self):
        now = 2_000_000_000
        data = self.payload(now, [{
            "ts": "not-a-timestamp", "currency": "USD", "impact": "high",
            "title": "Malformed provider event", "status": "scheduled",
        }])
        with patch.object(news_guard, "_fetch_calendar", return_value=(data, now)), \
             patch.object(news_guard.time, "monotonic", return_value=100):
            result = news_guard.get_news_status("EURUSD", "FOREX", now=now)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIn("некорректное время", result["reason"])

    def test_stale_payload_is_unknown(self):
        now = 2_000_000_000
        data = self.payload(now - 2000)
        with patch.object(news_guard, "_fetch_calendar", return_value=(data, now - 2000)):
            result = news_guard.get_news_status("EURUSD", "FOREX", now=now)
        self.assertEqual(result["status"], "UNKNOWN")


    def test_mtf_guard_blocks_each_directional_timeframe_result(self):
        now = 2_000_000_000
        rows = [
            {"time": now - 60 * (50 - index), "open": 1.1, "high": 1.2,
             "low": 1.0, "close": 1.15, "volume": 0}
            for index in range(50)
        ]

        def blocked(signal, symbol, asset_type):
            result = dict(signal)
            result["signal"] = "WAIT"
            result["newsGuard"] = {"status": "BLOCKED", "reason": "High impact event"}
            return result

        with (
            patch.object(app_module, "_LAST_DISK_GUARD_RUN", now),
            patch.object(app_module.time, "time", return_value=now),
            patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD", "assetType": "FOREX"}]),
            patch.object(app_module, "get_fresh_quote", return_value={"time": now, "ageSeconds": 0}),
            patch.object(app_module, "get_candles", return_value=rows),
            patch.object(app_module, "closed_candle_suffix", return_value=rows),
            patch.object(app_module, "analyze_rows", return_value={"signal": "BUY", "strength": 90, "historyReady": True}),
            patch.object(app_module, "apply_news_guard", side_effect=blocked),
        ):
            response = app_module.app.test_client().get("/api/mtf?symbol=EURUSD&timeframes=1m")

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["signal"], "WAIT")
        self.assertEqual(data["results"][0]["signal"], "WAIT")
        self.assertEqual(data["buyCount"], 0)
        self.assertEqual(data["waitCount"], 1)
        self.assertEqual(data["newsGuard"]["status"], "BLOCKED")


    def test_mtf_does_not_mark_malformed_candle_history_ready(self):
        now = 2_000_000_000
        rows = [
            {"time": now - 60 * (50 - index), "open": 1.1, "high": 1.2,
             "low": 1.0, "close": 1.15, "volume": 0}
            for index in range(50)
        ]
        with (
            patch.object(app_module, "_LAST_DISK_GUARD_RUN", now),
            patch.object(app_module.time, "time", return_value=now),
            patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD", "assetType": "FOREX"}]),
            patch.object(app_module, "get_fresh_quote", return_value={"time": now, "ageSeconds": 0}),
            patch.object(app_module, "get_candles", return_value=rows),
            patch.object(app_module, "closed_candle_suffix", return_value=rows),
            patch.object(app_module, "analyze_rows", return_value={
                "signal": "WAIT", "strength": 0, "historyReady": False,
                "reasons": ["Обнаружена некорректная свеча; сигнал заблокирован."]
            }),
            patch.object(app_module, "apply_news_guard", side_effect=lambda signal, symbol, asset_type: signal),
        ):
            response = app_module.app.test_client().get("/api/mtf?symbol=EURUSD&timeframes=1m")

        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertFalse(data["complete"])
        self.assertEqual(data["readyCount"], 0)
        self.assertEqual(data["signal"], "WAIT")
        self.assertEqual(data["results"][0]["status"], "invalid_history")
        self.assertIn("некорректная свеча", data["results"][0]["error"].lower())

    def test_news_guard_status_endpoint_returns_derived_status_only(self):
        with patch.object(app_module, "get_news_status", return_value={
            "status": "CLEAR", "reason": "No nearby high-impact events",
            "source": news_guard.SOURCE_URL,
        }), patch.object(app_module, "markets", return_value=[
            {"symbol": "EURUSD", "assetType": "FOREX"}
        ]):
            response = app_module.app.test_client().get("/api/news_guard?symbol=EURUSD")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["newsGuard"]["status"], "CLEAR")
        self.assertFalse(data["rawEventsExposed"])
        self.assertNotIn("events", data)

    def test_news_guard_status_endpoint_rejects_unknown_market(self):
        with patch.object(app_module, "markets", return_value=[]):
            response = app_module.app.test_client().get("/api/news_guard?symbol=UNKNOWN")
        self.assertEqual(response.status_code, 400)


class QuoteFreshnessGuardTests(unittest.TestCase):
    class FakeClient:
        def __init__(self, quote):
            self.quote = quote
            self.refreshes = 0

        def latest_tick(self, symbol, max_age=30):
            return dict(self.quote) if self.quote is not None else None

        def ticks(self, symbol, limit=1):
            self.refreshes += 1
            return []

    def test_server_boundary_accepts_only_fresh_finite_positive_quotes(self):
        now = 2_000_000_000
        cases = [
            ({"time": now - 3, "price": 1.1}, True),
            ({"time": now + 3, "price": 1.1}, False),
            ({"time": now - 31, "price": 1.1}, False),
            ({"time": now, "price": float("nan")}, False),
            ({"time": now, "price": -1}, False),
            ({"time": float("inf"), "price": 1.1}, False),
        ]
        for quote, expected in cases:
            with self.subTest(quote=quote):
                client = self.FakeClient(quote)
                with (patch.object(app_module, "get_client", return_value=client),
                     patch.object(app_module.time, "time", return_value=now)):
                    result = app_module.get_fresh_quote("EURUSD", max_age=30)
                self.assertEqual(result is not None, expected)
                if expected:
                    self.assertEqual(result["ageSeconds"], 3.0)
                    self.assertFalse(result["stale"])

    def test_invalid_first_quote_is_refreshed_but_never_returned(self):
        now = 2_000_000_000
        client = self.FakeClient({"time": now + 10, "price": 1.1})
        with (patch.object(app_module, "get_client", return_value=client),
             patch.object(app_module.time, "time", return_value=now)):
            result = app_module.get_fresh_quote("EURUSD", max_age=30)
        self.assertIsNone(result)
        self.assertEqual(client.refreshes, 1)


if __name__ == "__main__":
    unittest.main()
