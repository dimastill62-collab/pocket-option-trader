import time
import unittest

import app as nova_app


class ScannerDeepHistoryFallbackTests(unittest.TestCase):
    def test_scan_retries_with_deep_broker_history_when_recent_window_is_short(self):
        now = int(time.time())
        rows = [
            {
                "time": now - 15 * 140 + index * 15,
                "open": 1.0 + index * 0.0001,
                "high": 1.001 + index * 0.0001,
                "low": 0.999 + index * 0.0001,
                "close": 1.0005 + index * 0.0001,
                "volume": 0,
            }
            for index in range(140)
        ]
        calls = []
        original_markets = nova_app.markets
        original_get_candles = nova_app.get_candles
        original_analyze_rows = nova_app.analyze_rows

        def fake_get_candles(symbol, interval, count, deep=False):
            calls.append(bool(deep))
            return rows if deep else rows[-90:]

        def fake_analyze_rows(candles):
            return {
                "signal": "WAIT",
                "strength": 0,
                "score": 0,
                "price": candles[-1]["close"],
                "buy_votes": 0,
                "sell_votes": 0,
                "indicator_count": 50,
                "available_factors": 40,
                "neutral_votes": 40,
                "unavailable_factors": 10,
                "factors": [],
                "candleTime": candles[-1]["time"],
                "reasons": ["Тест: недостаточно голосов для входа."],
            }

        try:
            nova_app.markets = lambda: [{
                "symbol": "EURUSD_otc",
                "name": "EUR/USD OTC",
                "assetType": "OTC",
                "payout": 90,
            }]
            nova_app.get_candles = fake_get_candles
            nova_app.analyze_rows = fake_analyze_rows
            response = nova_app.app.test_client().get(
                "/api/scan?interval=15s&offset=0&limit=1"
            )
        finally:
            nova_app.markets = original_markets
            nova_app.get_candles = original_get_candles
            nova_app.analyze_rows = original_analyze_rows

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(calls, [False, True])
        self.assertEqual(payload["scanned"], 1)
        self.assertEqual(payload["no_data"], 0)
        self.assertEqual(payload["wait"], 1)
        self.assertEqual(payload["results"][0]["candles"], 140)


    def test_scan_retries_deep_history_when_shallow_request_raises(self):
        now = int(time.time())
        rows = [
            {
                "time": now - 15 * 140 + index * 15,
                "open": 1.0 + index * 0.0001,
                "high": 1.001 + index * 0.0001,
                "low": 0.999 + index * 0.0001,
                "close": 1.0005 + index * 0.0001,
                "volume": 0,
            }
            for index in range(140)
        ]
        calls = []
        original_markets = nova_app.markets
        original_get_candles = nova_app.get_candles
        original_analyze_rows = nova_app.analyze_rows

        def fake_get_candles(symbol, interval, count, deep=False):
            calls.append(bool(deep))
            if not deep:
                raise RuntimeError("short history timeout")
            return rows

        def fake_analyze_rows(candles):
            return {
                "signal": "WAIT", "strength": 0, "score": 0,
                "price": candles[-1]["close"], "buy_votes": 0, "sell_votes": 0,
                "indicator_count": 50, "available_factors": 40,
                "neutral_votes": 40, "unavailable_factors": 10,
                "factors": [], "candleTime": candles[-1]["time"],
                "reasons": ["Тест: недостаточно голосов для входа."],
            }

        try:
            nova_app.markets = lambda: [{
                "symbol": "EURUSD_otc", "name": "EUR/USD OTC",
                "assetType": "OTC", "payout": 90,
            }]
            nova_app.get_candles = fake_get_candles
            nova_app.analyze_rows = fake_analyze_rows
            response = nova_app.app.test_client().get(
                "/api/scan?interval=15s&offset=0&limit=1"
            )
        finally:
            nova_app.markets = original_markets
            nova_app.get_candles = original_get_candles
            nova_app.analyze_rows = original_analyze_rows

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(calls, [False, True])
        self.assertEqual(payload["scanned"], 1)
        self.assertEqual(payload["no_data"], 0)
        self.assertEqual(payload["wait"], 1)
        self.assertEqual(payload["results"][0]["candles"], 140)


if __name__ == "__main__":
    unittest.main()
