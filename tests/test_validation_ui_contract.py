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

    def test_news_guard_blocks_every_client_entry_path(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('function newsAllowsSignal(d)', source)
        self.assertIn('!newsAllowsSignal(d)', source)
        self.assertIn('fresh&&newsAllowsSignal(d)', source)
        self.assertIn('NEWS GUARD не разрешил сигнал', source)

    def test_news_guard_only_allows_clear_or_not_applicable_status(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('["CLEAR","NOT_APPLICABLE"].includes', source)
        self.assertIn('newsGuard?.status||"UNKNOWN"', source)


    def test_validation_ui_keeps_all_four_analysis_modes(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        for mode in ("scalping", "trend", "safe", "sniper"):
            self.assertIn(mode, source)


    def test_video_inspired_workspace_controls_are_wired(self):
        html = (Path(__file__).parents[1] / "templates" / "index.html").read_text(encoding="utf-8")
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        for element_id in ("visionChatForm", "visionChatInput", "visionChatLog", "assistantBotOutput"):
            self.assertIn(f'id="{element_id}"', html)
        self.assertIn('document.querySelectorAll(".assistant-bot[data-bot]")', source)
        self.assertIn('$("visionChatForm")?.addEventListener("submit"', source)
        self.assertIn("function answerVisionQuestion(question)", source)

    def test_expiry_buttons_match_the_supported_expiry_select_options(self):
        html = (Path(__file__).parents[1] / "templates" / "index.html").read_text(encoding="utf-8")
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        expiry_labels = (
            "3 секунды", "5 секунд", "10 секунд", "15 секунд", "30 секунд",
            "1 минута", "3 минуты", "5 минут", "30 минут", "1 час", "4 часа",
        )
        for label in expiry_labels:
            self.assertIn(f'data-expiry="{label}"', html)
            self.assertIn(f">{label}</option>", html)
        self.assertIn("function syncExpiryButtons()", source)
        self.assertIn("button.disabled=!option", source)
        self.assertIn('select.dispatchEvent(new Event("change",{bubbles:true}))', source)

    def test_reference_indicator_controls_have_chart_or_metric_actions(self):
        html = (Path(__file__).parents[1] / "templates" / "index.html").read_text(encoding="utf-8")
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        for indicator in ("sma20", "ema50", "volume", "rsi", "macd", "band", "adx", "cci"):
            self.assertIn(f'data-indicator="{indicator}"', html)
        self.assertIn('document.querySelectorAll(".reference-indicators button[data-indicator]")', source)
        self.assertIn('chartControl.click()', source)
        self.assertIn('tile.hidden=visible', source)



if __name__ == "__main__":
    unittest.main()
