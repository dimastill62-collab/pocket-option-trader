import unittest
from unittest.mock import patch

import news_guard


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

    def test_stale_payload_is_unknown(self):
        now = 2_000_000_000
        data = self.payload(now - 2000)
        with patch.object(news_guard, "_fetch_calendar", return_value=(data, now - 2000)):
            result = news_guard.get_news_status("EURUSD", "FOREX", now=now)
        self.assertEqual(result["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
