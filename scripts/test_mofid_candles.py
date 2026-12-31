#!/usr/bin/env python3
"""Offline regression tests for Mofid Bourse View daily OHLCV parsing."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from publish_tindex_candles import decode_mofid_daily


class MofidDailyCandleTests(unittest.TestCase):
    def setUp(self):
        # 21:00 UTC maps to 00:30 the following day in Tehran.
        self.days = ["2026-12-26", "2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30"]
        timestamps = [
            int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()) + 21 * 3600
            for day in self.days[:-1]
        ]
        timestamps.append(
            int(datetime(2026, 12, 29, 21, 0, tzinfo=timezone.utc).timestamp())
        )
        self.payload = {
            "s": "ok",
            "t": timestamps,
            "o": [100 + i for i in range(5)],
            "h": [110 + i for i in range(5)],
            "l": [95 + i for i in range(5)],
            "c": [105 + i for i in range(5)],
            "v": [1000 + i for i in range(5)],
            "val": [100000 + i for i in range(5)],
        }

    def test_tehran_dates_are_normalized_and_sorted(self):
        candles, cadence = decode_mofid_daily(
            self.payload, "2026-12-30", "نماد", adjusted=False
        )
        self.assertEqual([row["time"] for row in candles], self.days)
        self.assertEqual(candles[-1]["close"], 109.0)
        self.assertEqual(candles[-1]["volume"], 1004.0)
        self.assertEqual(candles[-1]["value"], 100004.0)
        self.assertTrue(cadence["medianCalendarGapDays"] <= 2)

    def test_adjusted_history_uses_the_same_validated_schema(self):
        candles, _ = decode_mofid_daily(
            self.payload, "2026-12-30", "نماد", adjusted=True
        )
        self.assertEqual(len(candles), 5)

    def test_mismatched_arrays_are_rejected(self):
        broken = dict(self.payload)
        broken["close"] = broken["close"][:-1]
        with self.assertRaises(RuntimeError):
            decode_mofid_daily(broken, "2026-12-30", "نماد")

    def test_non_ok_status_is_rejected(self):
        broken = dict(self.payload)
        broken["s"] = "error"
        with self.assertRaises(RuntimeError):
            decode_mofid_daily(broken, "2026-12-30", "نماد")

    def test_future_and_stale_candles_are_rejected(self):
        future = dict(self.payload)
        future["t"] = list(self.payload["t"])
        future["t"][-1] += 86400
        with self.assertRaises(RuntimeError):
            decode_mofid_daily(future, "2026-12-30", "نماد")
        with self.assertRaises(RuntimeError):
            decode_mofid_daily(self.payload, "2027-01-10", "نماد")


if __name__ == "__main__":
    unittest.main()
