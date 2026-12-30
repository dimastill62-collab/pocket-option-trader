import unittest
from unittest.mock import patch

from pocket_option_ws import PocketOptionWebSocketClient


class CandleHistoryPaginationTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def make_page(end_time, period):
        return [
            {
                "time": end_time - index * period,
                "open": 1.0,
                "high": 1.1,
                "low": 0.9,
                "close": 1.0,
                "volume": 0.0,
            }
            for index in range(149, -1, -1)
        ]

    async def test_deep_history_walks_back_and_returns_latest_requested_rows(self):
        client = object.__new__(PocketOptionWebSocketClient)
        client.is_connected = lambda: True
        anchors = []

        async def fake_page(asset, period, end_time, offset_seconds, timeout):
            anchors.append((end_time, offset_seconds))
            return self.make_page(end_time, period)

        client._request_history_page = fake_page
        with patch("pocket_option_ws.time.time", return_value=100000):
            rows = await client._candles_paginated("EURUSD", 15, 350, 120)

        first_end = (100000 // 15) * 15
        expected_span = 15 * 200
        self.assertEqual(len(anchors), 3)
        self.assertEqual(anchors[0], (first_end, expected_span))
        self.assertEqual(anchors[1][0], first_end - 148 * 15)
        self.assertEqual(anchors[2][0], first_end - 296 * 15)
        self.assertEqual(len(rows), 350)
        stamps = [row["time"] for row in rows]
        self.assertEqual(stamps, sorted(set(stamps)))
        self.assertTrue(all(b - a == 15 for a, b in zip(stamps, stamps[1:])))
        self.assertEqual(stamps[-1], first_end)


    async def test_small_deep_history_uses_pagination(self):
        client = object.__new__(PocketOptionWebSocketClient)
        client.is_connected = lambda: True
        client.normalize_symbol = lambda symbol: symbol
        called = []

        async def fake_paginated(asset, period, count, timeout):
            called.append((asset, period, count))
            return [{"time": 1}]

        client._candles_paginated = fake_paginated
        rows = await client._candles("EURUSD", 1, 24, 35, deep=True)

        self.assertEqual(rows, [{"time": 1}])
        self.assertEqual(called, [("EURUSD", 1, 24)])

    async def test_unindexed_fast_history_does_not_resolve_request_waiter(self):
        import asyncio
        import threading

        client = object.__new__(PocketOptionWebSocketClient)
        client.history = {}
        client.history_waiters = {}
        client.lock = threading.RLock()
        waiter = asyncio.get_running_loop().create_future()
        client.history_waiters[7] = (("EURUSD", 1), waiter, 1798654374)

        # The broker emits this live fast update without an index before the
        # indexed response to loadHistoryPeriod arrives. It must not satisfy
        # the historical page request.
        client._store_history({
            "asset": "EURUSD",
            "period": 1,
            "history": [[1798654300, 1.0, 1.1, 0.9, 1.05]],
        })

        self.assertFalse(waiter.done())

    async def test_indexed_fast_history_uses_requested_time_to_infer_utc_plus_two(self):
        import asyncio
        import threading

        client = object.__new__(PocketOptionWebSocketClient)
        client.history = {}
        client.history_waiters = {}
        client._ticks = {}
        client.lock = threading.RLock()
        expected_end = 1798654374
        waiter = asyncio.get_running_loop().create_future()
        client.history_waiters[148] = (("EURUSD", 1), waiter, expected_end)

        # This page is encoded two hours behind the requested UTC anchor.
        client._store_history({
            "asset": "EURUSD",
            "index": 148,
            "period": 1,
            "data": [[expected_end - 7200, 1.0], [expected_end - 7200 + 1, 1.05]],
        })

        self.assertTrue(waiter.done())
        self.assertEqual(waiter.result()[-1]["time"], expected_end // 60 * 60)
        self.assertEqual(client._history_time_offsets["EURUSD"], 7200.0)

    async def test_history_parser_merges_large_history_and_short_candles_arrays(self):
        import threading

        client = object.__new__(PocketOptionWebSocketClient)
        client.history = {}
        client.history_waiters = {}
        client.lock = threading.RLock()

        def candle(stamp):
            return {
                "time": stamp, "open": 1.0, "high": 1.1,
                "low": 0.9, "close": 1.0, "volume": 0.0,
            }

        large_history = [candle(stamp) for stamp in range(1000, 1130)]
        short_candles = [candle(stamp) for stamp in range(1127, 1130)]
        client._store_history({
            "asset": "EURUSD_otc",
            "period": 60,
            "history": large_history,
            "candles": short_candles,
        })

        rows = client.history[("EURUSD_otc", 60)]
        self.assertEqual(len(rows), 130)
        self.assertEqual(rows[0]["time"], 1000)
        self.assertEqual(rows[-1]["time"], 1129)
        self.assertEqual([row["time"] for row in rows], sorted({row["time"] for row in rows}))

    async def test_period_one_tick_history_overlaps_oldest_minute_candle(self):
        client = object.__new__(PocketOptionWebSocketClient)
        client.is_connected = lambda: True
        anchors = []

        async def minute_page(asset, period, end_time, offset_seconds, timeout):
            anchors.append((end_time, offset_seconds))
            page_end = (end_time // 60) * 60
            current_rows = [
                {
                    "time": page_end - index * 60,
                    "open": 1.0, "high": 1.1, "low": 0.9,
                    "close": 1.0, "volume": 0.0,
                }
                for index in range(14, -1, -1)
            ]
            # Simulate the merged broker cache returning much older rows too.
            stale_cached_rows = [
                {
                    "time": page_end - 7200 - index * 60,
                    "open": 1.0, "high": 1.1, "low": 0.9,
                    "close": 1.0, "volume": 0.0,
                }
                for index in range(10)
            ]
            return current_rows + stale_cached_rows

        client._request_history_page = minute_page
        with patch("pocket_option_ws.time.time", return_value=100000):
            rows = await client._candles_paginated("EURUSD", 1, 28, 120)

        first_page_end = (100000 // 60) * 60
        self.assertEqual(len(anchors), 2)
        self.assertEqual(anchors[0], (100000, 900))
        self.assertEqual(anchors[1][0], first_page_end - 13 * 60)
        stamps = [row["time"] for row in rows]
        self.assertEqual(len(stamps), 28)
        self.assertEqual(stamps, sorted(set(stamps)))
        self.assertTrue(all(b - a == 60 for a, b in zip(stamps, stamps[1:])))

    async def test_pagination_stops_when_broker_ignores_older_anchor(self):
        client = object.__new__(PocketOptionWebSocketClient)
        client.is_connected = lambda: True
        anchors = []

        async def stale_page(asset, period, end_time, offset_seconds, timeout):
            anchors.append(end_time)
            first_end = (100000 // period) * period
            return self.make_page(first_end, period)

        client._request_history_page = stale_page
        with patch("pocket_option_ws.time.time", return_value=100000):
            rows = await client._candles_paginated("EURUSD", 15, 1500, 120)

        self.assertEqual(len(anchors), 2)
        self.assertEqual(len(rows), 150)


if __name__ == "__main__":
    unittest.main()
