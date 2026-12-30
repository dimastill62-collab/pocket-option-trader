import unittest

from scripts.live_market_audit import classify_validation


class LiveMarketAuditClassificationTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
