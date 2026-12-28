#!/usr/bin/env python3
"""Fetch public Agah market snapshots and publish same-origin JSON for GitHub Pages."""
import json
import os
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from curl_cffi import requests

BASE = "https://research.agah.com/backend"
URLS = {
    "market": BASE + "/market/instrumentInfo",
    "summary": BASE + "/landing/baseInfo",
    "catalog": BASE + "/stock/all",
    "screener_meta": BASE + "/stockScreener/baseInfo",
    "screener_data": BASE + "/stockScreener/data",
}
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://research.agah.com/",
    "Origin": "https://research.agah.com",
}
OUT = Path("data/market.json")

def get_json(session, name, url, params=None):
    response = session.get(url, headers=HEADERS, params=params, timeout=30)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("isSuccess") is not True:
        raise RuntimeError(f"{name}: API did not return isSuccess=true")
    data = payload.get("data")
    if data is None:
        raise RuntimeError(f"{name}: missing data field")
    return data


def get_tsetmc_candles(session, symbol, isin, limit=120):
    """Fetch daily OHLCV from TSETMC CDN, matching the search result to the Agah ISIN."""
    from urllib.parse import quote

    base = "https://cdn.tsetmc.com/api"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
        "Accept": "application/json,text/plain,*/*",
        "Referer": "https://www.tsetmc.com/",
        "Origin": "https://www.tsetmc.com",
    }

    search_url = base + "/Instrument/GetInstrumentSearch/" + quote(str(symbol), safe="")
    search_response = session.get(search_url, headers=headers, timeout=5)
    search_response.raise_for_status()
    search_payload = search_response.json()
    matches = search_payload.get("instrumentSearch") or []
    exact = [x for x in matches if str(x.get("cIsin") or "").upper() == str(isin).upper()]
    if not exact:
        exact = [x for x in matches if str(x.get("lVal18AFC") or "").strip() == str(symbol).strip()]
    if not exact:
        raise RuntimeError("نماد در جستجوی TSETMC با ISIN/نام دقیق تطبیق داده نشد")
    ins_code = exact[0].get("insCode")
    if not ins_code:
        raise RuntimeError("InsCode در پاسخ جستجوی TSETMC موجود نیست")

    chart_url = base + "/ClosingPrice/GetChartData/" + str(ins_code) + "/D"
    chart_response = session.get(chart_url, headers=headers, timeout=8)
    chart_response.raise_for_status()
    chart_payload = chart_response.json()
    records = chart_payload.get("closingPriceChartData") or []
    if not isinstance(records, list) or not records:
        raise RuntimeError("TSETMC ChartData داده روزانه برنگرداند")

    def number(record, *keys):
        for key in keys:
            value = record.get(key)
            if value is not None and value != "":
                try:
                    return float(value)
                except (TypeError, ValueError):
                    continue
        return None

    candles = []
    for record in records:
        day = record.get("dEven") or record.get("date")
        if day is None:
            continue
        day_text = str(day)
        if len(day_text) == 8 and day_text.isdigit():
            day_text = day_text[:4] + "-" + day_text[4:6] + "-" + day_text[6:8]
        op = number(record, "pFirst", "priceFirst", "open")
        hi = number(record, "pMax", "priceMax", "high")
        lo = number(record, "pMin", "priceMin", "low")
        close = number(record, "pClosing", "closingPrice", "close", "pDrCotVal")
        volume = number(record, "qTotTran5J", "tradeVolume", "volume", "zTotTran")
        value = number(record, "qTotCap", "tradeValue", "value")
        # Support/resistance requires genuine OHLC. Reject incomplete bars;
        # never manufacture open/high/low from the close.
        if None in (op, hi, lo, close) or lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        candles.append({
            "time": day_text, "open": op, "high": hi, "low": lo,
            "close": close, "volume": volume, "value": value,
        })

    candles.sort(key=lambda x: x["time"])
    return candles[-limit:]



TINDEX_SLUG_OVERRIDES = {"فنقره": "نقره", "ونگین": "گنگین", "فساپ": "فپوشش"}


def get_tindex_candles(session, symbol, market_date, limit=260):
    """Fetch complete daily OHLC bars from Tindex's public TSETMC chart proxy."""
    from urllib.parse import quote

    slug = TINDEX_SLUG_OVERRIDES.get(str(symbol), str(symbol).replace(" ", "-"))
    encoded = quote(slug, safe="")
    url = f"https://tindex.app/_data/stock-market/symbol/{encoded}/candles?range=1y&interval=daily"
    headers = {
        "Accept": "application/json",
        "Origin": "https://tindex.app",
        "Referer": f"https://tindex.app/en/stocks/{encoded}/chart/",
    }
    response = session.get(url, headers=headers, timeout=12)
    response.raise_for_status()
    payload = response.json()
    if not payload.get("success"):
        raise RuntimeError(payload.get("message") or "Tindex candles unavailable")
    data = payload.get("data") or {}
    ts = data.get("t") or []
    arrays = [data.get(k) or [] for k in ("o", "h", "l", "c")]
    n = min([len(ts)] + [len(a) for a in arrays]) if ts else 0
    if n < 50:
        raise RuntimeError(f"Only {n} raw daily bars")
    days = [int(ts[0])]
    for delta in ts[1:n]:
        days.append(days[-1] + int(delta))
    partial = data.get("partial") or []
    if len(partial) == n and all(isinstance(x, bool) for x in partial):
        partial_indices = {i for i, flag in enumerate(partial) if flag}
    else:
        partial_indices = {int(x) for x in partial if isinstance(x, (int, float))}
    epoch = datetime(1970, 1, 1).date()
    candles = []
    for i in range(n):
        op, hi, lo, close = (float(a[i]) for a in arrays)
        if min(op, hi, lo, close) <= 0 or lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        day = (epoch + timedelta(days=days[i])).isoformat()
        candles.append({
            "time": day, "open": op, "high": hi, "low": lo, "close": close,
            "volume": None, "value": None, "partial": i in partial_indices,
        })
    if len(candles) < 50:
        raise RuntimeError(f"Only {len(candles)} complete OHLC bars")
    if candles[-1]["time"] != market_date:
        raise RuntimeError(f"Latest candle date {candles[-1]['time']} does not match market date {market_date}")
    return candles[-limit:]



def normalize_ticker(value):
    return str(value or "").strip().replace("ي", "ی").replace("ك", "ک").replace(" ", "")


def get_tsetmc_inscode(session, symbol, expected_isin=None):
    """Resolve the exact TSETMC InsCode from the public instrument search endpoint."""
    from urllib.parse import quote
    query = quote(str(symbol), safe="")
    url = f"https://cdn.tsetmc.com/api/Instrument/GetInstrumentSearch/{query}"
    response = session.get(url, headers={
        "Accept": "application/json, text/plain, */*",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
        "Referer": "https://old.tsetmc.com/",
    }, timeout=8)
    response.raise_for_status()
    rows = response.json().get("instrumentSearch") or []
    exact = [r for r in rows if normalize_ticker(r.get("lVal18AFC")) == normalize_ticker(symbol)]
    if expected_isin:
        exact = [r for r in exact if str(r.get("cIsin") or "").upper() == str(expected_isin).upper()] or exact
    codes = {str(r.get("insCode")) for r in exact if str(r.get("insCode") or "").isdigit()}
    if len(codes) != 1:
        raise RuntimeError(f"Exact TSETMC InsCode not resolved for {symbol}; matches={len(codes)}")
    return codes.pop()


def get_tsetmc_intraday_candles(session, symbol, isin, market_date):
    """Aggregate official TSETMC trade ticks into 45m, 15m and 5m OHLC bars."""
    ins_code = get_tsetmc_inscode(session, symbol, isin)
    date_key = str(market_date).replace("-", "")
    url = f"https://cdn.tsetmc.com/api/Trade/GetTradeHistory/{ins_code}/{date_key}/false"
    response = session.get(url, headers={
        "Accept": "application/json, text/plain, */*",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
        "Referer": "https://old.tsetmc.com/",
    }, timeout=12)
    response.raise_for_status()
    ticks = response.json().get("tradeHistory") or []
    active = []
    for tick in ticks:
        try:
            if tick.get("canceled") in (True, 1, "1", "true", "True"):
                continue
            raw_time = int(tick.get("hEven") or 0)
            hh, mm, ss = raw_time // 10000, (raw_time // 100) % 100, raw_time % 100
            if hh < 8 or hh > 13 or mm > 59 or ss > 59:
                continue
            price = float(tick.get("pTran") or 0)
            volume = int(float(tick.get("qTitTran") or 0))
            if price <= 0 or volume <= 0:
                continue
            active.append((hh * 60 + mm, ss, int(tick.get("nTran") or 0), price, volume))
        except (TypeError, ValueError):
            continue
    if not active:
        raise RuntimeError("TSETMC tick history is empty; current-day ticks may publish after end-of-day processing")
    active.sort(key=lambda x: (x[0], x[1], x[2]))
    frames = {}
    from datetime import timezone, timedelta
    iran_tz = timezone(timedelta(hours=3, minutes=30))
    for interval, minutes in (("45m", 45), ("15m", 15), ("5m", 5)):
        grouped = {}
        for minute, second, trade_no, price, volume in active:
            bucket = (minute // minutes) * minutes
            key = bucket
            if key not in grouped:
                grouped[key] = {"open": price, "high": price, "low": price, "close": price,
                                "volume": volume, "tradeCount": 1}
            else:
                bar = grouped[key]
                bar["high"] = max(bar["high"], price)
                bar["low"] = min(bar["low"], price)
                bar["close"] = price
                bar["volume"] += volume
                bar["tradeCount"] += 1
        bars = []
        for bucket, values in sorted(grouped.items()):
            hh, mm = divmod(bucket, 60)
            stamp = datetime.fromisoformat(str(market_date)).replace(
                hour=hh, minute=mm, second=0, tzinfo=iran_tz)
            bars.append({"time": stamp.isoformat(), **values, "partial": False})
        frames[interval] = bars
    return ins_code, len(active), frames


def analyze_intraday(candles, interval):
    bars = [c for c in candles if not c.get("partial") and
            all(isinstance(c.get(k), (int, float)) and c[k] > 0 for k in ("open", "high", "low", "close"))]
    minimum = 5 if interval == "45m" else 9 if interval == "15m" else 5
    if len(bars) < minimum:
        return {"available": False, "pass": False,
                "reason": f"برای {interval} حداقل {minimum} کندل کامل لازم است",
                "candleCount": len(bars)}
    closes = [float(c["close"]) for c in bars]
    last, prev = bars[-1], bars[-2]
    period = 5 if interval == "45m" else 9 if interval == "15m" else 5
    average = sum(closes[-period:]) / period
    bullish = float(last["close"]) > float(last["open"])
    if interval == "45m":
        passed = closes[-1] > average and closes[-1] >= closes[-2]
        reason = "جهت ۴۵ دقیقه‌ای صعودی است" if passed else "قیمت بالای میانگین کوتاه‌مدت و تثبیت صعودی ندارد"
    elif interval == "15m":
        passed = closes[-1] > average and bullish and closes[-1] >= closes[-2]
        reason = "تأیید ۱۵ دقیقه‌ای برقرار است" if passed else "تثبیت و کندل صعودی ۱۵ دقیقه‌ای تأیید نشد"
    else:
        breakout = float(last["close"]) > float(prev["high"])
        passed = bullish and (breakout or (closes[-1] > average and closes[-1] > closes[-2]))
        reason = "تریگر ۵ دقیقه‌ای فعال است" if passed else "تریگر ورود ۵ دقیقه‌ای فعال نشده"
    return {
        "available": True, "pass": bool(passed), "reason": reason,
        "candleCount": len(bars), "lastTime": last.get("time"),
        "lastClose": closes[-1], "smaShort": average,
        "bullishCandle": bullish,
    }


def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2 / (period + 1)
    out = sum(values[:period]) / period
    for value in values[period:]:
        out = value * alpha + out * (1 - alpha)
    return out


def support_resistance(candles, max_levels=3):
    """Find clustered pivot zones from complete daily OHLC candles only."""
    bars = [c for c in candles if all(isinstance(c.get(k), (int, float)) and c.get(k) > 0
                                      for k in ("open", "high", "low", "close"))
            and c["low"] <= min(c["open"], c["close"]) <= max(c["open"], c["close"]) <= c["high"]]
    if len(bars) < 20:
        return {"available": False, "reason": "کمتر از ۲۰ کندل کامل OHLC"}

    recent = bars[-80:]
    last = float(recent[-1]["close"])
    pivots = []
    # Two candles on either side confirm a local swing point.
    for i in range(2, len(recent) - 2):
        window = recent[i-2:i+3]
        hi = float(recent[i]["high"])
        lo = float(recent[i]["low"])
        if hi >= max(float(x["high"]) for j, x in enumerate(window) if j != 2):
            pivots.append((hi, "resistance", i))
        if lo <= min(float(x["low"]) for j, x in enumerate(window) if j != 2):
            pivots.append((lo, "support", i))

    def cluster(kind):
        values = sorted([(p, i) for p, k, i in pivots if k == kind], key=lambda x: x[0])
        groups = []
        for price, idx in values:
            if not groups or abs(price - groups[-1]["mean"]) / groups[-1]["mean"] > 0.012:
                groups.append({"prices": [price], "indices": [idx], "mean": price})
            else:
                g = groups[-1]
                g["prices"].append(price)
                g["indices"].append(idx)
                g["mean"] = sum(g["prices"]) / len(g["prices"])
        result = []
        for g in groups:
            level = sum(g["prices"]) / len(g["prices"])
            if kind == "support" and level < last:
                result.append({"price": round(level, 2), "touches": len(g["prices"]),
                               "distancePct": round((last-level)*100/last, 2),
                               "strength": min(100, 35 + 15*len(g["prices"]) + max(g["indices"])*0.25)})
            elif kind == "resistance" and level > last:
                result.append({"price": round(level, 2), "touches": len(g["prices"]),
                               "distancePct": round((level-last)*100/last, 2),
                               "strength": min(100, 35 + 15*len(g["prices"]) + max(g["indices"])*0.25)})
        result.sort(key=lambda x: x["distancePct"])
        return result[:max_levels]

    return {"available": True, "lastClose": last, "lookback": len(recent),
            "supports": cluster("support"), "resistances": cluster("resistance")}


def technical_analysis(candles, relative_volume=None):
    # Score-based daily setup: trend, structure, momentum, volume and candle quality.
    bars = [c for c in candles if all(isinstance(c.get(k), (int, float)) and c.get(k) > 0
                                     for k in ("open", "high", "low", "close"))
            and c["low"] <= min(c["open"], c["close"]) <= max(c["open"], c["close"]) <= c["high"]]
    if len(bars) < 50:
        return {"available": False, "reason": "برای ارزیابی معتبر حداقل ۵۰ کندل کامل OHLC لازم است"}
    closes = [float(c["close"]) for c in bars]
    vols = [float(c["volume"]) for c in bars if isinstance(c.get("volume"), (int, float)) and c["volume"] > 0]
    lastbar = bars[-1]
    last = closes[-1]
    sma20 = sum(closes[-20:]) / 20
    sma50 = sum(closes[-50:]) / 50
    sma20_prev = sum(closes[-21:-1]) / 20
    vol_avg20 = sum(vols[-21:-1]) / 20 if len(vols) >= 21 else None
    relvol = (vols[-1] / vol_avg20 if vol_avg20 and vol_avg20 > 0 else
              float(relative_volume) if isinstance(relative_volume, (int, float)) and relative_volume > 0 else None)

    changes = [closes[i] - closes[i-1] for i in range(1, len(closes))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]
    avg_gain = sum(gains[:14]) / 14
    avg_loss = sum(losses[:14]) / 14
    for gain, loss in zip(gains[14:], losses[14:]):
        avg_gain = (avg_gain * 13 + gain) / 14
        avg_loss = (avg_loss * 13 + loss) / 14
    rsi = 100 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)

    ema12, ema26 = ema(closes, 12), ema(closes, 26)
    macd_line = ema12 - ema26 if ema12 is not None and ema26 is not None else None
    macd_series = []
    for i in range(26, len(closes) + 1):
        a, b = ema(closes[:i], 12), ema(closes[:i], 26)
        if a is not None and b is not None:
            macd_series.append(a-b)
    signal = ema(macd_series, 9) if len(macd_series) >= 9 else None

    # Wilder ADX(14): trend strength, independent of direction.
    trs, plus_dms, minus_dms = [], [], []
    for i in range(1, len(bars)):
        cur, prev = bars[i], bars[i-1]
        up = float(cur["high"]) - float(prev["high"])
        down = float(prev["low"]) - float(cur["low"])
        plus_dms.append(up if up > down and up > 0 else 0.0)
        minus_dms.append(down if down > up and down > 0 else 0.0)
        trs.append(max(float(cur["high"])-float(cur["low"]),
                       abs(float(cur["high"])-float(prev["close"])),
                       abs(float(cur["low"])-float(prev["close"]))))
    tr_s, pdm_s, mdm_s = sum(trs[:14]), sum(plus_dms[:14]), sum(minus_dms[:14])
    dx_values = []
    for i in range(14, len(trs)):
        if i > 14:
            j = i - 1
            tr_s = tr_s - tr_s/14 + trs[j]
            pdm_s = pdm_s - pdm_s/14 + plus_dms[j]
            mdm_s = mdm_s - mdm_s/14 + minus_dms[j]
        pdi = 100*pdm_s/tr_s if tr_s else 0
        mdi = 100*mdm_s/tr_s if tr_s else 0
        dx_values.append(100*abs(pdi-mdi)/(pdi+mdi) if pdi+mdi else 0)
    adx = sum(dx_values[-14:])/14 if len(dx_values) >= 14 else None

    high20 = max(float(c["high"]) for c in bars[-21:-1])
    low20 = min(float(c["low"]) for c in bars[-21:-1])
    weekly_bars = []
    for candle in bars:
        try:
            dt = datetime.strptime(str(candle["time"])[:10], "%Y-%m-%d").date()
            iso = dt.isocalendar()
            week_key = (iso.year, iso.week)
        except Exception:
            continue
        if weekly_bars and weekly_bars[-1][0] == week_key:
            weekly_bars[-1] = (week_key, float(candle["close"]))
        else:
            weekly_bars.append((week_key, float(candle["close"])))
    weekly_closes = [x[1] for x in weekly_bars]
    weekly_sma10 = sum(weekly_closes[-10:]) / 10 if len(weekly_closes) >= 10 else None
    weekly_sma20 = sum(weekly_closes[-20:]) / 20 if len(weekly_closes) >= 20 else None
    weekly_trend_pass = bool(weekly_sma10 is not None and weekly_sma20 is not None
                             and weekly_closes[-1] > weekly_sma10 > weekly_sma20)
    weekly_change4w = ((weekly_closes[-1] / weekly_closes[-5] - 1) * 100
                       if len(weekly_closes) >= 5 and weekly_closes[-5] else None)

    candle_range = float(lastbar["high"]) - float(lastbar["low"])
    close_location = ((last - float(lastbar["low"])) / candle_range) if candle_range > 0 else 0
    bullish_candle = last > float(lastbar["open"]) and close_location >= 0.65
    breakout = last > high20
    near_ma20 = abs(last / sma20 - 1) <= 0.025 if sma20 else False
    rebound = near_ma20 and bullish_candle and relvol is not None and relvol >= 1.2
    breakout_confirmed = breakout and bullish_candle and relvol is not None and relvol >= 1.5
    entry_trigger = breakout_confirmed or rebound

    trend_points = (12 if last > sma20 else 0) + (8 if sma20 > sma50 else 0) + (5 if sma20 > sma20_prev else 0)
    structure_points = (10 if last > sma50 else 0) + (10 if last > high20 else 0)
    momentum_points = (10 if macd_line is not None and signal is not None and macd_line > signal else 0) + (10 if 50 <= rsi <= 70 else 0)
    volume_points = 15 if relvol is not None and relvol >= 1.5 else (8 if relvol is not None and relvol >= 1.2 else 0)
    candle_points = 10 if bullish_candle else 0
    adx_points = 10 if adx is not None and adx >= 20 else 0
    score = trend_points + structure_points + momentum_points + volume_points + candle_points + adx_points
    trend_ok = last > sma20 and sma20 > sma50
    macd_bullish = macd_line is not None and signal is not None and macd_line > signal
    momentum_ok = 45 <= rsi <= 70
    trend_strength_ok = adx is not None and adx >= 18
    technical_pass = trend_ok and score >= 70 and macd_bullish and momentum_ok and trend_strength_ok
    final_pass = technical_pass and score >= 75 and last > sma50 and entry_trigger and weekly_trend_pass
    return {
        "available": True, "candleCount": len(bars), "lastClose": last,
        "sma20": sma20, "sma50": sma50, "rsi14": rsi,
        "macd": macd_line, "macdSignal": signal, "high20Previous": high20,
        "volumeAvg20": vol_avg20, "relativeVolume20": relvol if vol_avg20 is not None else None,
        "relativeVolume30": relvol,
        "closeLocation": close_location, "bullishCandle": bullish_candle, "adx14": adx,
        "weeklySma10": weekly_sma10, "weeklySma20": weekly_sma20,
        "weeklyTrendPass": weekly_trend_pass, "weeklyChange4wPct": weekly_change4w,
        "breakout20": breakout, "breakoutConfirmed": breakout_confirmed,
        "pullbackRebound": rebound, "entryTrigger": entry_trigger,
        "score": score, "trendPoints": trend_points, "structurePoints": structure_points,
        "momentumPoints": momentum_points, "volumePoints": volume_points,
        "candlePoints": candle_points, "adxPoints": adx_points,
        "aboveSma20": last > sma20, "aboveSma50": last > sma50,
        "bullishMa": sma20 > sma50,
        "macdBullish": macd_line is not None and signal is not None and macd_line > signal,
        "technicalPass": technical_pass, "finalPass": final_pass,
    }

SECTOR_INDEX_MAP = {
    "01": "tse-sector-agriculture",
    "13": "tse-sector-metal-ore-mining",
    "23": "tse-sector-petroleum-products",
    "25": "tse-sector-rubber-and-plastic",
    "27": "tse-sector-base-metals",
    "28": "tse-sector-fabricated-metal-products",
    "29": "tse-sector-machinery-and-equipment",
    "31": "tse-sector-electrical-machinery",
    "34": "tse-sector-automotive-and-parts",
    "38": "tse-sector-sugar",
    "39": "tse-sector-industrial-conglomerates",
    "40": "tse-sector-utilities",
    "42": "tse-sector-food-and-beverage",
    "43": "tse-sector-pharmaceuticals",
    "44": "tse-sector-chemicals",
    "49": "tse-sector-other-non-metallic-minerals",
    "53": "tse-sector-cement-lime-gypsum",
    "54": "tse-sector-other-non-metallic-minerals",
    "56": "tse-sector-investment-companies",
    "57": "tse-sector-banks",
    "58": "tse-sector-other-financial-intermediation",
    "60": "tse-sector-transport-and-logistics",
    "61": "tse-sector-transport-and-logistics",
    "64": "tse-sector-transport-and-logistics",
    "66": "tse-sector-insurance-and-pension",
    "67": "tse-sector-financial-auxiliary-services",
    "68": "tse-sector-etf",
    "70": "tse-sector-real-estate-development",
    "72": "tse-sector-computer-services",
    "77": "tse-sector-other-financial-intermediation",
}


def index_technical(history):
    points = [float(x) for x in (history or {}).get("points", [])
              if isinstance(x, (int, float)) and float(x) > 0]
    if len(points) < 50:
        return {"available": False, "reason": "کمتر از ۵۰ نقطه تاریخچه شاخص"}
    current = (history or {}).get("current") or {}
    updated = current.get("updated_at")
    age_days = None
    if updated:
        try:
            stamp = datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            age_days = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).total_seconds() / 86400
        except Exception:
            pass
    if age_days is not None and age_days > 5:
        return {"available": False, "reason": "تاریخچه شاخص بیش از ۵ روز به‌روز نشده", "ageDays": round(age_days, 1)}
    last = points[-1]
    sma20 = sum(points[-20:]) / 20
    sma50 = sum(points[-50:]) / 50
    change5 = (last / points[-6] - 1) * 100 if len(points) >= 6 and points[-6] else None
    change20 = (last / points[-21] - 1) * 100 if len(points) >= 21 and points[-21] else None
    return {
        "available": True, "count": len(points), "last": last,
        "sma20": sma20, "sma50": sma50,
        "change5dPct": change5, "change20dPct": change20,
        "trendPass": last > sma20 and sma20 > sma50,
        "updatedAt": updated, "source": (history or {}).get("source", "Tindex"),
    }


def build_market_context(indices):
    histories = (indices or {}).get("marketIndices") or {}
    stats = {slug: index_technical(data) for slug, data in histories.items()}
    keys = ["TEDPIX", "TEDPIX-EQUAL-WEIGHT", "IFB-INDEX"]
    available = [stats[k] for k in keys if k in stats and stats[k].get("available")]
    bullish = sum(1 for x in available if x.get("trendPass") and (x.get("change5dPct") or 0) > 0)
    regime = "bullish" if bullish >= 2 else ("neutral" if bullish == 1 else "bearish")
    return {
        "available": len(available) >= 2,
        "availableIndices": len(available),
        "bullishIndices": bullish,
        "regime": regime if len(available) >= 2 else "insufficient-data",
        "pass": len(available) >= 2 and bullish >= 2,
        "indices": stats,
        "source": "Tindex index history",
    }


def build_sector_context(market, screener, indices, market_change_today=None):
    by_isin = {str(x.get("InstrumentIsin")): x for x in screener if x.get("InstrumentIsin")}
    peers = {}
    for row in market:
        isin = str(row.get("instrumentIsin") or "")
        sr = by_isin.get(isin) or {}
        code = str(sr.get("SectorCode") or "").strip()
        if not code:
            continue
        group = peers.setdefault(code, {"returns": [], "positive": 0, "netFlow": 0.0, "count": 0})
        change = row.get("lastPriceChangePercent")
        flow = row.get("maximumCashFlow")
        if isinstance(change, (int, float)):
            group["returns"].append(float(change))
            group["count"] += 1
            if change > 0:
                group["positive"] += 1
        if isinstance(flow, (int, float)):
            group["netFlow"] += float(flow)

    peer_stats = {}
    for code, item in peers.items():
        n = item["count"]
        avg = sum(item["returns"]) / n if n else None
        breadth = item["positive"] * 100 / n if n else None
        peer_stats[code] = {
            "memberCount": n, "averageChangePct": avg,
            "positiveBreadthPct": breadth, "netFlow": item["netFlow"],
            "peerPass": bool(n >= 3 and avg is not None and avg > 0 and (market_change_today is None or avg > market_change_today) and breadth is not None and breadth >= 55 and item["netFlow"] > 0),
        }

    histories = (indices or {}).get("sectorIndices") or {}
    index_stats = {slug: index_technical(data) for slug, data in histories.items()}
    return by_isin, peer_stats, index_stats


def get_industry_context(isin, screener_by_isin, peer_stats, sector_index_stats, market_context=None):
    row = screener_by_isin.get(str(isin)) or {}
    code = str(row.get("SectorCode") or "").strip()
    slug = SECTOR_INDEX_MAP.get(code)
    index = sector_index_stats.get(slug) if slug else None
    peer = peer_stats.get(code) if code else None
    market_index = ((market_context or {}).get("indices") or {}).get("TEDPIX") or {}
    market_5d = market_index.get("change5dPct")
    relative_strength = ((index or {}).get("change5dPct") - market_5d) if index and index.get("available") and market_5d is not None and index.get("change5dPct") is not None else None
    if index and index.get("available"):
        passed = bool(index.get("trendPass") and ((relative_strength > 0) if relative_strength is not None else (index.get("change5dPct") or 0) > 0))
        source = "Tindex sector index"
        label = slug
    else:
        passed = bool(peer and peer.get("peerPass"))
        source = "Agah peer breadth"
        label = "گروه هم‌صنعت " + code if code else "صنعت نامشخص"
    return {
        "available": bool((index and index.get("available")) or (peer and peer.get("memberCount", 0) >= 3)),
        "sectorCode": code or None, "indexSlug": slug,
        "pass": passed, "source": source, "label": label,
        "relativeStrength5dPct": relative_strength,
        "index": index, "peer": peer,
    }

def main():
    session = requests.Session(impersonate="chrome")
    market = get_json(session, "market", URLS["market"])
    summary = get_json(session, "summary", URLS["summary"])
    catalog = get_json(session, "catalog", URLS["catalog"])
    screener_meta = get_json(session, "screener_meta", URLS["screener_meta"])
    screener_rows = get_json(session, "screener_data", URLS["screener_data"])

    if not isinstance(market, list) or len(market) < 500:
        raise RuntimeError(f"Unexpected market row count: {len(market) if isinstance(market, list) else type(market)}")
    if not isinstance(summary, dict) or not isinstance(catalog, list):
        raise RuntimeError("Unexpected summary or catalog schema")
    if not isinstance(screener_meta, dict) or not isinstance(screener_meta.get("columns"), list) or not isinstance(screener_rows, list):
        raise RuntimeError("Unexpected stock screener schema")

    column_names = {str(c["id"]): c["name"] for c in screener_meta["columns"] if "id" in c and "name" in c}
    screen_fields = {
        "Symbol", "CompanyName", "InstrumentIsin", "IndustryCode", "SectorCode", "PToE", "Eps", "Roe",
        "IndividualBuyMinusSellPerCapital", "IndividualBuyPerCapita", "IndividualSellPerCapita",
        "CustomerPowerByFormula", "SuspiciousValue", "MaximumCashFlow", "LastPrice", "TradeQuantity", "TradeCapital",
        "ReturnOf30DaysAgo", "ReturnOf365DaysAgo", "LastTradeDateTime",
    }
    screener = [
        {column_names.get(str(k), str(k)): v for k, v in row.items()
         if column_names.get(str(k), str(k)) in screen_fields}
        for row in screener_rows if isinstance(row, dict)
    ]

    counts = {}
    for row in market:
        if isinstance(row, dict):
            key = str(row.get("marketName") or "نامشخص")
            counts[key] = counts.get(key, 0) + 1

    # Fetch 30-day traded-value averages only for preliminary X2 candidates.
    sector_pes = {}
    for row in screener:
        sector = row.get("SectorCode")
        pe = row.get("PToE")
        if sector and isinstance(pe, (int, float)) and pe > 0:
            sector_pes.setdefault(str(sector), []).append(float(pe))
    sector_averages = {}
    for sector, values in sector_pes.items():
        sector_averages[sector] = sum(values) / len(values)

    prelim = [
        row for row in screener
        if isinstance(row.get("PToE"), (int, float))
        and 0 < row["PToE"] < 12
        and row.get("SectorCode") is not None
        and row["PToE"] < sector_averages.get(str(row["SectorCode"]), float("inf"))
        and (row.get("MaximumCashFlow") or 0) > 0
        and (row.get("CustomerPowerByFormula") or 0) >= 1.5
        and (row.get("SuspiciousValue") or 0) >= 2
    ]
    trade_dates = [str(row.get("LastTradeDateTime", ""))[:10] for row in screener if row.get("LastTradeDateTime")]
    market_date = max(trade_dates) if trade_dates else datetime.now().date().isoformat()
    live_candles_by_isin = {}
    for row in prelim:
        isin = row.get("InstrumentIsin")
        symbol = row.get("Symbol")
        if not isin or not symbol:
            continue
        try:
            live_candles_by_isin[isin] = get_tindex_candles(session, symbol, market_date)
            time.sleep(0.2)
        except Exception as exc:
            print("LIVE_CANDLE_ERROR", symbol, str(exc)[:180])

    detail_stats = {}
    for row in prelim:
        isin = row.get("InstrumentIsin")
        if not isin:
            continue
        try:
            time.sleep(0.2)
            overview = get_json(session, "stock overview " + str(isin),
                                BASE + "/stockDetails/overview", {"isin": isin})
            overview = overview if isinstance(overview, dict) else {}
            detail_stats[isin] = {
                "capitalAvg30Days": (overview.get("capitalAvg") or {}).get("capitalAvg30Days"),
                "volumeAvg30Days": (overview.get("volumeAvg") or {}).get("volumeAvg30Days"),
            }
        except Exception as exc:
            detail_stats[isin] = {"error": str(exc)}

    # Load the daily OHLC cache populated by the separate Tindex history workflow.
    candles_by_isin = {}
    technical_stats = {}
    support_resistance_by_isin = {}
    candle_status = {}
    status_path = Path("data/candles-status.json")
    if status_path.exists():
        try:
            candle_status = json.loads(status_path.read_text(encoding="utf-8"))
        except Exception:
            candle_status = {}
    indices_data = {}
    indices_path = Path("data/indices.json")
    if indices_path.exists():
        try:
            indices_data = json.loads(indices_path.read_text(encoding="utf-8"))
        except Exception:
            indices_data = {}
    if indices_data.get("marketDate") != market_date:
        indices_data = {}
    market_context = build_market_context(indices_data)
    market_change_today = (summary.get("bourseIndexToday") or {}).get("changePercent")
    screener_by_isin, sector_peer_stats, sector_index_stats = build_sector_context(market, screener, indices_data, market_change_today)

    for row in market:
        isin = row.get("instrumentIsin")
        if not isin:
            continue
        candle_path = Path("data/candles") / (str(isin) + ".json")
        candles = live_candles_by_isin.get(isin) or []
        if not candles and candle_path.exists():
            try:
                payload = json.loads(candle_path.read_text(encoding="utf-8"))
                if payload.get("marketDate") == market_date:
                    candles = payload.get("candles") or []
            except Exception:
                candles = []
        candles_by_isin[isin] = candles
        tech = technical_analysis(candles, row.get("suspiciousValue"))
        industry_context = get_industry_context(isin, screener_by_isin, sector_peer_stats, sector_index_stats, market_context)
        tech["baseTechnicalPass"] = bool(tech.get("technicalPass"))
        tech["baseFinalPass"] = bool(tech.get("finalPass"))
        tech["marketContext"] = {
            "regime": market_context.get("regime"),
            "pass": market_context.get("pass"),
            "available": market_context.get("available"),
            "bullishIndices": market_context.get("bullishIndices"),
            "availableIndices": market_context.get("availableIndices"),
        }
        tech["marketPass"] = bool(market_context.get("pass"))
        tech["industryContext"] = industry_context
        tech["industryPass"] = bool(industry_context.get("pass"))
        tech["candleFresh"] = bool(candles and candles[-1].get("time") == market_date)
        tech["tradable"] = bool((row.get("status") or {}).get("isOkToTrade"))
        tech["technicalScreenPass"] = bool(tech["baseTechnicalPass"] and tech["candleFresh"] and tech["tradable"])
        tech["finalPass"] = bool(tech.get("baseFinalPass") and tech["marketPass"] and tech["industryPass"] and tech["candleFresh"] and tech["tradable"])

        technical_stats[isin] = tech
        support_resistance_by_isin[isin] = support_resistance(candles)

    # Intraday confirmation is fetched only after a valid daily technical setup.
    # Limit requests to the strongest daily-qualified symbols to protect the public source.
    daily_qualified = []
    for row in market:
        isin = row.get("instrumentIsin")
        tech = technical_stats.get(isin) or {}
        if (tech.get("available") and tech.get("finalPass") and tech.get("entryTrigger")
                and tech.get("candleFresh") and tech.get("tradable")):
            daily_qualified.append((float(tech.get("score") or 0), row))
    daily_qualified.sort(key=lambda item: item[0], reverse=True)
    intraday_candles = {}
    intraday_attempted = 0
    intraday_supported = 0
    intraday_targets = daily_qualified[:10]
    if not intraday_targets:
        probe = next((row for row in market if row.get("symbol") == "فزر"), None)
        if probe:
            intraday_targets = [(0, probe)]
    for _, row in intraday_targets:
        isin = row.get("instrumentIsin")
        symbol = row.get("symbol") or isin
        frames = {}
        try:
            ins_code, tick_count, aggregated = get_tsetmc_intraday_candles(session, symbol, isin, market_date)
            for interval in ("45m", "15m", "5m"):
                intraday_attempted += 1
                bars = aggregated.get(interval) or []
                frames[interval] = analyze_intraday(bars, interval)
                frames[interval]["candles"] = bars
                frames[interval]["tickCount"] = tick_count
                intraday_supported += int(bool(frames[interval].get("available")))
        except Exception as exc:
            for interval in ("45m", "15m", "5m"):
                frames[interval] = {"available": False, "pass": False,
                                    "reason": str(exc)[:180], "candleCount": 0}
        intraday_candles[isin] = {
            "symbol": symbol, "insCode": ins_code if "ins_code" in locals() else None,
            "dailyConfirmed": bool((technical_stats.get(isin) or {}).get("finalPass")),
            "timeframes": frames,
        }

    fetched_at = datetime.now(timezone.utc).isoformat()
    history_path = Path("data/daily-history.json")
    if history_path.exists():
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
        except Exception:
            history = {"days": []}
    else:
        history = {"days": []}
    days = history.get("days") if isinstance(history.get("days"), list) else []
    day_record = next((d for d in days if d.get("date") == market_date), None)
    if day_record is None:
        day_record = {"date": market_date, "qualifiedIsins": [], "metrics": {}}
        days.append(day_record)

    qualified_now = {}
    for row in prelim:
        isin = row.get("InstrumentIsin")
        stats = detail_stats.get(isin) or {}
        avg_value = stats.get("capitalAvg30Days")
        if isin and isinstance(avg_value, (int, float)) and (row.get("TradeCapital") or 0) > avg_value:
            qualified_now[isin] = {
                "symbol": row.get("Symbol"),
                "pe": row.get("PToE"),
                "sectorCode": row.get("SectorCode"),
                "netFlow": row.get("MaximumCashFlow"),
                "buyerPower": row.get("CustomerPowerByFormula"),
                "volumeVs30DayAverage": row.get("SuspiciousValue"),
                "tradeValue": row.get("TradeCapital"),
                "averageTradeValue30Days": avg_value,
            }
    prior = set(day_record.get("qualifiedIsins", []))
    day_record["qualifiedIsins"] = sorted(prior | set(qualified_now))
    day_record["metrics"] = {**(day_record.get("metrics") or {}), **qualified_now}
    day_record["updatedAtUtc"] = fetched_at
    days = days[-3:]
    history = {"days": days}
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(history, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    confirmation_days = {}
    for d in days:
        for isin in d.get("qualifiedIsins", []):
            confirmation_days[isin] = confirmation_days.get(isin, 0) + 1

    output = {
        "source": "Agah public market API + Tindex chart proxy (TSETMC daily OHLC)",
        "fetchedAtUtc": fetched_at,
        "marketDate": market_date,
        "dailyHistoryDates": [d.get("date") for d in days],
        "confirmationDays": confirmation_days,
        "marketCount": len(market),
        "catalogCount": len(catalog),
        "screenerCount": len(screener),
        "marketDistribution": counts,
        "market": market,
        "summary": summary,
        "screenerColumns": screener_meta["columns"],
        "screener": screener,
        "sectorAveragePe": sector_averages,
        "detailStats": detail_stats,
        "candles": live_candles_by_isin,
        "marketContext": market_context,
        "sectorIndexStats": sector_index_stats,
        "sectorPeerStats": sector_peer_stats,
        "candleCoverage": {
            "marketSymbols": len(market),
            "symbolsWith50PlusCandles": sum(1 for cs in candles_by_isin.values() if len(cs) >= 50),
            "symbolsWith20PlusCandles": sum(1 for cs in candles_by_isin.values() if len(cs) >= 20),
            "snapshotDate": candle_status.get("marketDate"),
            "source": candle_status.get("source", "Tindex/TSETMC"),
        },
        "technicalStats": technical_stats,
        "supportResistance": support_resistance_by_isin,
        "intradayCandles": intraday_candles,
        "intradayCoverage": {
            "dailyQualifiedSymbols": len(daily_qualified),
            "symbolsRequested": len(intraday_targets),
            "intervalRequests": intraday_attempted,
            "intervalsAvailable": intraday_supported,
            "intervals": ["45m", "15m", "5m"],
            "source": "TSETMC trade ticks aggregated into 45m/15m/5m OHLC",
        },
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "fetchedAtUtc": output["fetchedAtUtc"],
        "marketCount": output["marketCount"],
        "catalogCount": output["catalogCount"],
        "screenerCount": output["screenerCount"],
        "preliminaryCandidateCount": len(prelim),
        "detailStatsCount": len(detail_stats),
        "technicalHistoryCount": sum(1 for v in technical_stats.values() if v.get("available")),
        "candleCoverage": output["candleCoverage"],
        "marketRegime": market_context.get("regime"),
        "marketPass": market_context.get("pass"),
        "industryIndexCount": sum(1 for x in sector_index_stats.values() if x.get("available")),
        "supportResistanceCount": sum(1 for v in output.get("supportResistance", {}).values() if v.get("available")),
        "technicalUnavailableCount": sum(1 for v in technical_stats.values() if not v.get("available")),
        "technicalUnavailableSample": dict(list((k, v.get("reason")) for k, v in technical_stats.items() if not v.get("available"))[:30]),
        "screenerFirst": screener[0] if screener else {},
        "screenerFieldCounts": {field: sum(1 for row in screener if row.get(field) is not None) for field in sorted(screen_fields)},
        "marketDistribution": counts,
        "bytes": OUT.stat().st_size,
    }, ensure_ascii=False))
    
if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
