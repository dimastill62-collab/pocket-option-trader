import unittest

from scripts.full_catalog_timeframe_audit import deduplicate_catalog_assets


class FullCatalogAuditScopeTests(unittest.TestCase):
    def test_keeps_every_unique_catalogue_asset_in_source_order(self):
        symbols = [
            {"symbol": "EURUSD", "assetType": "FOREX"},
            {"symbol": "EURUSD_otc", "assetType": "OTC"},
            {"symbol": "GBPUSD", "assetType": "FOREX"},
            {"symbol": "EURUSD", "assetType": "FOREX"},
            {"symbol": "", "assetType": "OTC"},
            None,
        ]
        self.assertEqual(
            [item["symbol"] for item in deduplicate_catalog_assets(symbols)],
            ["EURUSD", "EURUSD_otc", "GBPUSD"],
        )

    def test_empty_catalogue_returns_empty_list(self):
        self.assertEqual(deduplicate_catalog_assets([]), [])


if __name__ == "__main__":
    unittest.main()
