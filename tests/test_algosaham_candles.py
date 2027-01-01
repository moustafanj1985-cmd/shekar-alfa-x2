import unittest

from scripts.algosaham_candles import AlgoSahamCandleError, decode_candles


class AlgoSahamCandleTests(unittest.TestCase):
    def test_daily_raw_rows_are_normalized(self):
        payload = {
            "insCode": "123456",
            "adjusted": False,
            "interval": "D",
            "candles": [
                [20261229, 100, 110, 95, 105, 1000],
                [20261230, 105, 115, 100, 110, 1200],
            ],
        }
        result = decode_candles(payload, "123456")
        self.assertEqual(result["candleCount"], 2)
        self.assertEqual(result["latestDate"], "2026-12-30")
        self.assertEqual(result["candles"][-1]["close"], 110)
        self.assertNotIn("timestamp", result["candles"][-1])

    def test_adjusted_daily_history_is_accepted(self):
        payload = {
            "insCode": "123456",
            "adjusted": True,
            "interval": "D",
            "candles": [[20070311, 3, 4, 2, 3, 500]],
        }
        result = decode_candles(payload, "123456", adjusted=True)
        self.assertTrue(result["adjusted"])

    def test_hourly_epoch_is_preserved_without_timezone_guess(self):
        payload = {
            "insCode": "123456",
            "adjusted": False,
            "interval": "60",
            "candles": [
                [20261230, 100, 105, 99, 104, 500, 1798632000],
                [20261230, 104, 108, 103, 107, 600, 1798635600],
            ],
        }
        result = decode_candles(payload, "123456", interval="60")
        self.assertEqual(result["candles"][0]["timestamp"], 1798632000)
        self.assertEqual(result["candles"][1]["timestamp"], 1798635600)

    def test_rejects_mismatched_instrument(self):
        payload = {"insCode": "999", "adjusted": False, "interval": "D",
                   "candles": [[20261230, 100, 105, 99, 104, 500]]}
        with self.assertRaises(AlgoSahamCandleError):
            decode_candles(payload, "123456")

    def test_rejects_invalid_ohlc_range(self):
        payload = {"insCode": "123456", "adjusted": False, "interval": "D",
                   "candles": [[20261230, 100, 105, 101, 99, 500]]}
        with self.assertRaises(AlgoSahamCandleError):
            decode_candles(payload, "123456")

    def test_rejects_adjusted_hourly(self):
        with self.assertRaises(AlgoSahamCandleError):
            decode_candles(
                {"insCode": "123456", "adjusted": True, "interval": "60",
                 "candles": [[20261230, 100, 105, 99, 104, 500, 1798632000]]},
                "123456", adjusted=True, interval="60"
            )

    def test_rejects_duplicate_hourly_timestamp(self):
        row = [20261230, 100, 105, 99, 104, 500, 1798632000]
        payload = {"insCode": "123456", "adjusted": False, "interval": "60",
                   "candles": [row, row]}
        with self.assertRaises(AlgoSahamCandleError):
            decode_candles(payload, "123456", interval="60")


if __name__ == "__main__":
    unittest.main()
