#!/usr/bin/env python3
"""Regression tests for real daily candles and trade-derived intraday bars."""
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from publish_tindex_candles import validate_daily_cadence, decode_tsetmc_daily
from candle_validation import validate_daily_cache_payload
from publish_agah_snapshot import aggregate_tsetmc_ticks, analyze_intraday_bars, is_reusable_intraday_cache, audit_ticks, check_intraday_session_volume, get_json


def iran_sessions(start, count):
    """Approximate Tehran exchange sessions: Saturday through Wednesday."""
    result = []
    current = start
    while len(result) < count:
        if current.weekday() in (5, 6, 0, 1, 2):
            result.append(current)
        current += timedelta(days=1)
    return result



class RawTickAuditTests(unittest.TestCase):
    def test_audit_counts_duplicates_missing_invalid_and_conflicting_ids(self):
        a = {"nTran": 1, "p": 10}
        ticks = [a, dict(a), {"nTran": 1, "p": 11},
                 {"p": 10}, {"p": 10}, {"nTran": "x"}]
        self.assertEqual(audit_ticks(ticks), {
            "total": 6,
            "no_id": 2,
            "invalid_id": 1,
            "negative_id": 0,
            "no_id_identical_extra": 1,
            "exact_duplicates": 1,
            "conflicting_ids": [1],
            "conflict_samples": [{
                "nTran": 1,
                "rows": [{"nTran": 1, "p": 10}, {"nTran": 1, "p": 11}],
            }],
        })

    def test_fractional_boolean_and_negative_ids_are_not_silently_normalized(self):
        result = audit_ticks([
            {"nTran": 12.7}, {"nTran": 12.0}, {"nTran": True},
            {"nTran": False}, {"nTran": -4}, {"nTran": 12},
        ])
        self.assertEqual(result["total"], 6)
        self.assertEqual(result["invalid_id"], 4)
        self.assertEqual(result["negative_id"], 1)
        self.assertEqual(result["no_id"], 0)
        self.assertEqual(result["conflicting_ids"], [])

    def test_audit_does_not_mutate_raw_rows(self):
        ticks = [{"nTran": 7, "pTran": 100}]
        original = [dict(ticks[0])]
        audit_ticks(ticks)
        self.assertEqual(ticks, original)


class JsonRetryTests(unittest.TestCase):
    class Response:
        def __init__(self, status, payload=None, text="{}"):
            self.status_code = status
            self.payload = payload
            self.text = text

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            if isinstance(self.payload, Exception):
                raise self.payload
            return self.payload

    class Session:
        def __init__(self, responses):
            self.responses = list(responses)
            self.calls = 0

        def get(self, *args, **kwargs):
            self.calls += 1
            return self.responses.pop(0)

    def test_invalid_json_retries_then_returns_valid_data(self):
        session = self.Session([
            self.Response(200, ValueError("invalid json"), text="not-json"),
            self.Response(200, {"isSuccess": True, "data": {"rows": [1]}}),
        ])
        from unittest.mock import patch
        with patch("publish_agah_snapshot.time.sleep"):
            result = get_json(session, "test", "https://example.invalid/data")
        self.assertEqual(result, {"rows": [1]})
        self.assertEqual(session.calls, 2)

    def test_transient_http_retries_then_returns_valid_data(self):
        session = self.Session([
            self.Response(503, {"error": "busy"}),
            self.Response(200, {"isSuccess": True, "data": [1, 2]}),
        ])
        from unittest.mock import patch
        with patch("publish_agah_snapshot.time.sleep"):
            result = get_json(session, "test", "https://example.invalid/data")
        self.assertEqual(result, [1, 2])
        self.assertEqual(session.calls, 2)

    def test_permanent_http_error_is_not_retried(self):
        session = self.Session([self.Response(404, {"error": "missing"})])
        with self.assertRaises(RuntimeError):
            get_json(session, "test", "https://example.invalid/data")
        self.assertEqual(session.calls, 1)


class IntradaySessionVolumeTests(unittest.TestCase):
    def test_exact_volume_match(self):
        bars = [
            {"volume": 120, "partial": False},
            {"volume": 80, "partial": False},
            {"volume": 500, "partial": True},
        ]
        self.assertEqual(check_intraday_session_volume(bars, 200), "complete")

    def test_volume_mismatch(self):
        self.assertEqual(
            check_intraday_session_volume([{"volume": 199, "partial": False}], 200),
            "mismatch",
        )

    def test_missing_or_invalid_official_volume_is_unknown(self):
        for value in (None, 0, -1, float("nan"), float("inf"), "bad"):
            with self.subTest(value=value):
                self.assertEqual(check_intraday_session_volume([], value), "unknown")

    def test_invalid_bar_volume_is_unknown(self):
        for value in (None, float("nan"), float("inf"), -1, "bad"):
            with self.subTest(value=value):
                self.assertEqual(
                    check_intraday_session_volume([{"volume": value, "partial": False}], 100),
                    "unknown",
                )


class IntradayCacheTests(unittest.TestCase):
    def test_empty_closed_session_is_not_cached_permanently(self):
        cached = {"closed": True, "tickCount": 0, "bars": {"5m": [], "15m": [], "45m": []}}
        self.assertFalse(is_reusable_intraday_cache(cached))

    def test_nonempty_trade_history_can_be_reused(self):
        cached = {"closed": True, "tickCount": 3, "tickAudit": {"total": 3}, "bars": {"5m": [{"close": 100}], "15m": [], "45m": []}}
        self.assertTrue(is_reusable_intraday_cache(cached))

    def test_legacy_cache_without_raw_audit_is_refetched(self):
        cached = {"closed": True, "tickCount": 3, "bars": {"5m": [{"close": 100}]}}
        self.assertFalse(is_reusable_intraday_cache(cached))

    def test_open_session_cache_is_not_reused(self):
        cached = {"closed": False, "tickCount": 3, "bars": {"5m": [{"close": 100}]}}
        self.assertFalse(is_reusable_intraday_cache(cached))


    def test_ambiguous_raw_tick_audit_cannot_certify_volume(self):
        bars = [{"volume": 200, "partial": False}]
        self.assertEqual(
            check_intraday_session_volume(
                bars, 200,
                {"invalid_id": 1, "negative_id": 0, "no_id_identical_extra": 0, "conflicting_ids": []},
            ),
            "unknown",
        )
        self.assertEqual(
            check_intraday_session_volume(
                bars, 200,
                {"invalid_id": 0, "negative_id": 0, "no_id_identical_extra": 1, "conflicting_ids": []},
            ),
            "unknown",
        )
        self.assertEqual(
            check_intraday_session_volume(
                bars, 200,
                {"invalid_id": 0, "negative_id": 0, "no_id_identical_extra": 0, "conflicting_ids": [123]},
            ),
            "unknown",
        )

    def test_same_time_same_price_without_trade_ids_are_not_collapsed(self):
        ticks = [
            {"canceled": False, "hEven": 90000, "pTran": 100, "qTitTran": 10},
            {"canceled": False, "hEven": 90000, "pTran": 100, "qTitTran": 20},
        ]
        bars = aggregate_tsetmc_ticks(ticks, "2026-12-29", 5, True, 750)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0]["tradeCount"], 2)
        self.assertEqual(bars[0]["volume"], 30)

    def test_exact_duplicate_with_same_positive_trade_id_is_counted_once(self):
        tick = {"canceled": False, "hEven": 90000, "pTran": 100, "qTitTran": 10, "nTran": 55}
        bars = aggregate_tsetmc_ticks([tick, dict(tick)], "2026-12-29", 5, True, 750)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0]["tradeCount"], 1)
        self.assertEqual(bars[0]["volume"], 10)

    def test_conflicting_positive_trade_id_keeps_both_rows_for_audit_block(self):
        ticks = [
            {"canceled": False, "hEven": 90000, "pTran": 100, "qTitTran": 10, "nTran": 55},
            {"canceled": False, "hEven": 90000, "pTran": 101, "qTitTran": 20, "nTran": 55},
        ]
        bars = aggregate_tsetmc_ticks(ticks, "2026-12-29", 5, True, 750)
        self.assertEqual(bars[0]["tradeCount"], 2)
        self.assertEqual(bars[0]["volume"], 30)
        audit = audit_ticks(ticks)
        self.assertEqual(audit["conflicting_ids"], [55])
        self.assertEqual(check_intraday_session_volume(bars, 30, audit), "unknown")


class DailyCacheValidationTests(unittest.TestCase):
    def make_payload(self):
        dates = iran_sessions(date(2026, 9, 1), 70)
        candles = []
        for i, day in enumerate(dates):
            base = 1000 + i
            candles.append({
                "time": day.isoformat(), "open": base, "high": base + 10,
                "low": base - 5, "close": base + 5, "volume": 1000,
                "value": 100000,
            })
        return {
            "dataVersion": 2, "isin": "TEST-ISIN", "marketDate": dates[-1].isoformat(),
            "latestCandleDate": dates[-1].isoformat(), "interval": "daily",
            "frequencyValidated": True, "candleCount": len(candles),
            "candles": candles,
        }

    def test_valid_daily_cache_is_accepted(self):
        payload = self.make_payload()
        ok, reason = validate_daily_cache_payload(
            payload, expected_isin="TEST-ISIN",
            market_date=payload["marketDate"], max_age_days=0,
        )
        self.assertTrue(ok, reason)

    def test_short_ipo_cache_is_accepted(self):
        payload = self.make_payload()
        payload["candles"] = payload["candles"][-8:]
        payload["candleCount"] = 8
        payload["latestCandleDate"] = payload["candles"][-1]["time"]
        payload["marketDate"] = payload["latestCandleDate"]
        ok, reason = validate_daily_cache_payload(
            payload, expected_isin="TEST-ISIN",
            market_date=payload["marketDate"], max_age_days=0,
        )
        self.assertTrue(ok, reason)

    def test_duplicate_or_unsorted_dates_are_rejected(self):
        payload = self.make_payload()
        payload["candles"][10]["time"] = payload["candles"][9]["time"]
        ok, _ = validate_daily_cache_payload(
            payload, expected_isin="TEST-ISIN", market_date=payload["marketDate"],
        )
        self.assertFalse(ok)

    def test_inconsistent_ohlc_is_rejected(self):
        payload = self.make_payload()
        payload["candles"][-1]["low"] = payload["candles"][-1]["high"] + 1
        ok, _ = validate_daily_cache_payload(
            payload, expected_isin="TEST-ISIN", market_date=payload["marketDate"],
        )
        self.assertFalse(ok)

    def test_wrong_isin_and_stale_cache_are_rejected(self):
        payload = self.make_payload()
        ok, _ = validate_daily_cache_payload(
            payload, expected_isin="OTHER", market_date=payload["marketDate"],
        )
        self.assertFalse(ok)
        later = (date.fromisoformat(payload["marketDate"]) + timedelta(days=10)).isoformat()
        ok, _ = validate_daily_cache_payload(
            payload, expected_isin="TEST-ISIN", market_date=later, max_age_days=4,
        )
        self.assertFalse(ok)


class DailyCandleTests(unittest.TestCase):
    def test_real_daily_cadence_is_accepted(self):
        dates = iran_sessions(date(2026, 9, 1), 70)
        candles = [{"time": d.isoformat()} for d in dates]
        ok, reason, meta = validate_daily_cadence(candles)
        self.assertTrue(ok, reason)
        self.assertLessEqual(meta["medianCalendarGapDays"], 3.5)
        self.assertGreaterEqual(meta["barsLast60CalendarDays"], 12)

    def test_recent_ipo_with_eight_daily_bars_is_accepted(self):
        dates = iran_sessions(date(2026, 12, 1), 8)
        candles = [{"time": d.isoformat()} for d in dates]
        ok, reason, meta = validate_daily_cadence(candles)
        self.assertTrue(ok, reason)
        self.assertTrue(meta["shortHistory"])
        self.assertEqual(meta["uniqueDates"], 8)
        self.assertEqual(meta["minimumBarsLast60CalendarDays"], 8)

    def test_recent_ipo_with_only_two_bars_is_insufficient(self):
        dates = iran_sessions(date(2026, 12, 1), 2)
        candles = [{"time": d.isoformat()} for d in dates]
        ok, reason, meta = validate_daily_cadence(candles)
        self.assertFalse(ok)
        self.assertIn("INSUFFICIENT_HISTORY", reason)
        self.assertEqual(meta["uniqueDates"], 2)

    def test_short_weekly_bars_are_rejected(self):
        dates = [date(2026, 12, 1) + timedelta(days=7 * i) for i in range(8)]
        candles = [{"time": d.isoformat()} for d in dates]
        ok, reason, meta = validate_daily_cadence(candles)
        self.assertFalse(ok)
        self.assertGreater(meta["medianCalendarGapDays"], 4.5)

    def test_weekly_bars_are_rejected(self):
        dates = [date(2026, 1, 3) + timedelta(days=7 * i) for i in range(60)]
        candles = [{"time": d.isoformat()} for d in dates]
        ok, reason, meta = validate_daily_cadence(candles)
        self.assertFalse(ok)
        self.assertGreater(meta["medianCalendarGapDays"], 4.5)

    def test_tsetmc_chart_payload_decodes_to_daily_ohlcv(self):
        dates = iran_sessions(date(2026, 9, 1), 70)
        rows = []
        for i, d in enumerate(dates):
            base = 1000 + i
            rows.append({
                "dEven": int(d.strftime("%Y%m%d")),
                "pFirst": base, "pMax": base + 10, "pMin": base - 5,
                "pClosing": base + 5, "qTotTran5J": 10000 + i,
                "qTotCap": 10000000 + i,
            })
        candles, meta = decode_tsetmc_daily(
            {"closingPriceChartData": rows}, dates[-1].isoformat()
        )
        self.assertEqual(len(candles), 70)
        self.assertEqual(candles[-1]["time"], dates[-1].isoformat())
        self.assertEqual(candles[-1]["volume"], 10069)
        self.assertEqual(candles[-1]["value"], 10000069)
        self.assertTrue(meta["medianCalendarGapDays"] <= 3.5)

    def test_tsetmc_daily_list_payload_decodes_to_daily_ohlcv(self):
        dates = iran_sessions(date(2026, 9, 1), 70)
        rows = []
        for i, d in enumerate(dates):
            base = 2000 + i
            rows.append({
                "dEven": int(d.strftime("%Y%m%d")),
                "priceFirst": base, "priceMax": base + 12,
                "priceMin": base - 7, "pClosing": base + 4,
                "qTotTran5J": 20000 + i, "qTotCap": 20000000 + i,
            })
        candles, meta = decode_tsetmc_daily(
            {"closingPriceDaily": rows}, dates[-1].isoformat()
        )
        self.assertEqual(len(candles), 70)
        self.assertEqual(candles[0]["open"], 2000)
        self.assertEqual(candles[-1]["close"], 2073)
        self.assertEqual(candles[-1]["volume"], 20069)
        self.assertLessEqual(meta["medianCalendarGapDays"], 3.5)

    def test_weekly_daily_list_payload_is_rejected(self):
        dates = [date(2026, 1, 3) + timedelta(days=7 * i) for i in range(60)]
        rows = []
        for i, d in enumerate(dates):
            base = 1000 + i
            rows.append({
                "dEven": int(d.strftime("%Y%m%d")),
                "priceFirst": base, "priceMax": base + 10,
                "priceMin": base - 5, "pClosing": base + 4,
                "qTotTran5J": 10000, "qTotCap": 1000000,
            })
        with self.assertRaises(RuntimeError):
            decode_tsetmc_daily(
                {"closingPriceDaily": rows}, dates[-1].isoformat()
            )

    def test_intraday_bars_are_built_from_real_ticks(self):
        ticks = [
            {"canceled": False, "hEven": 90000, "pTran": 100, "qTitTran": 10, "nTran": 1},
            {"canceled": False, "hEven": 90100, "pTran": 102, "qTitTran": 20, "nTran": 2},
            {"canceled": False, "hEven": 90300, "pTran": 99, "qTitTran": 5, "nTran": 3},
            {"canceled": False, "hEven": 90500, "pTran": 101, "qTitTran": 15, "nTran": 4},
        ]
        bars = aggregate_tsetmc_ticks(
            ticks, "2026-12-29", 5, session_closed=True, now_minute=750
        )
        self.assertEqual(len(bars), 2)
        first = bars[0]
        self.assertEqual(first["open"], 100)
        self.assertEqual(first["high"], 102)
        self.assertEqual(first["low"], 99)
        self.assertEqual(first["close"], 99)
        self.assertEqual(first["volume"], 35)
        self.assertFalse(first["partial"])

    def test_45m_requires_all_five_candles_used_by_its_average(self):
        four_bars = [
            {"time": f"2026-12-29T{9+i:02d}:00:00+03:30",
             "open": 100+i, "high": 102+i, "low": 99+i,
             "close": 101+i, "volume": 100, "partial": False}
            for i in range(4)
        ]
        result = analyze_intraday_bars(four_bars, "45m")
        self.assertFalse(result["available"])
        self.assertEqual(result["candleCount"], 4)

        five_bars = four_bars + [{
            "time": "2026-12-29T13:00:00+03:30",
            "open": 104, "high": 106, "low": 103,
            "close": 105, "volume": 100, "partial": False,
        }]
        result = analyze_intraday_bars(five_bars, "45m")
        self.assertTrue(result["available"])
        self.assertEqual(result["candleCount"], 5)
        self.assertEqual(result["smaShort"], 103)

    def test_partial_intraday_bar_is_not_used_for_confirmation(self):
        bars = []
        for i in range(5):
            price = 100 + i
            bars.append({
                "time": f"2026-12-29T09:{i*5:02d}:00+03:30",
                "open": price, "high": price + 2, "low": price - 1,
                "close": price + 1, "volume": 100, "partial": False,
            })
        bars.append({
            "time": "2026-12-29T09:25:00+03:30",
            "open": 105, "high": 108, "low": 104, "close": 107,
            "volume": 100, "partial": True,
        })
        result = analyze_intraday_bars(bars, "5m")
        self.assertTrue(result["available"])
        self.assertEqual(result["candleCount"], 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
