#!/usr/bin/env python3
"""Offline tests for adjusted-price technical inputs and completed-period indicators."""
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from advanced_technical import (
    aggregate_complete_bars, calculate_prz, monthly_heikin_ashi,
    validate_adjusted_history,
)
from publish_agah_snapshot import technical_analysis


def bars_between(start, count, base=100.0, volume=1000.0):
    result = []
    for i in range(count):
        day = start + timedelta(days=i)
        close = base + i * 0.8
        result.append({
            "time": day.isoformat(), "open": close - 0.3,
            "high": close + 1.0, "low": close - 1.0,
            "close": close, "volume": volume + i,
            "value": (volume + i) * close, "partial": False,
        })
    return result


class AdjustedHistoryTests(unittest.TestCase):
    def test_adjusted_history_requires_fresh_complete_ohlc(self):
        candles = bars_between(date(2026, 10, 1), 60)
        self.assertEqual(validate_adjusted_history(candles, "2026-11-29")[0], True)
        self.assertFalse(validate_adjusted_history(candles, "2026-12-20")[0])
        self.assertFalse(validate_adjusted_history(candles[:20], "2026-10-20")[0])

    def test_technical_price_indicators_use_adjusted_prices_and_raw_volume(self):
        start = date(2026, 9, 1)
        adjusted = bars_between(start, 90, base=100.0, volume=1000.0)
        raw = bars_between(start, 90, base=10000.0, volume=5000.0)
        result = technical_analysis(adjusted, volume_candles=raw)
        self.assertTrue(result["available"])
        self.assertEqual(result["priceBasis"], "adjusted")
        self.assertEqual(result["volumeBasis"], "raw")
        expected_sma20 = sum(x["close"] for x in adjusted[-20:]) / 20
        self.assertAlmostEqual(result["sma20"], expected_sma20)
        expected_avg30 = sum(x["volume"] for x in raw[-31:-1]) / 30
        self.assertAlmostEqual(result["volumeAvg30"], expected_avg30)


class CompletedPeriodTests(unittest.TestCase):
    def test_weekly_aggregation_excludes_open_week(self):
        # Saturday through Tuesday: no Wednesday close, so current week is omitted.
        candles = bars_between(date(2026, 12, 26), 4)
        weekly = aggregate_complete_bars(candles, "weekly")
        self.assertEqual(weekly, [])

    def test_weekly_aggregation_accepts_wednesday_close(self):
        candles = bars_between(date(2026, 12, 26), 5)
        weekly = aggregate_complete_bars(candles, "weekly")
        self.assertEqual(len(weekly), 1)
        self.assertEqual(weekly[0]["time"], "2026-12-30")

    def test_monthly_aggregation_excludes_current_month(self):
        candles = []
        for month_start in (date(2026, 8, 1), date(2026, 9, 1),
                            date(2026, 10, 1), date(2026, 11, 1)):
            candles.extend(bars_between(month_start, 3))
        monthly = aggregate_complete_bars(candles, "monthly")
        self.assertEqual([x["time"][:7] for x in monthly], ["2026-08", "2026-09", "2026-10"])

    def test_heikin_ashi_reports_unavailable_without_three_closed_months(self):
        result = monthly_heikin_ashi(bars_between(date(2026, 12, 1), 20))
        self.assertFalse(result["available"])

    def test_prz_refuses_insufficient_history(self):
        result = calculate_prz(bars_between(date(2026, 11, 1), 20))
        self.assertFalse(result["available"])


if __name__ == "__main__":
    unittest.main()
