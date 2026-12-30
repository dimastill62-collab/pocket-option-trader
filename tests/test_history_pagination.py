import unittest

from pocket_option_ws import history_page_budget


class HistoryPaginationBudgetTests(unittest.TestCase):
    def test_budget_accounts_for_observed_150_row_pages(self):
        # 3,200 rows need 22 data pages plus two overlap/retry pages.
        self.assertEqual(history_page_budget(3200), 24)

    def test_large_history_budget_is_bounded(self):
        self.assertEqual(history_page_budget(12000), 82)
        self.assertEqual(history_page_budget(20000), 100)

    def test_small_history_uses_at_least_one_page(self):
        self.assertEqual(history_page_budget(1), 3)

    def test_one_second_tick_history_budget_uses_minute_bucket_pages(self):
        # 64 minute buckets need six data pages plus two overlap pages.
        self.assertEqual(history_page_budget(64, period=1), 8)

    def test_short_timeframe_coverage_scales_with_interval(self):
        self.assertEqual(history_page_budget(10, period=1), 3)   # 3-second bars
        self.assertEqual(history_page_budget(24, period=1), 4)   # 10-second bars
        self.assertEqual(history_page_budget(64, period=1), 8)   # 30-second bars

    def test_short_history_page_budget_is_bounded(self):
        self.assertEqual(history_page_budget(5000, period=1), 100)

    def test_minute_history_keeps_original_broker_page_budget(self):
        self.assertEqual(history_page_budget(3200, period=60), 24)


if __name__ == "__main__":
    unittest.main()
