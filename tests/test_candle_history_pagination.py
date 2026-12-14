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
        self.assertEqual(anchors[1][0], first_end - 150 * 15)
        self.assertEqual(anchors[2][0], first_end - 300 * 15)
        self.assertEqual(len(rows), 350)
        stamps = [row["time"] for row in rows]
        self.assertEqual(stamps, sorted(set(stamps)))
        self.assertTrue(all(b - a == 15 for a, b in zip(stamps, stamps[1:])))
        self.assertEqual(stamps[-1], first_end)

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
