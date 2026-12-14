import unittest
from signal_accuracy import walk_forward_validate


class WalkForwardTests(unittest.TestCase):
    def make_rows(self, count=240):
        return [{"time": i, "open": float(i), "high": float(i + 1),
                 "low": float(i), "close": float(i + 1)}
                for i in range(count)]

    def test_out_of_sample_only_and_passes_consistent_signal(self):
        rows = self.make_rows()

        def signal(prefix):
            return {"signal": "BUY", "quality_score": 90}

        result = walk_forward_validate(rows, signal, min_history=120, min_trades=8)
        self.assertEqual(result["status"], "PASS")
        self.assertGreaterEqual(result["wins"], 8)
        self.assertEqual(result["losses"], 0)
        self.assertEqual(len(result["folds"]), 3)
        self.assertGreaterEqual(result["historical"]["trades"], result["sample_count"])
        self.assertEqual(result["historical"]["win_rate"], 100.0)

    def test_weak_signal_is_rejected(self):
        rows = self.make_rows()

        def signal(prefix):
            return {"signal": "SELL", "quality_score": 90}

        result = walk_forward_validate(rows, signal, min_history=120, min_trades=8)
        self.assertEqual(result["status"], "WEAK")
        self.assertEqual(result["win_rate"], 0.0)

    def test_insufficient_history_or_sample_is_not_claimed_as_valid(self):
        rows = self.make_rows(130)

        def no_signal(prefix):
            return {"signal": "WAIT", "quality_score": 0}

        result = walk_forward_validate(rows, no_signal, min_history=120)
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertIsNone(result["win_rate"])

    def test_backtest_respects_timeframe_cooldown(self):
        rows = self.make_rows()

        def signal(prefix):
            return {"signal": "BUY", "quality_score": 90}

        fast = walk_forward_validate(rows, signal, timeframe="5s")
        slow = walk_forward_validate(rows, signal, timeframe="1m")
        self.assertEqual(fast["cooldown_bars"], 13)
        self.assertEqual(slow["cooldown_bars"], 2)
        self.assertLess(fast["sample_count"], slow["sample_count"])

    def test_default_gate_requires_30_oos_trades_and_85_percent(self):
        rows = self.make_rows(240)

        def consistent_buy(prefix):
            return {"signal": "BUY", "quality_score": 90}

        one_minute = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        five_seconds = walk_forward_validate(rows, consistent_buy, timeframe="5s")
        self.assertEqual(one_minute["status"], "PASS")
        self.assertGreaterEqual(one_minute["win_rate"], 85.0)
        self.assertGreaterEqual(one_minute["wins"] + one_minute["losses"], 30)
        self.assertEqual(five_seconds["status"], "INSUFFICIENT_SAMPLE")
        self.assertLess(five_seconds["wins"] + five_seconds["losses"], 30)

    def test_walk_forward_sampling_is_bounded_and_cooldown_safe(self):
        rows = self.make_rows(1500)

        def consistent_buy(prefix):
            return {"signal": "BUY", "quality_score": 90}

        result = walk_forward_validate(rows, consistent_buy, timeframe="5s")
        self.assertLessEqual(result["validation_samples"], 60)
        self.assertGreaterEqual(result["sampling_step_bars"], result["cooldown_bars"])
        self.assertEqual(result["validation_bars"], int(len(rows) - max(119, int(len(rows) * 0.55)) - 1))

    def test_signal_function_never_receives_future_candles(self):
        rows = self.make_rows()
        seen_lengths = []

        def signal(prefix):
            seen_lengths.append(len(prefix))
            return {"signal": "BUY", "quality_score": 90}

        walk_forward_validate(rows, signal, min_history=120)
        self.assertTrue(all(length < len(rows) for length in seen_lengths))


if __name__ == "__main__":
    unittest.main()
