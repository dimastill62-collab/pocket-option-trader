from pathlib import Path
import unittest


class ValidationUiContractTests(unittest.TestCase):
    def test_validation_ui_displays_broker_payout_economics(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("item.payout_percent", source)
        self.assertIn("item.breakeven_win_rate", source)
        self.assertIn("item.expected_return_per_resolved_trade_pct", source)
        self.assertIn("Выплата брокера недоступна", source)
        self.assertIn("ожидание/исход", source)


    def test_live_signal_is_blocked_when_broker_quote_ages_past_thirty_seconds(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function updateQuoteFreshness()", source)
        self.assertIn("age>30", source)
        self.assertIn("Сигнал заблокирован — WAIT.", source)
        self.assertIn("STALE · WAIT", source)
        self.assertIn("updateQuoteFreshness();updateSniperEntryTimer();", source)

    def test_validation_ui_keeps_all_four_analysis_modes(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        for mode in ("scalping", "trend", "safe", "sniper"):
            self.assertIn(mode, source)


if __name__ == "__main__":
    unittest.main()
