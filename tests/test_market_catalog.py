import unittest
from unittest.mock import patch

import app as app_module


class MarketCatalogTests(unittest.TestCase):
    def test_preserves_pocket_option_otc_symbol_case(self):
        rows = app_module.normalize_assets([
            {"asset": "EURUSD_otc", "name": "EUR/USD OTC", "isEnabled": True},
            {"asset": "EURUSD", "name": "EUR/USD", "isEnabled": True},
            {"asset": "AAPL", "name": "Apple", "isEnabled": True},
        ])
        by_symbol = {row["symbol"]: row for row in rows}
        self.assertIn("EURUSD_otc", by_symbol)
        self.assertEqual(by_symbol["EURUSD_otc"]["assetType"], "OTC")
        self.assertIn("EURUSD", by_symbol)
        self.assertEqual(by_symbol["EURUSD"]["assetType"], "FOREX")
        self.assertIn("AAPL", by_symbol)
        self.assertEqual(by_symbol["AAPL"]["assetType"], "STOCKS")

    def test_otc_catalog_survives_tradingview_outage(self):
        broker = type("Broker", (), {
            "active_assets": lambda self: [
                {"asset": "EURUSD_otc", "name": "EUR/USD OTC", "isEnabled": True}
            ]
        })()
        with patch.object(app_module, "get_client", return_value=broker), \
             patch.object(app_module, "tradingview_forex_catalog",
                          side_effect=RuntimeError("TradingView unavailable")):
            with app_module.MARKETS_LOCK:
                app_module.MARKETS_CACHE.update({"until": 0, "items": []})
            rows = app_module.markets(force=True)
        self.assertEqual([row["symbol"] for row in rows], ["EURUSD_otc"])
        self.assertEqual(rows[0]["assetType"], "OTC")
        self.assertEqual(rows[0]["quoteSource"], "Pocket Option")


    def test_scan_category_filter_uses_normalized_market_types(self):
        items = [
            {"symbol": "EURUSD", "name": "EUR/USD", "assetType": "FOREX"},
            {"symbol": "EURUSD_otc", "name": "EUR/USD OTC", "assetType": "OTC"},
            {"symbol": "BTCUSD", "name": "Bitcoin", "assetType": "CRYPTO"},
        ]
        client = app_module.app.test_client()

        with patch.object(app_module, "markets", return_value=items):
            forex = client.get("/api/scan?category=FOREX&offset=100")
            otc = client.get("/api/scan?category=OTC&offset=100")
            crypto = client.get("/api/scan?category=CRYPTO&offset=100")

        self.assertEqual(forex.status_code, 200)
        self.assertEqual(otc.status_code, 200)
        self.assertEqual(crypto.status_code, 200)
        self.assertEqual(forex.get_json()["total"], 1)
        self.assertEqual(otc.get_json()["total"], 1)
        self.assertEqual(crypto.get_json()["total"], 1)

    def test_name_marked_otc_is_not_misclassified_as_forex(self):
        rows = app_module.normalize_assets([
            {"symbol": "GBPJPY", "name": "GBP/JPY OTC"},
            {"symbol": "GBPJPY", "name": "GBP/JPY"},
        ])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["assetType"], "OTC")


if __name__ == "__main__":
    unittest.main()
