import math
import unittest

from app import ANALYSIS_MODE_RULES, apply_analysis_mode


class AnalysisModeGateTests(unittest.TestCase):
    def test_mode_thresholds_are_strict_and_distinct(self):
        self.assertEqual(
            ANALYSIS_MODE_RULES,
            {
                "scalping": {"quality": 50, "factors": 20},
                "trend": {"quality": 65, "factors": 30},
                "safe": {"quality": 85, "factors": 40},
                "sniper": {"quality": 92, "factors": 40},
            },
        )

    def test_non_finite_quality_fails_closed_instead_of_raising(self):
        for quality in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(quality=quality):
                result = apply_analysis_mode(
                    {"signal": "BUY", "quality_score": quality, "available_factors": 50},
                    "scalping",
                )
                self.assertEqual(result["signal"], "WAIT")
                self.assertIsNotNone(result["mode_guard_reason"])

    def test_malformed_factor_count_fails_closed_instead_of_raising(self):
        for factors in ("bad", None, float("nan"), float("inf"), -1, 20.5, 51):
            with self.subTest(factors=factors):
                result = apply_analysis_mode(
                    {"signal": "SELL", "quality_score": 99, "available_factors": factors},
                    "scalping",
                )
                self.assertEqual(result["signal"], "WAIT")
                self.assertIsNotNone(result["mode_guard_reason"])

    def test_fractional_and_out_of_range_quality_fail_closed(self):
        for quality in (49.5, 100.1, -1):
            with self.subTest(quality=quality):
                result = apply_analysis_mode(
                    {"signal": "BUY", "quality_score": quality, "available_factors": 50},
                    "scalping",
                )
                self.assertEqual(result["signal"], "WAIT")
                self.assertIsNotNone(result["mode_guard_reason"])

    def test_valid_signal_keeps_direction_when_mode_gate_passes(self):
        result = apply_analysis_mode(
            {"signal": "BUY", "quality_score": 95, "available_factors": 50},
            "sniper",
        )
        self.assertEqual(result["signal"], "BUY")
        self.assertIsNone(result["mode_guard_reason"])


if __name__ == "__main__":
    unittest.main()
