#!/usr/bin/env python3
"""Offline tests for BrsApi daily raw/adjusted candle parsing."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jdatetime
import publish_tindex_candles as candles


class BrsApiCandleTests(unittest.TestCase):
    def setUp(self):
        jalali_dates = ["1405-09-28", "1405-09-29", "1405-09-30", "1405-10-01"]
        self.iso_dates = [
            jdatetime.date(*map(int, value.split("-"))).togregorian().isoformat()
            for value in jalali_dates
        ]
        self.market_date = self.iso_dates[-1]
        rows = []
        for i, day in enumerate(jalali_dates):
            rows.append({
                "date": day, "open": 100 + i, "high": 110 + i,
                "low": 95 + i, "close": 105 + i, "volume": 1000 + i,
            })
        self.raw = {"l18": "نماد", "type": 2, "count": len(rows), "candle_daily": rows}
        self.adjusted = {
            "l18": "نماد", "type": 3, "count": len(rows),
            "candle_daily_adjusted": rows,
        }

    def test_jalali_dates_are_converted_and_sorted_oldest_first(self):
        self.assertEqual(candles.jalali_to_iso("1405-09-30"), self.iso_dates[2])

    def test_raw_daily_schema(self):
        result, diagnostics = candles.decode_brsapi_daily(
            self.raw, "نماد", 2, self.market_date
        )
        self.assertEqual([x["time"] for x in result], self.iso_dates)
        self.assertEqual(result[-1]["close"], 108.0)
        self.assertEqual(result[-1]["volume"], 1003.0)
        self.assertEqual(diagnostics["uniqueDates"], 4)

    def test_adjusted_daily_schema_is_separate(self):
        result, _ = candles.decode_brsapi_daily(
            self.adjusted, "نماد", 3, self.market_date
        )
        self.assertEqual(len(result), 4)
        with self.assertRaises(RuntimeError):
            candles.decode_brsapi_daily(self.adjusted, "نماد", 2, self.market_date)

    def test_invalid_ohlc_rows_are_rejected(self):
        broken = {"candle_daily": [dict(self.raw["candle_daily"][0], low=999)]}
        with self.assertRaises(RuntimeError):
            candles.decode_brsapi_daily(broken, "نماد", 2, self.market_date)

    def test_future_candle_is_rejected(self):
        future = {
            "candle_daily": [dict(row, date="1405-10-02") for row in self.raw["candle_daily"]]
        }
        with self.assertRaises(RuntimeError):
            candles.decode_brsapi_daily(future, "نماد", 2, self.market_date)


if __name__ == "__main__":
    unittest.main()
