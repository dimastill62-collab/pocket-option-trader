import unittest
from unittest.mock import patch
from datetime import datetime, timezone

import app


def sample_candles(count=180):
    rows = []
    base = 1.08
    for i in range(count):
        close = base + i * 0.0001 + ((i % 7) - 3) * 0.00002
        open_price = close - (0.00004 if i % 2 else -0.00003)
        rows.append({
            "time": datetime.fromtimestamp(1_700_000_000 + i * 60, timezone.utc).isoformat(),
            "open": open_price,
            "high": max(open_price, close) + 0.00005,
            "low": min(open_price, close) - 0.00005,
            "close": close,
            "volume": 1.0,
        })
    return rows


class HealthAndAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()

    def test_health_is_local_and_does_not_require_feed(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "ok")

    def test_indicator_rows_produce_finite_values_after_warmup(self):
        result = app.indicator_rows(sample_candles())
        self.assertGreater(len(result), 50)
        latest = result[-1]
        for key in ("ema9", "ema21", "ema50", "rsi", "macd", "macd_signal", "atr", "adx"):
            self.assertTrue(isinstance(latest[key], (int, float)), key)
            self.assertTrue(abs(latest[key]) < float("inf"), key)

    def test_signal_has_explanation_and_valid_direction(self):
        rows = app.indicator_rows(sample_candles())
        signal = app.signal_for(rows, len(rows) - 1)
        self.assertIn(signal["signal"], ("BUY", "SELL", "HOLD"))
        self.assertTrue(signal["reasons"])
        self.assertIn("confidence", signal)

    def test_otc_catalog_rejects_other_brokers_and_non_otc_symbols(self):
        payload = {
            "symbols": [
                {"broker": "Pocket Option", "symbol": "po.EURUSD_otc", "name": "EUR/USD OTC"},
                {"broker": "Quotex", "symbol": "po.GBPUSD_otc", "name": "Wrong broker"},
                {"broker": "Pocket Option", "symbol": "EURUSD_otc", "name": "Wrong namespace"},
                {"broker": "Pocket Option", "symbol": "po.EURUSD", "name": "Regular market"},
            ]
        }
        with patch.object(app, "_otcfeed_get", return_value=payload):
            with app.PO_CACHE_LOCK:
                app.PO_MARKETS_CACHE.update({"expires": 0, "symbols": []})
            symbols = app.otc_markets(force=True)
        self.assertEqual([item["symbol"] for item in symbols], ["po.EURUSD_otc"])

    def test_seconds_are_not_misrouted_to_archived_candle_endpoint(self):
        response = self.client.get("/api/analyze?symbol=po.EURUSD_otc&interval=3s")
        self.assertEqual(response.status_code, 400)
        self.assertIn("секундные", response.get_json()["error"].lower())


if __name__ == "__main__":
    unittest.main()
