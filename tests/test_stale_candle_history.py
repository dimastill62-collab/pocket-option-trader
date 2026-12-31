import time
import unittest
from unittest.mock import patch

import app as app_module


class StaleCandleHistoryTests(unittest.TestCase):
    def make_stale_rows(self, count=80):
        start = 1_700_000_000
        return [{
            "time": start + index * 60,
            "open": 1.1, "high": 1.11, "low": 1.09,
            "close": 1.105, "volume": 0,
        } for index in range(count)]

    def fresh_quote(self):
        return {"time": time.time() - 0.5, "price": 1.105, "ageSeconds": 0.5}

    def market(self):
        return [{"symbol": "EURUSD", "name": "EUR/USD", "assetType": "FOREX"}]

    def test_analyze_returns_wait_for_stale_candles_even_with_fresh_tick(self):
        with patch.object(app_module, "markets", return_value=self.market()), patch.object(
            app_module, "get_fresh_quote", return_value=self.fresh_quote()
        ), patch.object(app_module, "get_candles", return_value=self.make_stale_rows()), patch.object(
            app_module, "analyze_rows"
        ) as analyze:
            response = app_module.app.test_client().get(
                "/api/analyze?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["signal"], "WAIT")
        self.assertFalse(data["historyReady"])
        self.assertIn("устарела", data["reasons"][0])
        analyze.assert_not_called()

    def test_mtf_does_not_promote_stale_timeframes(self):
        with patch.object(app_module, "markets", return_value=self.market()), patch.object(
            app_module, "get_fresh_quote", return_value=self.fresh_quote()
        ), patch.object(app_module, "get_candles", return_value=self.make_stale_rows()), patch.object(
            app_module, "analyze_rows"
        ) as analyze:
            response = app_module.app.test_client().get(
                "/api/mtf?symbol=EURUSD&timeframes=1m,5m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["signal"], "WAIT")
        self.assertEqual(data["readyCount"], 0)
        analyze.assert_not_called()

    def test_scanner_reports_wait_for_stale_candle_history_when_price_is_fresh(self):
        with patch.object(app_module, "markets", return_value=self.market()), patch.object(
            app_module, "get_fresh_quote", return_value=self.fresh_quote()
        ), patch.object(app_module, "get_candles", return_value=self.make_stale_rows()):
            response = app_module.app.test_client().get(
                "/api/scan?interval=1m&offset=0&limit=1"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["signals"], 0)
        self.assertEqual(data["wait"], 1)
        self.assertEqual(data["no_data"], 0)
        self.assertEqual(data["results"][0]["signal"], "WAIT")
        self.assertEqual(data["results"][0]["quote_status"], "LIVE")
        self.assertIn("устарела", data["results"][0]["reasons"][0])

    def test_contiguous_suffix_drops_old_history_before_latest_gap(self):
        rows = self.make_stale_rows(100)
        for row in rows[60:]:
            row["time"] += 60
        suffix = app_module.contiguous_candle_suffix(rows, 60)
        self.assertEqual(len(suffix), 40)
        self.assertEqual(suffix[0]["time"], rows[60]["time"])
        self.assertTrue(all(
            b["time"] - a["time"] == 60 for a, b in zip(suffix, suffix[1:])
        ))

    def test_analyze_endpoint_waits_for_fifty_contiguous_candles(self):
        rows = self.make_stale_rows(100)
        now = time.time()
        shift = int(now - (rows[-1]["time"] + 60))
        for row in rows:
            row["time"] += shift
        for row in rows[60:]:
            row["time"] += 60
        with patch.object(app_module, "markets", return_value=self.market()), patch.object(
            app_module, "get_fresh_quote", return_value=self.fresh_quote()
        ), patch.object(app_module, "get_candles", return_value=rows), patch.object(
            app_module, "analyze_rows"
        ) as analyze:
            response = app_module.app.test_client().get(
                "/api/analyze?symbol=EURUSD&interval=1m"
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["signal"], "WAIT")
        self.assertIn("/50", data["reasons"][0])
        self.assertLess(int(data["reasons"][0].split(": ")[-1].split("/")[0]), 50)
        analyze.assert_not_called()

    def test_history_freshness_uses_timeframe_specific_tolerance(self):
        rows = self.make_stale_rows()
        now = rows[-1]["time"] + 60 + 20
        fresh, age = app_module.closed_candle_history_is_fresh(rows, 60, now=now)
        self.assertTrue(fresh)
        self.assertEqual(age, 20)
        stale, _ = app_module.closed_candle_history_is_fresh(rows, 5, now=now)
        self.assertFalse(stale)


if __name__ == "__main__":
    unittest.main()
