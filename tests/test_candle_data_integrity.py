import time
import unittest
from unittest.mock import patch

import app as app_module


class BrokerCandleIntegrityTests(unittest.TestCase):
    def setUp(self):
        app_module.CANDLE_CACHE.clear()
        app_module.SHORT_HISTORY_REQUESTS.clear()
        app_module.SHORT_HISTORY_DEEP_REQUESTS.clear()

    def test_five_second_candles_are_aggregated_from_real_broker_ticks(self):
        current_bucket = int(time.time()) // 5 * 5
        ticks = [
            (current_bucket - 15, 1.1000),
            (current_bucket - 14, 1.1004),
            (current_bucket - 10, 1.1002),
            (current_bucket - 9, 1.1008),
            (current_bucket - 5, 1.1006),
            (current_bucket - 4, 1.1003),
        ]

        class FakeClient:
            def ticks(self, symbol, limit=1000):
                return list(reversed(ticks[-limit:]))

            def ticks_for(self, symbol, limit=1000):
                return ticks[-limit:]

            def candles_for(self, symbol, period=60, limit=1000):
                return []

        with (patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]),
              patch.object(app_module, "get_client", return_value=FakeClient())):
            rows = app_module.get_candles("EURUSD", "5s", 240)

        self.assertEqual(len(rows), 3)
        self.assertEqual([row["time"] for row in rows], [
            current_bucket - 15, current_bucket - 10, current_bucket - 5
        ])
        self.assertEqual(rows[0]["open"], 1.1000)
        self.assertEqual(rows[0]["high"], 1.1004)
        self.assertEqual(rows[0]["low"], 1.1000)
        self.assertEqual(rows[0]["close"], 1.1004)
        self.assertEqual(rows[0]["volume"], 0)  # Tick count is not broker traded volume.

    def test_higher_timeframe_aggregation_rejects_incomplete_buckets_and_deduplicates(self):
        rows = []
        for stamp, close in [
            (0, 1.01), (60, 1.02), (120, 1.03), (180, 1.04), (240, 1.05),
            (300, 1.06), (360, 1.07), (480, 1.09),
        ]:
            rows.append({
                "time": stamp, "open": close - 0.005, "high": close + 0.01,
                "low": close - 0.01, "close": close, "volume": 2,
            })
        # A duplicate timestamp must not double-count volume or replace chronology.
        duplicate = dict(rows[1])
        duplicate["close"] = 1.025
        duplicate["volume"] = 99
        rows.extend([duplicate, dict(rows[3])])

        result = app_module.aggregate(rows, 300, expected_base_period=60)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["time"], 0)
        self.assertEqual(result[0]["open"], rows[0]["open"])
        self.assertEqual(result[0]["close"], rows[4]["close"])
        self.assertEqual(result[0]["volume"], 107)

    def test_missing_tick_history_does_not_fabricate_five_second_candles(self):
        class FakeClient:
            def ticks(self, symbol, limit=1000):
                return []

            def ticks_for(self, symbol, limit=1000):
                return []

            def candles(self, symbol, period=60, count=240, timeout=25, deep=False):
                return []

            def candles_for(self, symbol, period=60, limit=1000):
                now = int(time.time())
                return [
                    {"time": now - 120, "open": 1.1, "high": 1.2,
                     "low": 1.0, "close": 1.1, "volume": 0},
                    {"time": now - 60, "open": 1.1, "high": 1.2,
                     "low": 1.0, "close": 1.1, "volume": 0},
                ]

        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]), \
             patch.object(app_module, "get_client", return_value=FakeClient()):
            with self.assertRaisesRegex(RuntimeError, "достаточно данных"):
                app_module.get_candles("EURUSD", "5s", 240)


    def test_deep_short_validation_backfills_real_broker_ticks_when_window_is_too_short(self):
        now = int(time.time())
        # More than 122 raw buckets, but gaps leave a short contiguous suffix.
        initial_ticks = [
            (now - 2600 + index * 20, 1.1000 + index / 1000000)
            for index in range(130)
        ]
        historical_ticks = [
            (now - 8000 + index, 1.0900 + index / 1000000)
            for index in range(8000)
        ]
        calls = []

        class FakeClient:
            deep_loaded = False

            def ticks(self, symbol, limit=1000):
                return initial_ticks[-limit:]

            def ticks_for(self, symbol, limit=1000):
                rows = historical_ticks if self.deep_loaded else initial_ticks
                return rows[-limit:]

            def candles(self, symbol, period=60, count=240, timeout=25, deep=False):
                calls.append((period, count, timeout, deep))
                if period == 1 and deep:
                    self.deep_loaded = True
                return []

            def candles_for(self, symbol, period=60, limit=1000):
                return []

        client = FakeClient()
        with patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]):
            with patch.object(app_module, "get_client", return_value=client):
                rows = app_module.get_candles("EURUSD", "10s", 1600, deep=True)

        self.assertEqual(calls, [(1, 270, 35, True)])
        self.assertGreaterEqual(len(rows), 122)
        self.assertTrue(all(row["volume"] == 0 for row in rows))

    def test_short_history_backfill_throttle_is_independent_per_timeframe(self):
        now = int(time.time())
        initial_ticks = [
            (now - 4000 + index * 20, 1.1000 + index / 1000000)
            for index in range(130)
        ]
        # Deliberately only 15 minutes of contiguous real ticks: enough to
        # prove that both 10s and 15s requests independently attempt backfill,
        # but not enough to satisfy either 122-candle validation requirement.
        historical_ticks = [
            (now - 900 + index, 1.0900 + index / 1000000)
            for index in range(900)
        ]
        calls = []

        class FakeClient:
            deep_loaded = False

            def ticks(self, symbol, limit=1000):
                return initial_ticks[-limit:]

            def ticks_for(self, symbol, limit=1000):
                rows = historical_ticks if self.deep_loaded else initial_ticks
                return rows[-limit:]

            def candles(self, symbol, period=60, count=240, timeout=25, deep=False):
                calls.append((period, count, timeout, deep))
                if period == 1 and deep:
                    self.deep_loaded = True
                return []

            def candles_for(self, symbol, period=60, limit=1000):
                return []

        client = FakeClient()
        with (patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]),
              patch.object(app_module, "get_client", return_value=client)):
            app_module.get_candles("EURUSD", "10s", 1600, deep=True)
            app_module.get_candles("EURUSD", "15s", 1600, deep=True)

        self.assertEqual(calls, [
            (1, 270, 35, True),
            (1, 403, 35, True),
        ])

    def test_multi_page_history_is_requested_for_aggregated_validation_timeframes(self):
        frames = ("1m", "2m", "3m", "5m", "10m", "15m", "20m", "30m", "1h", "2h", "3h", "4h", "5h")
        for frame in frames:
            with self.subTest(frame=frame):
                app_module.CANDLE_CACHE.clear()
                calls = []

                class FakeClient:
                    def candles(self, symbol, period=60, count=240, timeout=25, deep=False):
                        calls.append((period, count, deep))
                        # The broker's ordinary history response is limited to
                        # 150 candles. Paginated requests return the requested
                        # real history window in this deterministic test double.
                        returned = count if deep else min(count, 150)
                        end = int(time.time()) // period * period
                        return [{
                            "time": end - (returned - index) * period,
                            "open": 1.1000, "high": 1.1010,
                            "low": 1.0990, "close": 1.1005,
                            "volume": 0,
                        } for index in range(returned)]

                with patch.object(
                    app_module, "markets", return_value=[{"symbol": "EURUSD"}]
                ), patch.object(app_module, "get_client", return_value=FakeClient()):
                    rows = app_module.get_candles("EURUSD", frame, 240)

                self.assertTrue(calls)
                self.assertTrue(calls[0][2], frame + " must request paginated history")
                seconds = app_module.TIMEFRAMES[frame]
                base_period = 300 if seconds >= 300 and seconds % 300 == 0 else 60
                expected_base_count = min(3200, max(240, 240 * (seconds // base_period) + 3))
                self.assertEqual(calls[0][1], expected_base_count, frame + " should request target bars plus aggregation boundary candles")
                self.assertGreaterEqual(len(rows), 30, frame)


    def test_native_one_minute_history_excludes_open_broker_candle(self):
        now = 10000.0
        closed_rows = [
            {"time": stamp, "open": 1.1, "high": 1.2,
             "low": 1.0, "close": 1.15, "volume": 0}
            for stamp in range(8160, 9960, 60)
        ]
        open_row = {
            "time": 9960, "open": 1.15, "high": 1.3,
            "low": 1.1, "close": 1.25, "volume": 0
        }

        class FakeClient:
            def candles(self, symbol, period=60, count=240, timeout=25, deep=False):
                return closed_rows + [open_row]

        with (patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]),
              patch.object(app_module, "get_client", return_value=FakeClient()),
              patch.object(app_module.time, "time", return_value=now)):
            rows = app_module.get_candles("EURUSD", "1m", 240)

        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[-1]["time"], 9900)
        self.assertNotIn(9960, [row["time"] for row in rows])

    def test_native_five_minute_history_excludes_open_broker_candle(self):
        now = 10000.0
        closed_rows = [
            {"time": stamp, "open": 1.1, "high": 1.2,
             "low": 1.0, "close": 1.15, "volume": 0}
            for stamp in range(600, 9900, 300)
        ]
        open_row = {
            "time": 9900, "open": 1.15, "high": 1.3,
            "low": 1.1, "close": 1.25, "volume": 0
        }

        class FakeClient:
            def candles(self, symbol, period=300, count=240, timeout=25, deep=False):
                return closed_rows + [open_row]

        with (patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]),
              patch.object(app_module, "get_client", return_value=FakeClient()),
              patch.object(app_module.time, "time", return_value=now)):
            rows = app_module.get_candles("EURUSD", "5m", 240)

        self.assertEqual(len(rows), 31)
        self.assertEqual(rows[-1]["time"], 9600)
        self.assertNotIn(9900, [row["time"] for row in rows])

    def test_one_second_candle_fallback_excludes_open_timeframe_bucket(self):
        now = 1000.0
        current_bucket = 1000
        one_second_rows = [
            {"time": stamp, "open": price, "high": price + 0.001,
             "low": price - 0.001, "close": price, "volume": 1}
            for stamp, price in [
                (995, 1.100), (996, 1.101), (997, 1.102),
                (998, 1.103), (999, 1.104), (1000, 1.200),
            ]
        ]

        class FakeClient:
            def ticks(self, symbol, limit=1000):
                return []

            def candles(self, symbol, period=60, count=240, timeout=25, deep=False):
                return []

            def ticks_for(self, symbol, limit=1000):
                return []

            def candles_for(self, symbol, period=60, limit=1000):
                return one_second_rows

        with (patch.object(app_module, "markets", return_value=[{"symbol": "EURUSD"}]),
              patch.object(app_module, "get_client", return_value=FakeClient()),
              patch.object(app_module.time, "time", return_value=now)):
            rows = app_module.get_candles("EURUSD", "5s", 240)

        self.assertEqual([row["time"] for row in rows], [995])
        self.assertEqual(rows[0]["close"], 1.104)
        self.assertNotIn(current_bucket, [row["time"] for row in rows])

    def test_all_seconds_timeframes_use_real_ticks_and_exclude_open_bucket(self):
        for seconds, interval in ((3, "3s"), (5, "5s"), (10, "10s"), (15, "15s"), (30, "30s")):
            with self.subTest(interval=interval):
                now = 1000.0
                current_bucket = int(now) // seconds * seconds
                previous_buckets = (current_bucket - 2 * seconds, current_bucket - seconds)
                ticks = []
                for bucket in previous_buckets:
                    ticks.extend([
                        (bucket + 0.5, 1.1000),
                        (bucket + 1.5, 1.1010),
                        (bucket + 1.5, 1.1005),  # Last broker update wins for duplicate timestamps.
                        (bucket + seconds - 0.5, 1.0990),
                    ])
                ticks.append((current_bucket + 1, 1.2000))  # Still-forming candle is not returned.

                rows = app_module._short_candles_from_ticks(ticks, seconds, now)

                self.assertEqual([row["time"] for row in rows], list(previous_buckets))
                self.assertEqual(rows[0]["open"], 1.1000)
                self.assertEqual(rows[0]["high"], 1.1005)
                self.assertEqual(rows[0]["low"], 1.0990)
                self.assertEqual(rows[0]["close"], 1.0990)
                self.assertTrue(all(row["volume"] == 0 for row in rows))


    def test_validation_history_budget_covers_every_supported_timeframe(self):
        from signal_accuracy import TIMEFRAME_SECONDS

        self.assertEqual(app_module.TIMEFRAMES, TIMEFRAME_SECONDS)
        self.assertEqual(len(app_module.TIMEFRAMES), 18)
        for interval in app_module.TIMEFRAMES:
            with self.subTest(interval=interval):
                requested = app_module.validation_history_limit(interval)
                self.assertGreaterEqual(requested, 123)
                self.assertLessEqual(requested, 1600)

    def test_validation_history_budget_preserves_short_frame_cooldown_depth(self):
        expected = {
            "3s": 1600,
            "5s": 1170,
            "10s": 630,
            "15s": 450,
            "30s": 270,
        }
        for interval, count in expected.items():
            with self.subTest(interval=interval):
                self.assertEqual(app_module.validation_history_limit(interval), count)


    def test_all_subminute_timeframes_use_real_ticks_and_exclude_open_bucket(self):
        frames = (3, 5, 10, 15, 30)
        for seconds in frames:
            with self.subTest(seconds=seconds):
                current_bucket = 300
                ticks = []
                for index in range(3):
                    start = current_bucket - (3 - index) * seconds
                    ticks.extend([
                        (start + 0.1, 1.1000 + index / 1000),
                        (start + min(1.5, seconds - 0.1), 1.1005 + index / 1000),
                    ])
                # This tick belongs to the currently-forming bucket and must
                # never leak into a chart candle or signal input.
                ticks.append((current_bucket + 0.1, 1.2000))

                rows = app_module._short_candles_from_ticks(
                    ticks, seconds, now=current_bucket + 0.5
                )

                self.assertEqual(len(rows), 3)
                self.assertEqual(
                    [row["time"] for row in rows],
                    [current_bucket - 3 * seconds,
                     current_bucket - 2 * seconds,
                     current_bucket - seconds],
                )
                self.assertTrue(all(row["volume"] == 0 for row in rows))
                self.assertNotIn(current_bucket, [row["time"] for row in rows])
                self.assertAlmostEqual(rows[0]["open"], 1.1000)
                self.assertAlmostEqual(rows[0]["close"], 1.1005)
                self.assertAlmostEqual(rows[0]["high"], 1.1005)
                self.assertAlmostEqual(rows[0]["low"], 1.1000)

    def test_short_tick_candles_normalize_milliseconds_and_ignore_invalid_ticks(self):
        now = 1_700_000_120.0
        rows = app_module._short_candles_from_ticks([
            (1_700_000_100_000, 1.1000),  # epoch milliseconds
            (1_700_000_101_000, 1.1005),
            (1_700_000_102_000, float("nan")),
            (1_700_000_103_000, -1.0),
            (1_700_000_999_999, 1.3000),  # implausible future timestamp
        ], 5, now=now)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["time"], 1_700_000_100)
        self.assertEqual(rows[0]["open"], 1.1000)
        self.assertEqual(rows[0]["close"], 1.1005)
        self.assertEqual(rows[0]["high"], 1.1005)
        self.assertEqual(rows[0]["low"], 1.1000)
        self.assertEqual(rows[0]["volume"], 0)


if __name__ == "__main__":
    unittest.main()
