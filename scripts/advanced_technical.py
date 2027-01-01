"""Advanced price-structure indicators using validated adjusted daily OHLC candles.

All aggregations are built from completed daily candles only.  The latest
weekly bucket is excluded unless the final observation is a Wednesday
(Tehran exchange week ends Wednesday); the current calendar month is always
excluded because a daily archive alone cannot prove that the month is closed.
"""
from datetime import datetime


def valid_bars(candles):
    bars = []
    for candle in candles or []:
        if not isinstance(candle, dict) or candle.get("partial"):
            continue
        try:
            op, hi, lo, close = (float(candle[k]) for k in ("open", "high", "low", "close"))
            day = datetime.strptime(str(candle["time"])[:10], "%Y-%m-%d").date()
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not all(v > 0 for v in (op, hi, lo, close)):
            continue
        if lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        bars.append({**candle, "time": day.isoformat(), "open": op, "high": hi,
                     "low": lo, "close": close})
    bars.sort(key=lambda x: x["time"])
    return bars


def aggregate_complete_bars(candles, period):
    bars = valid_bars(candles)
    groups = {}
    for bar in bars:
        day = datetime.strptime(bar["time"], "%Y-%m-%d").date()
        if period == "weekly":
            # Tehran exchange week runs Saturday through Wednesday.
            week_start = day - __import__("datetime").timedelta(days=(day.weekday() - 5) % 7)
            key = week_start.isoformat()
        elif period == "monthly":
            key = (day.year, day.month)
        else:
            raise ValueError("period must be weekly or monthly")
        groups.setdefault(key, []).append(bar)
    keys = sorted(groups)
    if not keys:
        return []
    # A newer period proves that the preceding period is closed.  The latest
    # Iranian trading week may be accepted on Wednesday, its normal final day.
    complete_keys = keys[:-1]
    if period == "weekly":
        last_day = datetime.strptime(groups[keys[-1]][-1]["time"], "%Y-%m-%d").date()
        if last_day.weekday() == 2:
            complete_keys = keys
    result = []
    for key in complete_keys:
        rows = groups[key]
        result.append({
            "time": rows[-1]["time"], "open": rows[0]["open"],
            "high": max(x["high"] for x in rows),
            "low": min(x["low"] for x in rows),
            "close": rows[-1]["close"],
            "volume": sum(float(x.get("volume") or 0) for x in rows),
            "value": sum(float(x.get("value") or 0) for x in rows),
            "partial": False, "period": period,
        })
    return result


def monthly_heikin_ashi(candles):
    monthly = aggregate_complete_bars(candles, "monthly")
    if len(monthly) < 3:
        return {"available": False, "reason": "کمتر از سه کندل ماهانه بسته‌شده"}
    ha = []
    for i, bar in enumerate(monthly):
        ha_close = (bar["open"] + bar["high"] + bar["low"] + bar["close"]) / 4
        ha_open = ((bar["open"] + bar["close"]) / 2 if i == 0
                   else (ha[-1]["open"] + ha[-1]["close"]) / 2)
        ha_high = max(bar["high"], ha_open, ha_close)
        ha_low = min(bar["low"], ha_open, ha_close)
        ha.append({"time": bar["time"], "open": ha_open, "high": ha_high,
                   "low": ha_low, "close": ha_close})
    last = ha[-1]
    previous = ha[-2]
    bullish = last["close"] > last["open"]
    previous_bullish = previous["close"] > previous["open"]
    trend_pass = bullish and (previous_bullish or last["close"] > previous["close"])
    return {
        "available": True, "count": len(ha), "lastDate": last["time"],
        "open": round(last["open"], 4), "close": round(last["close"], 4),
        "bullish": bullish, "previousBullish": previous_bullish,
        "trendPass": trend_pass, "source": "adjusted daily OHLC; completed months only",
    }


def calculate_prz(candles, static_supports=None):
    bars = valid_bars(candles)[-130:]
    if len(bars) < 30:
        return {"available": False, "reason": "کمتر از ۳۰ کندل کامل تعدیل‌شده"}
    last = bars[-1]["close"]
    piv_lows, piv_highs = [], []
    for i in range(2, len(bars) - 2):
        window = bars[i-2:i+3]
        if bars[i]["low"] <= min(x["low"] for j, x in enumerate(window) if j != 2):
            piv_lows.append((i, bars[i]["low"]))
        if bars[i]["high"] >= max(x["high"] for j, x in enumerate(window) if j != 2):
            piv_highs.append((i, bars[i]["high"]))
    supports = [x for x in (static_supports or []) if isinstance(x, dict)
                and isinstance(x.get("price"), (int, float)) and 0 < x["price"] < last]
    if not supports:
        # Build a conservative static support from repeated confirmed pivot lows.
        for idx, price in piv_lows:
            if price < last and sum(abs(p-price)/price <= 0.012 for _, p in piv_lows) >= 2:
                supports.append({"price": price, "touches": sum(
                    abs(p-price)/price <= 0.012 for _, p in piv_lows)})
    if len(piv_lows) < 2 or len(piv_highs) < 1 or not supports:
        return {"available": True, "confluence": False, "reason": "پیوت یا حمایت استاتیک کافی نیست",
                "lastClose": last, "staticSupportCount": len(supports)}
    low_idx, low_price = piv_lows[-1]
    prior_highs = [(i, p) for i, p in piv_highs if i > low_idx]
    if not prior_highs:
        prior_highs = piv_highs[-1:]
    high_idx, high_price = prior_highs[-1]
    if high_price <= low_price:
        return {"available": True, "confluence": False, "reason": "دامنه موج معتبر برای فیبوناچی پیدا نشد"}
    # Uptrend support line projected from the two most recent confirmed rising lows.
    trendline = None
    (i1, p1), (i2, p2) = piv_lows[-2:]
    if i2 > i1 and p2 > p1:
        trendline = p2 + (p2-p1) / (i2-i1) * (len(bars)-1-i2)
        if trendline <= 0 or trendline >= last:
            trendline = None
    fibs = [high_price - (high_price-low_price)*ratio for ratio in (0.382, 0.5, 0.618)]
    candidates = []
    if trendline is not None:
        for support in supports:
            for fib in fibs:
                center = (trendline + support["price"] + fib) / 3
                spread = (max(trendline, support["price"], fib) -
                          min(trendline, support["price"], fib)) / center
                if spread <= 0.025:
                    candidates.append((spread, center, trendline, support["price"], fib))
    if not candidates:
        return {
            "available": True, "confluence": False, "lastClose": last,
            "trendlineSupport": round(trendline, 4) if trendline else None,
            "staticSupports": supports[:3],
            "fibLevels": [round(x, 4) for x in fibs],
            "reason": "هم‌پوشانی سه‌گانه حمایت‌ها در تلورانس ۲.۵٪ پیدا نشد",
        }
    spread, center, line, static, fib = min(candidates, key=lambda x: x[0])
    distance = abs(last-center)/last*100
    return {
        "available": True, "confluence": True, "zoneLow": round(min(line, static, fib), 4),
        "zoneHigh": round(max(line, static, fib), 4), "center": round(center, 4),
        "trendlineSupport": round(line, 4), "staticSupport": round(static, 4),
        "fibonacciSupport": round(fib, 4), "spreadPct": round(spread*100, 3),
        "distancePct": round(distance, 3), "nearZone": distance <= 3,
        "lastClose": last, "swingLow": low_price, "swingHigh": high_price,
    }


def validate_adjusted_history(candles, market_date, min_count=50, max_age_days=4):
    bars = valid_bars(candles)
    if len(bars) < min_count:
        return False, "adjusted history has fewer than {} valid complete bars".format(min_count)
    dates = [x["time"] for x in bars]
    if len(set(dates)) != len(dates):
        return False, "adjusted history contains duplicate dates"
    try:
        target = datetime.strptime(str(market_date), "%Y-%m-%d").date()
        latest = datetime.strptime(dates[-1], "%Y-%m-%d").date()
    except ValueError:
        return False, "invalid market date"
    age = (target-latest).days
    if age < 0 or age > max_age_days:
        return False, "adjusted history is stale or from the future"
    return True, "valid adjusted OHLC history"
