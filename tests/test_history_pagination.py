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


if __name__ == "__main__":
    unittest.main()
