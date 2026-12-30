import unittest

import app
from pocket_option_ws import PocketOptionWebSocketClient


class BrokerCandleIntegrityTests(unittest.TestCase):
    def test_websocket_parser_accepts_valid_ohlc(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        candle = client._parse_candle({
            "time": 1_700_000_000, "open": 1.1, "high": 1.2,
            "low": 1.0, "close": 1.15, "volume": 0,
        })
        self.assertEqual(candle["close"], 1.15)

    def test_websocket_parser_rejects_nonfinite_and_invalid_ohlc(self):
        client = PocketOptionWebSocketClient.__new__(PocketOptionWebSocketClient)
        base = {
            "time": 1_700_000_000, "open": 1.1, "high": 1.2,
            "low": 1.0, "close": 1.15, "volume": 0,
        }
        for key, value in (("open", float("nan")), ("high", float("inf")),
                           ("volume", float("nan")), ("low", 1.18)):
            row = dict(base)
            row[key] = value
            with self.subTest(key=key):
                self.assertIsNone(client._parse_candle(row))

    def test_normalize_candle_rejects_bad_price_or_volume(self):
        base = {
            "time": 1_700_000_000, "open": 1.1, "high": 1.2,
            "low": 1.0, "close": 1.15, "volume": 0,
        }
        self.assertEqual(app.normalize_candle(base)["open"], 1.1)
        for key, value in (("close", float("inf")), ("volume", -1), ("high", 1.05)):
            row = dict(base)
            row[key] = value
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    app.normalize_candle(row)

    def test_contiguous_suffix_does_not_round_fractional_timestamp_gaps(self):
        rows = [
            {"time": 1_700_000_000.0 + index * 60, "open": 1.1,
             "high": 1.2, "low": 1.0, "close": 1.15}
            for index in range(5)
        ]
        rows[3]["time"] += 0.5
        suffix = app.contiguous_candle_suffix(rows, 60)
        self.assertEqual(len(suffix), 2)
        self.assertEqual(suffix[0]["time"], rows[3]["time"])

    def test_closed_candle_age_preserves_fractional_timestamp(self):
        rows = [{"time": 1_700_000_000.5}]
        age = app.closed_candle_age_seconds(rows, 60, now=1_700_000_061.0)
        self.assertEqual(age, 0.5)


if __name__ == "__main__":
    unittest.main()
