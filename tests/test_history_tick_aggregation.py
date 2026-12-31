import threading
import unittest
from unittest.mock import patch

from pocket_option_ws import PocketOptionWebSocketClient


class BrokerTickHistoryAggregationTests(unittest.TestCase):
    def make_client(self):
        client = object.__new__(PocketOptionWebSocketClient)
        client.history = {}
        client.history_waiters = {}
        client._ticks = {}
        client.lock = threading.RLock()
        return client

    def test_tick_pairs_become_real_minute_ohlc_without_fake_volume(self):
        client = self.make_client()
        payload = {
            "asset": "EURUSD_otc",
            "period": 1,
            "history": [
                [1000, 1.1000],
                [1001, 1.1005],
                [1020, 1.0990],
                [1059, 1.1002],
                [1060, 1.1010],
                [1061, 1.1008],
            ],
        }

        with patch("pocket_option_ws.time.time", return_value=1100):
            client._store_history(payload)

        rows = client.history[("EURUSD_otc", 1)]
        self.assertEqual([row["time"] for row in rows], [960, 1020])
        self.assertEqual(rows[0]["open"], 1.1000)
        self.assertEqual(rows[0]["high"], 1.1005)
        self.assertEqual(rows[0]["low"], 1.1000)
        self.assertEqual(rows[0]["close"], 1.1005)
        self.assertEqual(rows[0]["volume"], 0)
        self.assertEqual(rows[1]["open"], 1.0990)
        self.assertEqual(rows[1]["high"], 1.1010)
        self.assertEqual(rows[1]["low"], 1.0990)
        self.assertEqual(rows[1]["close"], 1.1008)
        self.assertTrue(all(row["volume"] == 0 for row in rows))

    def test_tick_history_is_merged_into_bounded_chronological_tick_buffer(self):
        client = self.make_client()
        payload = {
            "asset": "EURUSD",
            "period": 1,
            "history": [[stamp, 1.0 + stamp / 100000] for stamp in range(1000, 1061)],
        }

        with patch("pocket_option_ws.time.time", return_value=1100):
            client._store_history(payload)

        ticks = client.ticks_for("EURUSD", limit=1000)
        self.assertEqual(len(ticks), 61)
        self.assertEqual([stamp for stamp, _ in ticks], sorted(stamp for stamp, _ in ticks))
        self.assertEqual(ticks[0][0], 1000)
        self.assertEqual(ticks[-1][0], 1060)

    def test_duplicate_tick_timestamps_do_not_create_duplicate_candle_rows(self):
        client = self.make_client()
        payload = {
            "asset": "GBPCHF",
            "period": 1,
            "history": [
                [1000, 1.2000],
                [1001, 1.2005],
                [1001, 1.2010],
                [1060, 1.2020],
            ],
        }

        with patch("pocket_option_ws.time.time", return_value=1100):
            client._store_history(payload)

        rows = client.history[("GBPCHF", 1)]
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["time"] for row in rows], [960, 1020])
        self.assertEqual(rows[0]["close"], 1.2010)


if __name__ == "__main__":
    unittest.main()
