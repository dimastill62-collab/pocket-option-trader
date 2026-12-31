import json
import re
import unittest
from pathlib import Path

from app import TIMEFRAMES
from nova_auto_agent import TIMEFRAME_SECONDS as AGENT_TIMEFRAMES
from signal_accuracy import TIMEFRAME_SECONDS as VALIDATION_TIMEFRAMES


EXPECTED_TIMEFRAMES = {
    "3s": 3, "5s": 5, "10s": 10, "15s": 15, "30s": 30,
    "1m": 60, "2m": 120, "3m": 180, "5m": 300,
    "10m": 600, "15m": 900, "20m": 1200, "30m": 1800,
    "1h": 3600, "2h": 7200, "3h": 10800, "4h": 14400, "5h": 18000,
}


class TimeframeContractTests(unittest.TestCase):
    def test_backend_exposes_exactly_the_eighteen_supported_intervals(self):
        self.assertEqual(TIMEFRAMES, EXPECTED_TIMEFRAMES)
        self.assertEqual(len(TIMEFRAMES), 18)

    def test_signal_engine_and_validator_share_all_timeframes(self):
        self.assertEqual(AGENT_TIMEFRAMES, EXPECTED_TIMEFRAMES)
        self.assertEqual(VALIDATION_TIMEFRAMES, EXPECTED_TIMEFRAMES)

    def test_browser_and_backend_timeframes_are_identical(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        match = re.search(r"const TF_SECONDS = (\{[^;]+\});", source)
        self.assertIsNotNone(match, "Browser timeframe map is missing")
        browser_timeframes = json.loads(match.group(1))
        self.assertEqual(browser_timeframes, EXPECTED_TIMEFRAMES)

    def test_all_four_signal_modes_keep_the_documented_quality_gates(self):
        source = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        for mode, quality, factors in (
            ("scalping", 50, 20),
            ("trend", 65, 30),
            ("safe", 85, 40),
            ("sniper", 92, 40),
        ):
            self.assertIn(f"{mode}:{{quality:{quality},factors:{factors},", source)
            self.assertIn("minAdx:", source)
            self.assertIn("trendAlignment:", source)
            self.assertIn("maxExtensionAtr:", source)
        self.assertIn("if(!Number.isFinite(adx)||adx<rule.minAdx)", source)
        self.assertIn('if(rule.trendAlignment&&String(d.trendState||"").toUpperCase()!==expectedTrend)', source)
        self.assertIn("extension>rule.maxExtensionAtr", source)



if __name__ == "__main__":
    unittest.main()
