"""Shared validation for persisted daily OHLCV cache records."""
import math
from datetime import datetime, timedelta


def validate_daily_cache_payload(
    payload, expected_isin=None, market_date=None, max_age_days=4, min_count=3
):
    """Return (valid, reason) after checking metadata, chronology, OHLC and cadence."""
    if not isinstance(payload, dict):
        return False, "cache payload is not an object"
    if payload.get("dataVersion") not in (2, 3, 4) or payload.get("interval") != "daily":
        return False, "cache version or interval mismatch"
    if payload.get("frequencyValidated") is not True:
        return False, "daily frequency was not validated"
    if expected_isin is not None and str(payload.get("isin") or "") != str(expected_isin):
        return False, "cache ISIN mismatch"

    candles = payload.get("candles")
    if not isinstance(candles, list) or len(candles) < min_count:
        return False, "not enough cached daily candles"
    if payload.get("candleCount") != len(candles):
        return False, "cached candle count metadata mismatch"

    dates = []
    for candle in candles:
        if not isinstance(candle, dict):
            return False, "candle is not an object"
        try:
            day = datetime.strptime(str(candle.get("time")), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return False, "invalid candle date"
        dates.append(day)
        values = []
        for key in ("open", "high", "low", "close"):
            try:
                value = float(candle.get(key))
            except (TypeError, ValueError, OverflowError):
                return False, f"invalid {key}"
            if not math.isfinite(value) or value <= 0:
                return False, f"non-finite or non-positive {key}"
            values.append(value)
        op, hi, lo, close = values
        if lo > min(op, close) or hi < max(op, close) or lo > hi:
            return False, "inconsistent OHLC range"
        volume = candle.get("volume")
        if volume is not None:
            try:
                volume = float(volume)
            except (TypeError, ValueError, OverflowError):
                return False, "invalid volume"
            if not math.isfinite(volume) or volume < 0:
                return False, "invalid volume"

    if dates != sorted(dates) or len(set(dates)) != len(dates):
        return False, "dates are not strictly ascending and unique"
    if payload.get("latestCandleDate") != dates[-1].isoformat():
        return False, "latest candle date metadata mismatch"

    if len(dates) < 3:
        return False, "insufficient daily history (fewer than 3 distinct bars)"
    recent_dates = dates[-41:]
    gaps = [(b - a).days for a, b in zip(recent_dates, recent_dates[1:]) if b > a]
    if not gaps:
        return False, "insufficient dates for cadence validation"
    import statistics
    median_gap = statistics.median(gaps)
    recent_cutoff = dates[-1] - timedelta(days=60)
    recent_count = sum(1 for day in dates if day >= recent_cutoff)
    history_span = (dates[-1] - dates[0]).days
    minimum_recent = min(12, len(dates)) if history_span <= 60 else 12
    if median_gap > 4.5 or recent_count < minimum_recent:
        return False, "daily cadence validation failed"

    if market_date is not None:
        try:
            target = datetime.strptime(str(market_date), "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return False, "invalid market date"
        age = (target - dates[-1]).days
        if age < 0 or age > max_age_days:
            return False, "cached history is stale or from the future"
    return True, "valid daily OHLCV cache"
