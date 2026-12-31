import unittest

from signal_outcomes import SignalOutcomeTracker


def candle(stamp, open_price, high, low, close):
    return {
        "time": stamp, "open": open_price, "high": high,
        "low": low, "close": close, "volume": 0,
    }


class SignalOutcomeTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tracker = SignalOutcomeTracker()
        self.first = candle(1000, 1.1000, 1.1100, 1.0900, 1.1050)

    def test_signal_is_pending_until_a_later_real_candle_closes(self):
        result = self.tracker.observe(
            "EURUSD", "1m", 60, "BUY", [self.first], now=1100
        )
        self.assertEqual(result["pending"], 1)
        self.assertEqual(result["resolved"], 0)
        self.assertIsNone(result["winRate"])

    def test_buy_uses_next_candle_open_and_close(self):
        second = candle(1060, 1.1050, 1.1200, 1.1000, 1.1150)
        self.tracker.observe("EURUSD", "1m", 60, "BUY", [self.first], now=1100)
        result = self.tracker.observe(
            "EURUSD", "1m", 60, "WAIT", [self.first, second], now=1200
        )
        self.assertEqual(result["wins"], 1)
        self.assertEqual(result["losses"], 0)
        self.assertEqual(result["pending"], 0)
        self.assertEqual(result["recent"][0]["entryPrice"], 1.1050)
        self.assertEqual(result["recent"][0]["exitPrice"], 1.1150)
        self.assertEqual(result["recent"][0]["status"], "WIN")

    def test_sell_direction_is_evaluated_correctly(self):
        second = candle(1060, 1.1050, 1.1200, 1.0900, 1.0950)
        self.tracker.observe("EURUSD", "1m", 60, "SELL", [self.first], now=1100)
        result = self.tracker.observe(
            "EURUSD", "1m", 60, "WAIT", [self.first, second], now=1200
        )
        self.assertEqual(result["wins"], 1)
        self.assertEqual(result["recent"][0]["direction"], "SELL")

    def test_flat_outcome_is_not_counted_as_win_or_loss(self):
        second = candle(1060, 1.1050, 1.1100, 1.1000, 1.1050)
        self.tracker.observe("EURUSD", "1m", 60, "BUY", [self.first], now=1100)
        result = self.tracker.observe(
            "EURUSD", "1m", 60, "WAIT", [self.first, second], now=1200
        )
        self.assertEqual(result["flats"], 1)
        self.assertEqual(result["directionalSample"], 0)
        self.assertIsNone(result["winRate"])

    def test_missing_contiguous_candle_is_excluded_from_accuracy(self):
        later = candle(1120, 1.1050, 1.1200, 1.0900, 1.1150)
        self.tracker.observe("EURUSD", "1m", 60, "BUY", [self.first], now=1100)
        result = self.tracker.observe(
            "EURUSD", "1m", 60, "WAIT", [self.first, later], now=1200
        )
        self.assertEqual(result["gaps"], 1)
        self.assertEqual(result["wins"], 0)
        self.assertEqual(result["losses"], 0)
        self.assertEqual(result["directionalSample"], 0)
        self.assertEqual(result["resolved"], 1)

    def test_same_signal_candle_is_not_registered_twice(self):
        self.tracker.observe("EURUSD", "1m", 60, "BUY", [self.first], now=1100)
        result = self.tracker.observe(
            "EURUSD", "1m", 60, "BUY", [self.first], now=1150
        )
        self.assertEqual(result["pending"], 1)

    def test_invalid_or_unclosed_broker_candles_are_ignored(self):
        invalid = candle(1060, 1.2, 1.1, 1.0, 1.15)
        valid_but_unclosed = candle(1120, 1.1, 1.2, 1.0, 1.15)
        result = self.tracker.observe(
            "EURUSD", "1m", 60, "BUY",
            [self.first, invalid, valid_but_unclosed], now=1150
        )
        self.assertEqual(result["pending"], 1)
        self.assertEqual(result["resolved"], 0)

    def test_statistics_are_not_published_before_minimum_sample(self):
        for index in range(self.tracker.MIN_DIRECTIONAL_SAMPLE):
            stamp = 1000 + index * 120
            first = candle(stamp, 1.1, 1.11, 1.09, 1.1)
            second = candle(stamp + 60, 1.1, 1.12, 1.1, 1.11)
            self.tracker.observe("EURUSD", "1m", 60, "BUY", [first], now=stamp + 100)
            self.tracker.observe(
                "EURUSD", "1m", 60, "WAIT", [first, second], now=stamp + 200
            )
        result = self.tracker.summary("EURUSD", "1m")
        self.assertEqual(result["directionalSample"], 30)
        self.assertTrue(result["sampleSufficient"])
        self.assertEqual(result["winRate"], 100.0)

    def test_symbol_and_timeframe_statistics_are_isolated(self):
        self.tracker.observe("EURUSD", "1m", 60, "BUY", [self.first], now=1100)
        result = self.tracker.summary("GBPUSD", "1m")
        self.assertEqual(result["pending"], 0)
        self.assertEqual(result["resolved"], 0)

    def test_pending_storage_is_bounded(self):
        for index in range(self.tracker.MAX_PENDING + 5):
            row = candle(1000 + index * 60, 1.1, 1.11, 1.09, 1.1)
            self.tracker.observe(
                "PAIR" + str(index), "1m", 60, "BUY", [row],
                now=row["time"] + 100
            )
        self.assertLessEqual(len(self.tracker._pending), self.tracker.MAX_PENDING)


    def test_outcomes_restore_from_local_snapshot(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "outcomes.json")
            tracker = SignalOutcomeTracker(file_path=path)
            tracker.observe("EURUSD", "1m", 60, "BUY", [self.first], now=1100)
            second = candle(1060, 1.1050, 1.1200, 1.1000, 1.1150)
            tracker.observe("EURUSD", "1m", 60, "WAIT", [self.first, second], now=1200)
            restored = SignalOutcomeTracker(file_path=path)
            result = restored.summary("EURUSD", "1m")
            self.assertEqual(result["wins"], 1)
            self.assertEqual(result["directionalSample"], 1)
            self.assertEqual(result["storage"], "local_ephemeral_file")

    def test_unreadable_snapshot_is_not_overwritten(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "outcomes.json")
            original = "{broken"
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(original)
            tracker = SignalOutcomeTracker(file_path=path)
            self.assertEqual(tracker.storage, "local_ephemeral_file_unreadable")
            tracker.observe("EURUSD", "1m", 60, "BUY", [self.first], now=1100)
            with open(path, encoding="utf-8") as stream:
                self.assertEqual(stream.read(), original)


if __name__ == "__main__":
    unittest.main()
