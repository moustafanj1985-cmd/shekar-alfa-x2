#!/usr/bin/env python3
"""Fetch public Agah market snapshots and publish same-origin JSON for GitHub Pages."""
# Rebuild technicalStats after the daily OHLC cache is refreshed; consume the latest validated cache.
import json
import os
import sys
import time
import statistics
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from curl_cffi import requests
from candle_validation import validate_daily_cache_payload
from advanced_technical import aggregate_complete_bars, calculate_prz, monthly_heikin_ashi, validate_adjusted_history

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
PROGRESS_FILE = Path("data/collector-progress.json")

def create_session():
    """Create a browser-like curl_cffi session with optional trusted market proxy."""
    from urllib.parse import urlsplit

    session = requests.Session(impersonate="chrome")
    proxy_url = os.environ.get("MARKET_PROXY_URL", "").strip()
    if proxy_url:
        parsed = urlsplit(proxy_url)
        if parsed.scheme not in ("http", "https", "socks5", "socks5h") or not parsed.netloc:
            raise RuntimeError("MARKET_PROXY_URL must be a valid http(s) or socks5 proxy URL")
        # Never print the proxy URL: it may contain credentials.
        session.proxies.update({"http": proxy_url, "https": proxy_url})
        print("MARKET_PROXY_CONFIGURED: true", flush=True)
    else:
        print("MARKET_PROXY_CONFIGURED: false (direct connection)", flush=True)
    return session


def write_progress(stage, percent, completed=None, total=None, message=None):
    payload = {
        "stage": stage, "percent": max(0, min(100, int(percent))),
        "completed": completed, "total": total,
        "message": message or stage,
        "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
    }
    try:
        PROGRESS_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp = PROGRESS_FILE.with_suffix(".json.tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        temp.replace(PROGRESS_FILE)
    except OSError:
        pass

def get_json(session, name, url, params=None):
    """Fetch validated JSON; retry transport, transient HTTP, empty-body and JSON errors."""
    transient_statuses = {408, 425, 429, 500, 502, 503, 504}
    last_error = None

    for attempt in range(1, 4):
        response = None
        status = None
        try:
            response = session.get(
                url, headers=HEADERS, params=params, timeout=(8, 20)
            )
            status = getattr(response, "status_code", None)
            if status in transient_statuses:
                raise RuntimeError(f"transient HTTP {status}")
            if status is not None and status >= 400:
                raise RuntimeError(f"non-retryable HTTP {status}")
            response.raise_for_status()

            body = getattr(response, "text", None)
            if body is not None and not str(body).strip():
                raise ValueError("empty response body")
            payload = response.json()
            if payload is None:
                raise ValueError("empty JSON payload")
        except Exception as exc:
            last_error = exc
            retryable = (
                status in transient_statuses
                or status is None
                or (status is not None and status < 400 and isinstance(exc, ValueError))
            )
            if attempt < 3 and retryable:
                delay = (1, 2)[attempt - 1]
                print(
                    f"API_RETRY name={name} error={type(exc).__name__} "
                    f"attempt={attempt}/3 delay={delay}s",
                    flush=True,
                )
                time.sleep(delay)
                continue
            print(
                f"API_REQUEST_ERROR name={name} status={status or 'unknown'} "
                f"error={type(exc).__name__}: {str(exc)[:240]}",
                flush=True,
            )
            raise RuntimeError(
                f"{name}: request or JSON validation failed ({type(exc).__name__})"
            ) from exc

        if not isinstance(payload, dict) or payload.get("isSuccess") is not True:
            print(
                f"API_SCHEMA_ERROR name={name} payload_type={type(payload).__name__} "
                f"sample={str(payload)[:400]!r}",
                flush=True,
            )
            raise RuntimeError(f"{name}: API did not return isSuccess=true")
        data = payload.get("data")
        if data is None:
            raise RuntimeError(f"{name}: missing data field")
        return data

    raise RuntimeError(f"{name}: request failed ({type(last_error).__name__})")

def normalize_market_rows(data):
    """Accept the documented list response and common wrapped-list variants."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("items", "rows", "result", "data", "market"):
            value = data.get(key)
            if isinstance(value, list):
                print(f"MARKET_RESPONSE_NORMALIZED wrapper={key} rows={len(value)}", flush=True)
                return value
    return data




def normalize_brsapi_all_symbols(rows):
    """Map BrsApi AllSymbols rows into the dashboard's market-row schema.

    Deliberately leaves Agah-only X2 fields (cash-flow value, 30-day relative
    volume, and tradability) unset when the provider does not supply them.
    """
    import math

    if not isinstance(rows, list):
        raise RuntimeError("BrsApi AllSymbols response is not a JSON array")

    def number(row, key):
        try:
            value = float(row.get(key))
            return value if math.isfinite(value) else None
        except (TypeError, ValueError, OverflowError):
            return None

    output, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        isin = str(row.get("isin") or "").strip().upper()
        symbol = str(row.get("l18") or "").strip()
        if not isin or not symbol or isin in seen:
            continue
        last = number(row, "pl")
        close = number(row, "pc")
        if (last is None or last <= 0) and (close is None or close <= 0):
            continue
        last = last if last is not None and last > 0 else close
        close = close if close is not None and close > 0 else last

        buy_count = number(row, "Buy_CountI")
        sell_count = number(row, "Sell_CountI")
        buy_volume = number(row, "Buy_I_Volume")
        sell_volume = number(row, "Sell_I_Volume")
        buy_per_capita = (buy_volume / buy_count
                          if buy_volume is not None and buy_count and buy_count > 0 else None)
        sell_per_capita = (sell_volume / sell_count
                           if sell_volume is not None and sell_count and sell_count > 0 else None)
        buyer_power = (buy_per_capita / sell_per_capita
                       if buy_per_capita is not None and sell_per_capita
                       and sell_per_capita > 0 else None)

        seen.add(isin)
        output.append({
            "instrumentIsin": isin,
            "symbol": symbol,
            "companyName": row.get("l30"),
            "pageUrl": "/stock/" + isin,
            "icon": None,
            "marketPositionColor": "",
            "marketName": str(row.get("m") or "نامشخص"),
            "lastPrice": last,
            "lastPriceChangePercent": number(row, "plp"),
            "closingPriceToday": close,
            "closingPriceTodayChangePercent": number(row, "pcp"),
            "firstPrice": number(row, "pf"),
            "minPrice": number(row, "pmin"),
            "maxPrice": number(row, "pmax"),
            "affect": None,
            "tradeCapital": number(row, "tval"),
            "tradeQuantity": number(row, "tvol"),
            "tradeCount": number(row, "tno"),
            "marketCapital": number(row, "mv"),
            "floatingStocksPercent": number(row, "ff"),
            "eps": number(row, "eps"),
            "pe": number(row, "pe"),
            "sectorCode": str(row.get("cs_id") or ""),
            "sectorName": row.get("cs"),
            "individualBuyPerCapita": buy_per_capita,
            "individualSellPerCapita": sell_per_capita,
            "individualBuyMinusSellVolume": (
                buy_volume - sell_volume
                if buy_volume is not None and sell_volume is not None else None
            ),
            "customerPowerByFormula": buyer_power,
            "dataTime": row.get("time"),
            "queueValue": None,
            "queueVolume": None,
            "queueType": None,
            "maximumCashFlow": None,
            "suspiciousValue": None,
            "status": {
                "shortStatusTitle": "نامشخص",
                "isOkToTrade": None,
                "title": "وضعیت مجاز بودن از این endpoint دریافت نمی‌شود",
                "color": "Gray",
            },
        })
    if len(output) < 500:
        raise RuntimeError(f"BrsApi AllSymbols returned only {len(output)} valid unique symbols")
    return output


def fetch_brsapi_all_symbols(session, cache_seconds=3600):
    """Fetch whole-market quotes once per cache window; never expose the API key."""

    api_key = (os.environ.get("BRS_API_KEY", "").strip() or "FreeSV0E1LSgB9RDjuf0QorSLViX8pPG")
    if not api_key:
        raise RuntimeError("BRS_API_KEY is not configured")

    cache_path = Path("data/brsapi-all-symbols-cache.json")
    now = datetime.now(timezone.utc)
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            fetched = datetime.fromisoformat(str(cached.get("fetchedAtUtc", "")).replace("Z", "+00:00"))
            age = (now - fetched.astimezone(timezone.utc)).total_seconds()
            cached_rows = normalize_brsapi_all_symbols(cached.get("rows"))
            if 0 <= age < cache_seconds:
                print(f"BRSAPI_ALLSYMBOLS_CACHE_HIT ageSeconds={int(age)} rows={len(cached_rows)}", flush=True)
                return cached_rows
        except Exception as exc:
            print("BRSAPI_ALLSYMBOLS_CACHE_REJECTED", type(exc).__name__, str(exc)[:160], flush=True)

    response = session.get(
        "https://Api.BrsApi.ir/Tsetmc/AllSymbols.php",
        params={"key": api_key, "type": "1"},
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
        },
        timeout=(8, 25),
    )
    response.raise_for_status()
    payload = response.json()
    normalized = normalize_brsapi_all_symbols(payload)
    # Persist only the provider response; never persist the key or request URL.
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temp = cache_path.with_suffix(".json.tmp")
    temp.write_text(json.dumps({
        "fetchedAtUtc": now.isoformat(), "source": "BrsApi AllSymbols type=1",
        "rows": payload,
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(cache_path)
    print(f"BRSAPI_ALLSYMBOLS_FETCH_OK rows={len(normalized)}", flush=True)
    return normalized


def fetch_tsetmc_sector_names(session, screener_rows):
    """Resolve numeric Agah SectorCode values to official TSETMC Persian sector names."""
    from urllib.parse import quote

    output_path = Path("data/market.json")
    known = {}
    try:
        if output_path.exists():
            previous = json.loads(output_path.read_text(encoding="utf-8"))
            known = {str(k).strip(): str(v).strip() for k, v in (previous.get("sectorNames") or {}).items() if k and v}
    except Exception:
        known = {}

    representatives = {}
    for row in screener_rows:
        code = str(row.get("SectorCode") or "").strip()
        symbol = str(row.get("Symbol") or "").strip()
        isin = str(row.get("InstrumentIsin") or "").strip()
        if code and symbol and isin and code not in known:
            representatives.setdefault(code, (symbol, isin))

    base = "https://cdn.tsetmc.com/api"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
        "Accept": "application/json,text/plain,*/*",
        "Referer": "https://www.tsetmc.com/",
        "Origin": "https://www.tsetmc.com",
    }
    for code, (symbol, isin) in representatives.items():
        try:
            search_url = base + "/Instrument/GetInstrumentSearch/" + quote(symbol, safe="")
            response = session.get(search_url, headers=headers, timeout=7)
            response.raise_for_status()
            matches = (response.json() or {}).get("instrumentSearch") or []
            exact = [x for x in matches if str(x.get("cIsin") or "").strip().upper() == isin.upper()]
            if not exact:
                exact = [x for x in matches if str(x.get("lVal18AFC") or "").strip() == symbol]
            if not exact or not exact[0].get("insCode"):
                continue
            identity_url = base + "/Instrument/GetInstrumentIdentity/" + str(exact[0]["insCode"])
            identity_response = session.get(identity_url, headers=headers, timeout=7)
            identity_response.raise_for_status()
            identity = (identity_response.json() or {}).get("instrumentIdentity") or {}
            sector = identity.get("sector") or {}
            returned_code = str(sector.get("cSecVal") or "").strip()
            name = str(sector.get("lSecVal") or "").strip()
            if name and (not returned_code or returned_code == code):
                known[code] = name
        except Exception as exc:
            print("SECTOR_NAME_LOOKUP_ERROR", code, symbol, str(exc)[:160])
    return known


def get_tsetmc_candles(session, symbol, isin, limit=260, market_date=None):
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
    candles = list({item["time"]: item for item in candles}.values())
    if not candles:
        raise RuntimeError("TSETMC هیچ کندل روزانه معتبری نداد")
    parsed_dates = [datetime.strptime(item["time"], "%Y-%m-%d").date() for item in candles]
    gaps = [(b-a).days for a,b in zip(parsed_dates[-41:-1], parsed_dates[-40:]) if b > a]
    median_gap = statistics.median(gaps) if gaps else None
    recent_cutoff = parsed_dates[-1] - timedelta(days=60)
    recent_count = sum(1 for day in parsed_dates if day >= recent_cutoff)
    if median_gap is None or median_gap > 3.5 or recent_count < 12:
        raise RuntimeError(
            "تناوب ChartData روزانه تأیید نشد؛ "
            f"median_gap={median_gap}, bars_last_60d={recent_count}"
        )
    if market_date:
        target_date = datetime.strptime(market_date, "%Y-%m-%d").date()
        age = (target_date - parsed_dates[-1]).days
        if age < 0 or age > 14:
            raise RuntimeError(f"تاریخ آخرین کندل با بازار سازگار نیست: {candles[-1]['time']} / {market_date}")
    try:
        now = datetime.now(ZoneInfo("Asia/Tehran"))
        if market_date and candles[-1]["time"] == market_date and now.hour * 60 + now.minute < 12 * 60 + 30:
            candles[-1]["partial"] = True
    except Exception:
        pass
    return candles[-limit:]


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
    bars = [c for c in candles if not c.get("partial") and all(isinstance(c.get(k), (int, float)) and c.get(k) > 0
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


def numeric_field(row, *keys):
    """Return the first positive numeric value found in a market/screener row."""
    if not isinstance(row, dict):
        return None
    for key in keys:
        try:
            number = float(row.get(key))
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number
    return None


def technical_analysis(candles, relative_volume=None, volume_candles=None):
    # Score-based daily setup: trend, structure, momentum, volume and candle quality.
    bars = [c for c in candles if not c.get("partial") and all(isinstance(c.get(k), (int, float)) and c.get(k) > 0
                                     for k in ("open", "high", "low", "close"))
            and c["low"] <= min(c["open"], c["close"]) <= max(c["open"], c["close"]) <= c["high"]]
    if len(bars) < 50:
        return {"available": False, "reason": "برای ارزیابی معتبر حداقل ۵۰ کندل کامل OHLC لازم است"}
    closes = [float(c["close"]) for c in bars]
    raw_by_date = {str(c.get("time"))[:10]: c for c in (volume_candles or candles)
                   if isinstance(c, dict) and c.get("time")}
    volumes_aligned = []
    for candle in bars:
        raw = raw_by_date.get(str(candle.get("time"))[:10]) or {}
        value = raw.get("volume")
        volumes_aligned.append(float(value) if isinstance(value, (int, float)) and value > 0 else None)
    lastbar = bars[-1]
    last = closes[-1]
    sma20 = sum(closes[-20:]) / 20
    sma50 = sum(closes[-50:]) / 50
    sma20_prev = sum(closes[-21:-1]) / 20
    prior20 = [v for v in volumes_aligned[-21:-1] if v is not None]
    prior30 = [v for v in volumes_aligned[-31:-1] if v is not None]
    vol_avg20 = sum(prior20) / 20 if len(prior20) == 20 else None
    vol_avg30 = sum(prior30) / 30 if len(prior30) == 30 else None
    last_volume = volumes_aligned[-1] if volumes_aligned else None
    relvol20 = last_volume / vol_avg20 if last_volume and vol_avg20 else None
    relvol30 = last_volume / vol_avg30 if last_volume and vol_avg30 else None
    relvol = (relvol20 if relvol20 is not None else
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
    previous_signal = ema(macd_series[:-1], 9) if len(macd_series) >= 10 else None
    macd_histogram = macd_line - signal if macd_line is not None and signal is not None else None
    previous_histogram = (macd_series[-2] - previous_signal
                          if len(macd_series) >= 10 and previous_signal is not None else None)
    macd_improving = bool(macd_histogram is not None and previous_histogram is not None
                          and macd_histogram > previous_histogram)
    macd_bullish = bool(macd_histogram is not None and macd_histogram >= 0)
    if macd_histogram is None:
        macd_state = "unavailable"
    elif macd_histogram >= 0 and macd_improving:
        macd_state = "positive_rising"
    elif macd_histogram >= 0:
        macd_state = "positive"
    elif macd_improving:
        macd_state = "negative_improving"
    else:
        macd_state = "negative_falling"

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
    weekly_bars = aggregate_complete_bars(bars, "weekly")
    weekly_closes = [float(x["close"]) for x in weekly_bars]
    weekly_sma10 = sum(weekly_closes[-10:]) / 10 if len(weekly_closes) >= 10 else None
    weekly_sma20 = sum(weekly_closes[-20:]) / 20 if len(weekly_closes) >= 20 else None
    weekly_trend_pass = bool(weekly_sma10 is not None and weekly_sma20 is not None
                             and weekly_closes[-1] > weekly_sma10 > weekly_sma20)
    weekly_change4w = ((weekly_closes[-1] / weekly_closes[-5] - 1) * 100
                       if len(weekly_closes) >= 5 and weekly_closes[-5] else None)
    monthly_ha = monthly_heikin_ashi(bars)
    support_snapshot = support_resistance(bars)
    prz = calculate_prz(bars, support_snapshot.get("supports") if support_snapshot.get("available") else [])

    # Structural pullback model adapted from the supplied 15-session formula.
    # This project stores candles oldest-first; the supplied formula indexes newest-first.
    pullback_structure_available = len(bars) >= 15
    pullback_old_high = pullback_old_low = None
    pullback_mid_peak = pullback_mid_low = pullback_recent_low = None
    pullback_depth_pct = None
    pullback_trend_structure = pullback_invalidated = pullback_setup = False
    pullback_candle_rebound = False
    if pullback_structure_available:
        old_window = bars[-15:-8]
        middle_window = bars[-8:-3]
        recent_window = bars[-3:]
        pullback_old_high = max(float(c["high"]) for c in old_window)
        pullback_old_low = min(float(c["low"]) for c in old_window)
        pullback_mid_peak = max(float(c["high"]) for c in middle_window)
        pullback_mid_low = min(float(c["low"]) for c in middle_window)
        pullback_recent_low = min(float(c["low"]) for c in recent_window)
        pullback_depth_pct = ((pullback_mid_peak - pullback_recent_low) /
                              pullback_mid_peak * 100) if pullback_mid_peak > 0 else None
        pullback_trend_structure = bool(
            pullback_mid_peak >= 1.03 * pullback_old_high
            and pullback_mid_low > pullback_old_low
        )
        pullback_invalidated = bool(
            pullback_trend_structure and pullback_recent_low <= pullback_old_low
        )
        pullback_setup = bool(
            pullback_trend_structure and not pullback_invalidated
            and pullback_depth_pct is not None
            and 2.0 <= pullback_depth_pct <= 8.0
            and last <= 0.99 * pullback_mid_peak
        )
        previous_close = closes[-2] if len(closes) >= 2 else None
        pullback_candle_rebound = bool(
            pullback_setup
            and last >= 1.015 * pullback_recent_low
            and lastbar["low"] > pullback_old_low
            and lastbar["close"] > lastbar["open"]
            and previous_close is not None and last > previous_close
            and last <= 0.99 * float(lastbar["high"])
        )

    candle_range = float(lastbar["high"]) - float(lastbar["low"])
    close_location = ((last - float(lastbar["low"])) / candle_range) if candle_range > 0 else 0
    bullish_candle = last > float(lastbar["open"]) and close_location >= 0.65
    breakout = last > high20
    near_ma20 = abs(last / sma20 - 1) <= 0.025 if sma20 else False
    rebound = near_ma20 and bullish_candle and relvol is not None and relvol >= 1.2
    breakout_confirmed = breakout and bullish_candle and relvol is not None and relvol >= 1.5
    entry_trigger = breakout_confirmed or rebound or pullback_candle_rebound

    trend_points = (12 if last > sma20 else 0) + (8 if sma20 > sma50 else 0) + (5 if sma20 > sma20_prev else 0)
    structure_points = (10 if last > sma50 else 0) + (10 if last > high20 else 0)
    macd_points = 10 if macd_state in ("positive", "positive_rising") else (6 if macd_state == "negative_improving" else 0)
    momentum_points = macd_points + (10 if 50 <= rsi <= 70 else 0)
    volume_points = 15 if relvol is not None and relvol >= 1.5 else (8 if relvol is not None and relvol >= 1.2 else 0)
    candle_points = 10 if bullish_candle else 0
    adx_points = 10 if adx is not None and adx >= 20 else 0
    score = trend_points + structure_points + momentum_points + volume_points + candle_points + adx_points
    trend_ok = last > sma20 and sma20 > sma50
    momentum_ok = 45 <= rsi <= 70
    trend_strength_ok = adx is not None and adx >= 18
    # A negative but improving MACD is an early-reversal condition, not an automatic rejection.
    macd_acceptable = macd_state in ("positive", "positive_rising", "negative_improving")
    technical_pass = trend_ok and score >= 70 and macd_acceptable and momentum_ok and trend_strength_ok
    final_pass = technical_pass and score >= 75 and last > sma50 and entry_trigger and weekly_trend_pass
    return {
        "available": True, "candleCount": len(bars), "lastClose": last,
        "sma20": sma20, "sma50": sma50, "rsi14": rsi,
        "macd": macd_line, "macdSignal": signal, "high20Previous": high20,
        "volumeAvg20": vol_avg20, "relativeVolume20": relvol20,
        "volumeAvg30": vol_avg30, "relativeVolume30": relvol30,
        "priceBasis": "adjusted", "volumeBasis": "raw",
        "monthlyHeikinAshi": monthly_ha, "monthlyHeikinAshiPass": bool(monthly_ha.get("trendPass")),
        "prz": prz, "przPass": bool(prz.get("available") and prz.get("confluence") and prz.get("nearZone")),
        "closeLocation": close_location, "bullishCandle": bullish_candle, "adx14": adx,
        "weeklySma10": weekly_sma10, "weeklySma20": weekly_sma20,
        "weeklyTrendPass": weekly_trend_pass, "weeklyChange4wPct": weekly_change4w,
        "breakout20": breakout, "breakoutConfirmed": breakout_confirmed,
        "pullbackRebound": rebound, "entryTrigger": entry_trigger,
        "pullbackStructureAvailable": pullback_structure_available,
        "pullbackTrendStructure": pullback_trend_structure,
        "pullbackSetupPass": pullback_setup,
        "pullbackCandleReboundPass": pullback_candle_rebound,
        "pullbackInvalidated": pullback_invalidated,
        "pullbackDepthPct": pullback_depth_pct,
        "pullbackPeak": pullback_mid_peak,
        "pullbackOldLow": pullback_old_low,
        "pullbackRecentLow": pullback_recent_low,
        "score": score, "trendPoints": trend_points, "structurePoints": structure_points,
        "momentumPoints": momentum_points, "volumePoints": volume_points,
        "candlePoints": candle_points, "adxPoints": adx_points,
        "aboveSma20": last > sma20, "aboveSma50": last > sma50,
        "bullishMa": sma20 > sma50,
        "macdBullish": macd_bullish, "macdHistogram": macd_histogram,
        "macdImproving": macd_improving, "macdState": macd_state,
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


def resolve_tsetmc_ins_code(session, symbol, isin):
    from urllib.parse import quote

    url = "https://cdn.tsetmc.com/api/Instrument/GetInstrumentSearch/" + quote(str(symbol), safe="")
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
        "Accept": "application/json,text/plain,*/*",
        "Referer": "https://www.tsetmc.com/",
        "Origin": "https://www.tsetmc.com",
    }
    response = session.get(url, headers=headers, timeout=12)
    response.raise_for_status()
    payload = response.json()
    matches = payload.get("instrumentSearch") or []
    exact = [x for x in matches if str(x.get("cIsin") or "").upper() == str(isin).upper()]
    if not exact:
        exact = [x for x in matches if str(x.get("lVal18AFC") or "").strip() == str(symbol).strip()]
    if not exact or not exact[0].get("insCode"):
        raise RuntimeError("نماد در TSETMC با ISIN/نام دقیق تطبیق داده نشد")
    return str(exact[0]["insCode"]), headers


def fetch_tsetmc_trade_rows(session, ins_code, date_text, today_text, headers):
    date_key = str(date_text).replace("-", "")
    routes = []
    if date_text == today_text:
        routes.extend([
            (f"https://cdn.tsetmc.com/api/Trade/GetTrade/{ins_code}", "trade"),
            (f"https://cdn.tsetmc.com/api/Trade/GetTradeIntraDay/{ins_code}", "tradeIntraDay"),
        ])
    routes.extend([
        (f"https://cdn.tsetmc.com/api/Trade/GetTradeHistory/{ins_code}/{date_key}/false", "tradeHistory"),
        (f"https://cdn.tsetmc.com/api/Trade/GetTradeHistory/{ins_code}/{date_key}/true", "tradeHistory"),
    ])
    diagnostics = []
    for url, key in routes:
        try:
            response = session.get(url, headers=headers, timeout=12)
            response.raise_for_status()
            payload = response.json()
            rows = payload.get(key) if isinstance(payload, dict) else None
            if isinstance(rows, list) and rows:
                return rows, diagnostics
            diagnostics.append("/".join(url.rstrip("/").split("/")[-2:]) + ": خالی")
        except Exception as exc:
            diagnostics.append("/".join(url.rstrip("/").split("/")[-2:]) + ": " + str(exc)[:100])
    return [], diagnostics


def audit_ticks(ticks, sample_limit=3):
    """Audit raw TSETMC rows before filtering or aggregation; never mutate input."""
    from collections import Counter, defaultdict
    import re

    by_id = defaultdict(list)
    no_id = Counter()
    invalid_id = 0
    negative_id = 0
    total = 0

    for tick in ticks or []:
        total += 1
        tick = tick if isinstance(tick, dict) else {"_raw": tick}
        raw_id = tick.get("nTran")
        trade_id = None

        if isinstance(raw_id, bool):
            invalid_id += 1
        elif raw_id is None or raw_id == "" or (isinstance(raw_id, int) and raw_id == 0) or raw_id == "0":
            trade_id = 0
        elif isinstance(raw_id, int):
            trade_id = raw_id
        elif isinstance(raw_id, str) and re.fullmatch(r"[+-]?\d+", raw_id.strip()):
            try:
                trade_id = int(raw_id.strip())
            except ValueError:
                invalid_id += 1
        else:
            # In particular, do not silently truncate floats such as 12.7.
            invalid_id += 1

        try:
            row = json.dumps(tick, sort_keys=True, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            row = repr(tick)

        if trade_id is None:
            continue
        if trade_id < 0:
            negative_id += 1
        elif trade_id == 0:
            no_id[row] += 1
        else:
            by_id[trade_id].append(row)

    exact_duplicates = sum(
        len(rows) - len(set(rows)) for rows in by_id.values()
    )
    conflicting = [
        trade_id for trade_id, rows in by_id.items()
        if len(set(rows)) > 1
    ]
    conflict_samples = []
    for trade_id in sorted(conflicting)[:max(0, sample_limit)]:
        rows = by_id[trade_id]
        unique_rows = list(dict.fromkeys(rows))
        conflict_samples.append({
            "nTran": trade_id,
            "rows": [json.loads(row) for row in unique_rows[:2]],
        })

    return {
        "total": total,
        "no_id": sum(no_id.values()),
        "invalid_id": invalid_id,
        "negative_id": negative_id,
        "no_id_identical_extra": sum(count - 1 for count in no_id.values()),
        "exact_duplicates": exact_duplicates,
        "conflicting_ids": sorted(conflicting),
        "conflict_samples": conflict_samples,
    }


def check_intraday_session_volume(bars_5m, official_volume, tick_audit=None):
    """Compare trade-derived volume with official daily volume; reject ambiguous raw ticks."""
    import math

    audit = tick_audit if isinstance(tick_audit, dict) else {}
    ambiguous_counts = (
        "invalid_id", "negative_id", "no_id_identical_extra",
    )
    if any(int(audit.get(key) or 0) > 0 for key in ambiguous_counts):
        return "unknown"
    if audit.get("conflicting_ids"):
        return "unknown"

    try:
        official = float(official_volume)
    except (TypeError, ValueError, OverflowError):
        return "unknown"
    if not math.isfinite(official) or official <= 0:
        return "unknown"

    total = 0.0
    complete_bars = 0
    for bar in bars_5m or []:
        if not isinstance(bar, dict) or bar.get("partial"):
            continue
        try:
            volume = float(bar.get("volume"))
        except (TypeError, ValueError, OverflowError):
            return "unknown"
        if not math.isfinite(volume) or volume < 0:
            return "unknown"
        total += volume
        complete_bars += 1

    if not math.isfinite(total) or complete_bars == 0:
        return "mismatch"
    return "complete" if round(total) == round(official) else "mismatch"

def aggregate_tsetmc_ticks(ticks, date_text, interval_minutes, session_closed, now_minute):
    """Aggregate raw trades without collapsing distinct trades that lack an ID."""
    by_trade_id = {}
    unkeyed_trades = []
    for source_index, tick in enumerate(ticks or []):
        if not isinstance(tick, dict):
            continue
        try:
            canceled = tick.get("canceled")
            if canceled is True or canceled == 1 or str(canceled).lower() == "true":
                continue
            raw_time = int(tick.get("hEven"))
            hour, minute, second = raw_time // 10000, (raw_time // 100) % 100, raw_time % 100
            price = float(tick.get("pTran"))
            volume = float(tick.get("qTitTran"))
            if (
                hour < 8 or hour > 13 or minute > 59 or second > 59
                or price <= 0 or volume <= 0
            ):
                continue
            raw_id = tick.get("nTran")
            trade_id = None
            if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0:
                trade_id = raw_id
            elif isinstance(raw_id, str) and raw_id.strip().isdigit() and int(raw_id.strip()) > 0:
                trade_id = int(raw_id.strip())

            trade = {
                "minute": hour * 60 + minute,
                "second": second,
                "tradeNo": trade_id or 0,
                "price": price,
                "volume": volume,
                "_sourceIndex": source_index,
            }
            if trade_id is None:
                # Without a stable exchange ID, two same-time/same-price prints
                # may still be distinct executions. Preserve both and let audit
                # status prevent ambiguous duplicates from certifying volume.
                unkeyed_trades.append(trade)
                continue

            fingerprint = (raw_time, price, volume)
            previous = by_trade_id.get(trade_id)
            if previous is None:
                by_trade_id[trade_id] = (fingerprint, trade)
            elif previous[0] != fingerprint:
                # Conflicting payloads for one trade ID are both retained;
                # audit_ticks will mark the session as untrusted.
                unkeyed_trades.append(trade)

        except (TypeError, ValueError, OverflowError):
            continue

    active = list(by_trade_id.values())
    active = [item[1] for item in active] + unkeyed_trades
    active.sort(key=lambda x: (x["minute"], x["second"], x["tradeNo"], x["_sourceIndex"]))

    grouped = {}
    for trade in active:
        bucket = (trade["minute"] // interval_minutes) * interval_minutes
        bar = grouped.get(bucket)
        if bar is None:
            grouped[bucket] = {
                "open": trade["price"], "high": trade["price"], "low": trade["price"],
                "close": trade["price"], "volume": trade["volume"], "tradeCount": 1,
            }
        else:
            bar["high"] = max(bar["high"], trade["price"])
            bar["low"] = min(bar["low"], trade["price"])
            bar["close"] = trade["price"]
            bar["volume"] += trade["volume"]
            bar["tradeCount"] += 1

    bars = []
    for bucket, values in sorted(grouped.items()):
        hour, minute = bucket // 60, bucket % 60
        end = bucket + interval_minutes
        partial = (not session_closed and end > min(now_minute, 12 * 60 + 30))
        bars.append({
            "time": f"{date_text}T{hour:02d}:{minute:02d}:00+03:30",
            **values, "partial": partial,
        })
    return bars

def analyze_intraday_bars(all_bars, interval):
    bars = [b for b in (all_bars or []) if not b.get("partial")
            and all(isinstance(b.get(k), (int, float)) and b[k] > 0
                    for k in ("open", "high", "low", "close"))]
    period = 9 if interval == "15m" else 5
    minimum = period
    if len(bars) < minimum:
        return {
            "available": False, "pass": False, "candleCount": len(bars),
            "reason": f"کندل کامل کافی برای {interval} دریافت نشد؛ موجود: {len(bars)}",
            "candles": all_bars or [],
        }
    closes = [float(b["close"]) for b in bars]
    last, previous = bars[-1], bars[-2]
    period = 9 if interval == "15m" else 5
    average = sum(closes[-period:]) / period
    bullish = float(last["close"]) > float(last["open"])
    if interval == "45m":
        passed = closes[-1] > average and closes[-1] >= closes[-2]
        reason = "جهت ۴۵ دقیقه‌ای صعودی است" if passed else "قیمت بالای میانگین کوتاه‌مدت و تثبیت صعودی ندارد"
    elif interval == "15m":
        passed = closes[-1] > average and bullish and closes[-1] >= closes[-2]
        reason = "تثبیت ۱۵ دقیقه‌ای برقرار است" if passed else "تثبیت و کندل صعودی ۱۵ دقیقه‌ای تأیید نشد"
    else:
        breakout = float(last["close"]) > float(previous["high"])
        passed = bullish and (breakout or (closes[-1] > average and closes[-1] > closes[-2]))
        reason = "تریگر ۵ دقیقه‌ای فعال است" if passed else "تریگر ورود ۵ دقیقه‌ای فعال نشده"
    return {
        "available": True, "pass": bool(passed), "candleCount": len(bars),
        "lastTime": last["time"], "lastClose": closes[-1], "smaShort": average,
        "bullishCandle": bullish, "reason": reason, "candles": all_bars or [],
    }


def is_reusable_intraday_cache(cached):
    """Reuse only closed sessions whose trade history was actually received."""
    if not isinstance(cached, dict) or cached.get("closed") is not True:
        return False
    # Legacy cache entries have no raw-row audit and must be fetched once again.
    if not isinstance(cached.get("tickAudit"), dict):
        return False
    try:
        if int(cached.get("tickCount") or 0) <= 0:
            return False
    except (TypeError, ValueError):
        return False
    bars = cached.get("bars")
    if not isinstance(bars, dict):
        return False
    return any(isinstance(bars.get(key), list) and bool(bars[key])
               for key in ("5m", "15m", "45m"))


def build_intraday_for_symbol(session, symbol, isin, daily_candles, history_sessions=20):
    from zoneinfo import ZoneInfo

    dates = sorted({str(c.get("time", ""))[:10] for c in (daily_candles or [])
                    if len(str(c.get("time", ""))[:10]) == 10})[-history_sessions:]
    if not dates:
        raise RuntimeError("تاریخچه روزانه برای انتخاب جلسات درون‌روزی موجود نیست")
    ins_code, headers = resolve_tsetmc_ins_code(session, symbol, isin)
    now = datetime.now(ZoneInfo("Asia/Tehran"))
    today_text = now.date().isoformat()
    now_minute = now.hour * 60 + now.minute
    cache_path = Path("data/intraday-cache") / (str(isin) + ".json")
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    except Exception:
        cache = {}
    cached_sessions = cache.get("sessions") if cache.get("insCode") == ins_code else {}
    if not isinstance(cached_sessions, dict):
        cached_sessions = {}
    all_bars = {"45m": [], "15m": [], "5m": []}
    daily_volume_by_date = {
        str(c.get("time", ""))[:10]: c.get("volume")
        for c in (daily_candles or [])
        if isinstance(c, dict) and len(str(c.get("time", ""))[:10]) == 10
    }
    session_status = {}
    total_ticks = 0
    days_with_trades = 0
    diagnostics = []
    tick_audits = []
    symbol_timeout = max(
        10, min(180, int(os.environ.get("INTRADAY_SYMBOL_TIMEOUT_SECONDS", "45")))
    )
    symbol_deadline = time.monotonic() + symbol_timeout
    for date_text in dates:
        if time.monotonic() >= symbol_deadline:
            diagnostics.append("symbol deadline reached; remaining sessions marked unknown")
            break
        cached = cached_sessions.get(date_text) if date_text != today_text else None
        if is_reusable_intraday_cache(cached):
            session_bars = cached["bars"]
            tick_count = int(cached.get("tickCount") or 0)
            raw_tick_audit = cached.get("tickAudit")
        else:
            ticks, route_notes = fetch_tsetmc_trade_rows(session, ins_code, date_text, today_text, headers)
            diagnostics.extend(route_notes[-2:])
            tick_count = len(ticks)
            raw_tick_audit = audit_ticks(ticks)
            if raw_tick_audit["conflicting_ids"] or raw_tick_audit["invalid_id"] or raw_tick_audit["negative_id"] or raw_tick_audit["no_id_identical_extra"]:
                print("TSETMC_RAW_TICK_AUDIT", json.dumps({
                    "symbol": symbol, "isin": isin, "date": date_text,
                    **raw_tick_audit,
                }, ensure_ascii=False, separators=(",", ":")), flush=True)
            session_closed = date_text < today_text or (date_text == today_text and now_minute >= 12 * 60 + 30)
            session_bars = {
                key: aggregate_tsetmc_ticks(ticks, date_text, minutes, session_closed, now_minute)
                for key, minutes in (("45m", 45), ("15m", 15), ("5m", 5))
            }
            # Never replace a previously valid session cache with an empty
            # or unusable response. Ambiguous IDs are retained with their audit
            # so the volume gate can keep them unconfirmed.
            if tick_count > 0 and any(session_bars.get(key) for key in session_bars):
                cached_sessions[date_text] = {
                    "tickCount": tick_count, "bars": session_bars, "closed": session_closed,
                    "tickAudit": raw_tick_audit,
                }
            time.sleep(0.08)
        session_closed = date_text < today_text or (
            date_text == today_text and now_minute >= 12 * 60 + 30
        )
        if session_closed:
            official_volume = daily_volume_by_date.get(date_text)
            session_status[date_text] = check_intraday_session_volume(
                session_bars.get("5m") or [],
                official_volume,
                raw_tick_audit,
            )
        if isinstance(raw_tick_audit, dict):
            tick_audits.append({"date": date_text, **raw_tick_audit})
        if tick_count:
            days_with_trades += 1
            total_ticks += tick_count
        for key in all_bars:
            all_bars[key].extend(session_bars.get(key) or [])
    for date_text in dates:
        session_closed = date_text < today_text or (
            date_text == today_text and now_minute >= 12 * 60 + 30
        )
        if session_closed and date_text not in session_status:
            session_status[date_text] = "unknown"
    for key in all_bars:
        all_bars[key].sort(key=lambda b: str(b.get("time", "")))
    if not total_ticks:
        # Keep the last known-good cache untouched when the source returns no
        # usable trade history for the entire symbol.
        raise RuntimeError("برای جلسات انتخاب‌شده ریزمعامله دریافت نشد؛ " + " | ".join(diagnostics[-6:]))
    cached_sessions = {d: cached_sessions[d] for d in dates if d in cached_sessions}
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_temp = cache_path.with_suffix(".json.tmp")
    cache_temp.write_text(json.dumps({
        "insCode": ins_code, "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "sessions": cached_sessions,
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    cache_temp.replace(cache_path)
    return {
        "dailyConfirmed": True,
        "status": (
            "complete" if session_status and all(
                status == "complete" for status in session_status.values()
            ) else "mismatch" if "mismatch" in session_status.values()
            else "unknown"
        ),
        "intradayComplete": bool(session_status) and all(
            status == "complete" for status in session_status.values()
        ),
        "intradaySessions": session_status,
        "insCode": ins_code, "tickCount": total_ticks,
        "tickAudit": {
            "sessions": tick_audits,
            "total": sum(x.get("total", 0) for x in tick_audits),
            "no_id": sum(x.get("no_id", 0) for x in tick_audits),
            "invalid_id": sum(x.get("invalid_id", 0) for x in tick_audits),
            "negative_id": sum(x.get("negative_id", 0) for x in tick_audits),
            "no_id_identical_extra": sum(x.get("no_id_identical_extra", 0) for x in tick_audits),
            "exact_duplicates": sum(x.get("exact_duplicates", 0) for x in tick_audits),
            "conflicting_ids": sum(len(x.get("conflicting_ids", [])) for x in tick_audits),
        },
        "daysRequested": len(dates), "daysWithTrades": days_with_trades,
        "historySessions": len(dates), "source": "TSETMC Trade API — معاملات واقعی",
        "sessionDate": dates[-1], "sessionStatus": "تجمیع ریزمعاملات؛ کندل‌های ناتمام از تأیید حذف می‌شوند",
        "timeframes": {key: analyze_intraday_bars(all_bars[key], key) for key in all_bars},
    }


def main():
    write_progress("connecting", 3, message="اتصال به منابع عمومی بازار")
    session = create_session()
    market_raw = get_json(session, "market", URLS["market"])
    market = normalize_market_rows(market_raw)
    summary = get_json(session, "summary", URLS["summary"])
    catalog = get_json(session, "catalog", URLS["catalog"])
    screener_meta = get_json(session, "screener_meta", URLS["screener_meta"])
    screener_rows = get_json(session, "screener_data", URLS["screener_data"])

    if not isinstance(summary, dict) or not isinstance(catalog, list):
        raise RuntimeError("Unexpected summary or catalog schema")
    if not isinstance(screener_meta, dict) or not isinstance(screener_meta.get("columns"), list) or not isinstance(screener_rows, list):
        raise RuntimeError("Unexpected stock screener schema")

    column_names = {str(c["id"]): c["name"] for c in screener_meta["columns"] if "id" in c and "name" in c}
    screen_fields = {
        "Symbol", "CompanyName", "Icon", "InstrumentIsin", "IndustryCode", "SectorCode", "PToE", "Eps", "Roe",
        "IndividualBuyMinusSellPerCapital", "IndividualBuyPerCapita", "IndividualSellPerCapita",
        "CustomerPowerByFormula", "SuspiciousValue", "MaximumCashFlow", "LastPrice", "TradeQuantity", "TradeCapital", "TradeCount",
        "ReturnOf30DaysAgo", "ReturnOf365DaysAgo", "LastTradeDateTime", "IsOkToTrade", "MarketName",
        "MarketPositionName", "MarketPositionColor", "ShortStatusTitle", "LastPriceChangePercent",
        "LastPriceChangePercent2", "ClosingPriceToday", "ClosingPriceToday2", "ClosingPriceTodayChangePercent",
        "ClosingPriceTodayChangePercent2", "FirstPrice", "MinPrice", "MaxPrice", "Affect",
        "SellBuyQueueValue", "SellBuyQueueVolume", "SellBuyQueueType", "OwnershipChangePercentage",
        "MarketCapital", "FloatingStockCapital", "FloatingStocksPercent",
    }
    screener = [
        {column_names.get(str(k), str(k)): v for k, v in row.items()
         if column_names.get(str(k), str(k)) in screen_fields}
        for row in screener_rows if isinstance(row, dict)
    ]
    if len(screener) < 500:
        raise RuntimeError(f"Unexpected screener row count: {len(screener)}")

    # Determine the consensus trading date before choosing the market source.
    tehran_today = datetime.now(ZoneInfo("Asia/Tehran")).date()
    trade_date_counts = {}
    for item in screener:
        raw_date = str(item.get("LastTradeDateTime") or "")[:10]
        try:
            parsed_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            continue
        if parsed_date <= tehran_today:
            day = parsed_date.isoformat()
            trade_date_counts[day] = trade_date_counts.get(day, 0) + 1
    if trade_date_counts:
        highest_count = max(trade_date_counts.values())
        market_date = max(day for day, count in trade_date_counts.items() if count == highest_count)
    else:
        market_date = tehran_today.isoformat()

    market_source = "Agah market/instrumentInfo"
    if not isinstance(market, list) or len(market) < 500:
        # Optional personal/local fallback. The API key is intentionally not
        # wired into public GitHub Actions workflows or browser-side code.
        if os.environ.get("BRS_API_KEY", "").strip():
            try:
                market = fetch_brsapi_all_symbols(session)
                market_source = "BrsApi AllSymbols type=1 fallback"
                print(f"BRSAPI_MARKET_FALLBACK_ACCEPTED rows={len(market)}", flush=True)
            except Exception as exc:
                print("BRSAPI_MARKET_FALLBACK_ERROR", type(exc).__name__, flush=True)
        # If BrsApi is unavailable, retain the existing same-date Agah screener fallback.
        if isinstance(market, list) and len(market) >= 500:
            pass
        else:
            market = []
        if len(market) < 500:
            # Fallback from the independent Agah screener endpoint. Accept only
            # same-session, explicitly tradable rows with real price and volume.
            fallback = []
            for row in screener:
                isin = str(row.get("InstrumentIsin") or "").strip()
                symbol = str(row.get("Symbol") or "").strip()
                row_date = str(row.get("LastTradeDateTime") or "")[:10]
                tradable = row.get("IsOkToTrade") is True or str(row.get("IsOkToTrade")).lower() in ("1", "true")
                try:
                    price = float(row.get("LastPrice") or 0)
                    volume = float(row.get("TradeQuantity") or 0)
                except (TypeError, ValueError):
                    continue
                if not isin or not symbol or row_date != market_date or not tradable or price <= 0 or volume <= 0:
                    continue
                market_name = str(row.get("MarketName") or row.get("MarketPositionName") or "").strip()
                if not market_name:
                    market_name = "بورس" if isin.startswith("IRO1") else ("فرابورس" if isin.startswith("IRO3") else "نامشخص")
                def as_number(*keys):
                    for key in keys:
                        value = row.get(key)
                        try:
                            if value is not None and value != "":
                                return float(value)
                        except (TypeError, ValueError):
                            pass
                    return None
                fallback.append({
                    "instrumentIsin": isin, "symbol": symbol,
                    "companyName": row.get("CompanyName"), "pageUrl": "/stock/" + isin,
                    "icon": row.get("Icon"), "marketPositionColor": row.get("MarketPositionColor") or "",
                    "marketName": market_name, "lastPrice": price,
                    "lastPriceChangePercent": as_number("LastPriceChangePercent", "LastPriceChangePercent2"),
                    "closingPriceToday": as_number("ClosingPriceToday", "ClosingPriceToday2") or price,
                    "closingPriceTodayChangePercent": as_number("ClosingPriceTodayChangePercent", "ClosingPriceTodayChangePercent2"),
                    "firstPrice": as_number("FirstPrice"), "minPrice": as_number("MinPrice"), "maxPrice": as_number("MaxPrice"),
                    "affect": as_number("Affect"), "suspiciousValue": as_number("SuspiciousValue"),
                    "tradeCapital": as_number("TradeCapital"), "tradeQuantity": volume,
                    "tradeCount": as_number("TradeCount"), "ownershipChangePercentage": as_number("OwnershipChangePercentage"),
                    "marketCapital": as_number("MarketCapital"), "floatingStockCapital": as_number("FloatingStockCapital"),
                    "floatingStocksPercent": as_number("FloatingStocksPercent"),
                    "maximumCashFlow": as_number("MaximumCashFlow"),
                    "individualBuyPerCapita": as_number("IndividualBuyPerCapita"),
                    "individualSellPerCapita": as_number("IndividualSellPerCapita"),
                    "individualBuyMinusSellPerCapital": as_number("IndividualBuyMinusSellPerCapital"),
                    "customerPowerByFormula": as_number("CustomerPowerByFormula"),
                    "queueValue": as_number("SellBuyQueueValue"), "queueVolume": as_number("SellBuyQueueVolume"),
                    "queueType": row.get("SellBuyQueueType"),
                    "status": {"shortStatusTitle": row.get("ShortStatusTitle") or "",
                               "isOkToTrade": True, "title": row.get("ShortStatusTitle") or "مجاز",
                               "color": "Green"},
                })
            if len(fallback) < 500:
                raise RuntimeError(
                    f"Market endpoint returned {len(market) if isinstance(market, list) else 'invalid'} rows; "
                    f"validated same-date tradable screener fallback has only {len(fallback)} rows; "
                    "previous snapshot preserved"
                )
            market = fallback
            market_source = "Agah stockScreener/data fallback (same-date tradable rows)"
            print(f"MARKET_FALLBACK_ACCEPTED rows={len(market)} marketDate={market_date}", flush=True)
    write_progress("market_received", 15, message="داده تابلو و غربالگر دریافت شد")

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

    # Personal watchlist gets first priority for daily OHLC requests.
    watchlist_path = Path("watchlist.json")
    try:
        watchlist_payload = json.loads(watchlist_path.read_text(encoding="utf-8")) if watchlist_path.exists() else {}
        watchlist_symbols = {str(x).strip().replace("ي", "ی").replace("ك", "ک").replace(" ", "")
                             for x in (watchlist_payload.get("symbols") or []) if str(x).strip()}
    except Exception as exc:
        print("WATCHLIST_READ_ERROR", str(exc)[:160])
        watchlist_symbols = set()
    watchlist_rows = [
        row for row in screener
        if str(row.get("Symbol") or "").strip().replace("ي", "ی").replace("ك", "ک").replace(" ", "") in watchlist_symbols
        and row.get("InstrumentIsin") and row.get("Symbol")
    ][:40]
    watchlist_isins = {row.get("InstrumentIsin") for row in watchlist_rows}
    candle_targets = watchlist_rows + [row for row in prelim if row.get("InstrumentIsin") not in watchlist_isins]
    # Use the most common valid trading date, not the maximum isolated row date.
    # This prevents one malformed/future timestamp from making every candle stale.
    tehran_today = datetime.now(ZoneInfo("Asia/Tehran")).date()
    trade_date_counts = {}
    for item in screener:
        raw_date = str(item.get("LastTradeDateTime") or "")[:10]
        try:
            parsed_date = datetime.strptime(raw_date, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            continue
        if parsed_date <= tehran_today:
            day = parsed_date.isoformat()
            trade_date_counts[day] = trade_date_counts.get(day, 0) + 1
    if trade_date_counts:
        highest_count = max(trade_date_counts.values())
        market_date = max(day for day, count in trade_date_counts.items() if count == highest_count)
    else:
        market_date = tehran_today.isoformat()
    print(f"MARKET_DATE_SELECTED date={market_date} date_counts={sorted(trade_date_counts.items(), key=lambda x: x[1], reverse=True)[:5]}", flush=True)
    live_candles_by_isin = {}
    write_progress("daily_history", 25, 0, len(candle_targets), "دریافت تاریخچه روزانه ۶۵ جلسه معاملاتی")
    for candle_index, row in enumerate(candle_targets):
        isin = row.get("InstrumentIsin")
        symbol = row.get("Symbol")
        if not isin or not symbol:
            continue
        try:
            live_candles_by_isin[isin] = get_tsetmc_candles(session, symbol, isin, limit=260, market_date=market_date)
            time.sleep(0.2)
        except Exception as exc:
            print("LIVE_CANDLE_ERROR", symbol, str(exc)[:180])
        write_progress("daily_history", 25 + int(35 * (candle_index + 1) / max(1, len(candle_targets))), candle_index + 1, len(candle_targets), "تاریخچه روزانه: " + str(candle_index + 1) + " از " + str(len(candle_targets)))

    detail_stats = {}
    for row in candle_targets:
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

    pullback_overview_fetches = 0
    for row in market:
        isin = row.get("instrumentIsin")
        if not isin:
            continue
        candle_path = Path("data/candles") / (str(isin) + ".json")
        candles = live_candles_by_isin.get(isin) or []
        adjusted_candles = []
        if candle_path.exists():
            try:
                payload = json.loads(candle_path.read_text(encoding="utf-8"))
                cache_is_valid_daily, cache_reason = validate_daily_cache_payload(
                    payload, expected_isin=isin, market_date=market_date,
                    max_age_days=4, min_count=50,
                )
                if cache_is_valid_daily:
                    if not candles:
                        candles = payload["candles"]
                    candidate_adjusted = payload.get("adjustedCandles") or []
                    adjusted_ok, adjusted_reason = validate_adjusted_history(
                        candidate_adjusted, market_date, min_count=50, max_age_days=4,
                    )
                    if adjusted_ok:
                        adjusted_candles = candidate_adjusted
                    else:
                        print("ADJUSTED_CACHE_REJECTED", str(isin), str(adjusted_reason)[:160], flush=True)
                else:
                    print("DAILY_CACHE_REJECTED", str(isin), str(cache_reason)[:160], flush=True)
            except Exception as exc:
                print("DAILY_CACHE_READ_ERROR", str(isin), str(exc)[:160], flush=True)
        candles_by_isin[isin] = candles
        if adjusted_candles:
            tech = technical_analysis(
                adjusted_candles, row.get("suspiciousValue"), volume_candles=candles,
            )
        else:
            tech = {
                "available": False,
                "reason": "تاریخچه تعدیل‌شده معتبر و تازه برای تحلیل تکنیکال در دسترس نیست",
                "priceBasis": "adjusted_unavailable",
            }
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
        completed_daily_candles = [c for c in candles if not c.get("partial")]
        latest_candle_date = str(completed_daily_candles[-1].get("time") or "") if completed_daily_candles else ""
        try:
            candle_age_days = (
                datetime.strptime(market_date, "%Y-%m-%d").date()
                - datetime.strptime(latest_candle_date, "%Y-%m-%d").date()
            ).days
        except (TypeError, ValueError):
            candle_age_days = None
        tech["candleFresh"] = bool(candles and latest_candle_date == market_date)
        tech["candleUsable"] = bool(candles and candle_age_days is not None and 0 <= candle_age_days <= 4)
        tech["candleAgeDays"] = candle_age_days
        tech["tradable"] = bool((row.get("status") or {}).get("isOkToTrade"))
        tech["technicalScreenPass"] = bool(tech["baseTechnicalPass"] and tech["candleUsable"] and tech["tradable"])
        # Broad opportunity discovery is deliberately separate from strict confirmation.
        tech["discoveryPass"] = bool(
            tech.get("available") and tech["candleUsable"] and tech["tradable"]
            and (tech.get("score") or 0) >= 60
            and (tech.get("aboveSma20") or tech.get("macdBullish") or tech.get("weeklyTrendPass"))
        )
        tech["earlyWatchPass"] = bool(
            tech.get("available") and tech["candleFresh"] and tech["tradable"]
            and (tech.get("score") or 0) >= 45
            and (tech.get("aboveSma20") or tech.get("macdBullish") or tech.get("weeklyTrendPass"))
        )
        tech["reversalPass"] = bool(
            tech.get("available") and tech["candleFresh"] and tech["tradable"]
            and tech.get("bullishCandle") and (tech.get("closeLocation") or 0) >= 0.65
            and 35 <= (tech.get("rsi14") or 0) <= 58
            and (tech.get("relativeVolume30") or 0) >= 1.2
            and (tech.get("macdBullish") or tech.get("aboveSma20"))
        )

        # A pullback is "ready" only after price, flow, buyer power and liquidity confirm.
        screen_row = screener_by_isin.get(isin) or {}
        live_low = numeric_field(row, "minPrice", "priceMin", "PriceMin", "pMin")
        live_first = numeric_field(row, "firstPrice", "openingPrice", "FirstPrice", "pFirst")
        live_close = numeric_field(row, "closingPriceToday", "closingPrice", "ClosingPriceToday", "pClosing")
        live_last = numeric_field(row, "lastPrice", "LastPrice", "pDrCotVal")
        live_high = numeric_field(row, "maxPrice", "priceMax", "PriceMax", "pMax")
        if all(v is not None for v in (live_low, live_first, live_close, live_last, live_high)):
            live_rebound = bool(
                tech.get("pullbackSetupPass")
                and tech.get("pullbackOldLow") is not None
                and live_low > tech["pullbackOldLow"]
                and live_low >= 0.99 * (tech.get("pullbackRecentLow") or live_low)
                and live_last >= 1.015 * live_low
                and live_last > live_first and live_last > live_close
                and live_last <= 0.99 * live_high
            )
            rebound_source = "live_market"
        else:
            live_rebound = bool(tech.get("pullbackCandleReboundPass"))
            rebound_source = "daily_candle" if live_rebound else "not_confirmed"

        flow_value = numeric_field(row, "maximumCashFlow", "MaximumCashFlow")
        if flow_value is None:
            flow_value = numeric_field(screen_row, "MaximumCashFlow", "maximumCashFlow")
        buyer_power_value = numeric_field(row, "customerPowerByFormula", "CustomerPowerByFormula")
        if buyer_power_value is None:
            buyer_power_value = numeric_field(screen_row, "CustomerPowerByFormula", "customerPowerByFormula")
        flow_pass = bool(flow_value is not None and flow_value > 0
                         and buyer_power_value is not None and buyer_power_value >= 1.5)
        if (tech.get("pullbackSetupPass") and isin not in detail_stats
                and flow_pass and pullback_overview_fetches < 30):
            try:
                time.sleep(0.12)
                overview = get_json(session, "pullback stock overview " + str(isin),
                                    BASE + "/stockDetails/overview", {"isin": isin})
                overview = overview if isinstance(overview, dict) else {}
                detail_stats[isin] = {
                    "capitalAvg30Days": (overview.get("capitalAvg") or {}).get("capitalAvg30Days"),
                    "volumeAvg30Days": (overview.get("volumeAvg") or {}).get("volumeAvg30Days"),
                }
                pullback_overview_fetches += 1
            except Exception as exc:
                detail_stats[isin] = {"error": str(exc)}
        avg_value = numeric_field(detail_stats.get(isin) or {}, "capitalAvg30Days")
        avg_volume = numeric_field(detail_stats.get(isin) or {}, "volumeAvg30Days")
        traded_value = numeric_field(row, "tradeCapital", "TradeCapital", "qTotCap", "QTotCap")
        if traded_value is None:
            traded_value = numeric_field(screen_row, "TradeCapital", "tradeCapital")
        traded_volume = numeric_field(row, "tradeQuantity", "TradeQuantity", "qTotTran5J", "QTotTran5J")
        if traded_volume is None:
            traded_volume = numeric_field(screen_row, "TradeQuantity", "tradeQuantity")
        trade_count = numeric_field(row, "tradeCount", "TradeCount", "zTotTran", "ZTotTran")
        if trade_count is None:
            trade_count = numeric_field(screen_row, "TradeCount", "tradeCount")
        liquidity_pass = bool(
            avg_value is not None and avg_value >= 50_000_000_000
            and traded_value is not None and traded_value >= 0.20 * avg_value
            and avg_volume is not None and traded_volume is not None
            and traded_volume >= 0.25 * avg_volume
            and trade_count is not None and trade_count >= 50
        )
        tech["pullbackReboundPass"] = live_rebound
        tech["pullbackReboundSource"] = rebound_source
        tech["pullbackFlowPass"] = flow_pass
        tech["pullbackLiquidityPass"] = liquidity_pass
        tech["pullbackReadyPass"] = bool(
            tech.get("pullbackSetupPass") and live_rebound and flow_pass
            and liquidity_pass and tech.get("candleUsable") and tech.get("tradable")
        )
        tech["pullbackWatchPass"] = bool(
            tech.get("pullbackSetupPass") and not tech["pullbackReadyPass"]
            and tech.get("candleUsable") and tech.get("tradable")
        )
        tech["pullbackInvalidPass"] = bool(
            tech.get("pullbackInvalidated") and tech.get("candleUsable") and tech.get("tradable")
        )
        if tech["pullbackReadyPass"]:
            tech["pullbackStatus"] = "ready"
            tech["pullbackReason"] = "پولبک، برگشت قیمت، ورود پول، قدرت خریدار و نقدشوندگی تأیید شده‌اند"
        elif tech["pullbackInvalidPass"]:
            tech["pullbackStatus"] = "invalid"
            tech["pullbackReason"] = "کف ساختاری دوره قدیمی شکسته شده است"
        elif tech["pullbackWatchPass"]:
            tech["pullbackStatus"] = "watch"
            if not live_rebound:
                tech["pullbackReason"] = "پولبک معتبر است؛ برگشت قیمت هنوز تأیید نشده"
            elif not flow_pass:
                tech["pullbackReason"] = "برگشت دیده شده؛ ورود پول حقیقی یا قدرت خریدار کافی نیست"
            elif not liquidity_pass:
                tech["pullbackReason"] = "برگشت دیده شده؛ شرط نقدشوندگی کامل نیست"
            else:
                tech["pullbackReason"] = "در انتظار تأیید تازگی کندل یا وضعیت مجاز نماد"
        elif not tech.get("pullbackStructureAvailable"):
            tech["pullbackStatus"] = "unavailable"
            tech["pullbackReason"] = "برای ارزیابی پولبک حداقل ۱۵ کندل معتبر لازم است"
        else:
            tech["pullbackStatus"] = "none"
            tech["pullbackReason"] = "ساختار پولبک صعودی معتبر شناسایی نشد"

        tech["strictTechnicalPass"] = tech["technicalScreenPass"]
        tech["finalPass"] = bool(tech.get("baseFinalPass") and tech["marketPass"] and tech["industryPass"] and tech["candleFresh"] and tech["tradable"])

        technical_stats[isin] = tech
        support_resistance_by_isin[isin] = support_resistance(candles)

    # Build true 45m/15m/5m bars from TSETMC trade records for pullback setups.
    intraday_candles = {}
    intraday_enabled = os.environ.get("INTRADAY_ENABLED", "1") == "1"
    intraday_max_symbols = max(1, min(40, int(os.environ.get("INTRADAY_MAX_SYMBOLS", "15"))))
    intraday_history_sessions = max(5, min(30, int(os.environ.get("INTRADAY_HISTORY_SESSIONS", "20"))))
    if intraday_enabled:
        screen_by_isin = {str(r.get("InstrumentIsin")): r for r in screener if r.get("InstrumentIsin")}
        watchlist_isins_for_intraday = {str(r.get("InstrumentIsin")) for r in watchlist_rows}
        prelim_isins = {str(r.get("InstrumentIsin")) for r in prelim if r.get("InstrumentIsin")}
        candidate_isins = set(watchlist_isins_for_intraday) | prelim_isins | {
            isin for isin, tech in technical_stats.items() if tech.get("pullbackSetupPass")
        }
        intraday_targets = [
            (isin, technical_stats.get(isin) or {})
            for isin in candidate_isins
            if candles_by_isin.get(isin) and screen_by_isin.get(str(isin))
        ]
        intraday_targets.sort(
            key=lambda item: (
                0 if item[0] in watchlist_isins_for_intraday else
                1 if item[1].get("pullbackSetupPass") else
                2 if item[0] in prelim_isins else 3,
                -(float(item[1].get("score") or 0)),
            )
        )
        for isin, tech in intraday_targets[:intraday_max_symbols]:
            screen_row = screen_by_isin.get(str(isin)) or {}
            symbol = screen_row.get("Symbol")
            if not symbol:
                continue
            try:
                intraday_candles[isin] = build_intraday_for_symbol(
                    session, symbol, isin, candles_by_isin.get(isin) or [],
                    history_sessions=intraday_history_sessions,
                )
                time.sleep(0.12)
            except Exception as exc:
                message = str(exc)[:220]
                intraday_candles[isin] = {
                    "dailyConfirmed": True, "status": "failed",
                    "reason": message, "intradayComplete": False,
                    "intradaySessions": {},
                    "historySessions": 0, "source": "TSETMC Trade API",
                    "timeframes": {
                        key: {"available": False, "pass": False, "candleCount": 0, "reason": message, "candles": []}
                        for key in ("45m", "15m", "5m")
                    },
                }
                print("INTRADAY_CANDLE_ERROR", symbol, message)

    daily_history_counts = {
        str(isin): len([c for c in bars if isinstance(c, dict) and c.get("time") and not c.get("partial")])
        for isin, bars in candles_by_isin.items()
    }
    daily_history_coverage = {
        "targetTradingSessions": 65,
        "symbolsChecked": len(daily_history_counts),
        "symbolsWith65Sessions": sum(1 for count in daily_history_counts.values() if count >= 65),
        "symbolsBelow65Sessions": sum(1 for count in daily_history_counts.values() if count < 65),
        "countsByIsin": daily_history_counts,
        "source": "TSETMC CDN daily ChartData; only validated daily OHLC candles",
    }
    write_progress("calculating", 88, message="محاسبه شاخص‌ها، سطوح و تأییدهای تکنیکال")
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
    qualified_now = {}
    for row in prelim:
        isin = row.get("InstrumentIsin")
        stats = detail_stats.get(isin) or {}
        avg_value = stats.get("capitalAvg30Days")
        if isin and isinstance(avg_value, (int, float)) and avg_value > 0 and (row.get("TradeCapital") or 0) > avg_value:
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

    # One replaceable snapshot per trading date: repeated intraday refreshes must
    # not accumulate a symbol that qualified only briefly during the session.
    day_record = {
        "date": market_date,
        "qualifiedIsins": sorted(qualified_now),
        "metrics": qualified_now,
        "updatedAtUtc": fetched_at,
    }
    days = [d for d in days if d.get("date") != market_date]
    days.append(day_record)
    days = sorted(days, key=lambda d: str(d.get("date") or ""))[-3:]
    history = {"days": days}
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(history, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    confirmation_days = {}
    for d in days:
        for isin in d.get("qualifiedIsins", []):
            confirmation_days[isin] = confirmation_days.get(isin, 0) + 1

    confirmation_history = {
        "windowDates": [d.get("date") for d in days],
        "requiredDays": 2,
        "windowSize": 3,
        "counts": confirmation_days,
    }

    sector_names = fetch_tsetmc_sector_names(session, screener)

    output = {
        "source": market_source + " + TSETMC daily OHLCV",
        "marketSource": market_source,
        "fetchedAtUtc": fetched_at,
        "marketDate": market_date,
        "dailyHistoryDates": [d.get("date") for d in days],
        "confirmationDays": confirmation_days,
        "confirmationHistory": confirmation_history,
        "marketCount": len(market),
        "catalogCount": len(catalog),
        "screenerCount": len(screener),
        "marketDistribution": counts,
        "market": market,
        "summary": summary,
        "screenerColumns": screener_meta["columns"],
        "screener": screener,
        "sectorNames": sector_names,
        "sectorAveragePe": sector_averages,
        "detailStats": detail_stats,
        "candles": live_candles_by_isin,
        "marketContext": market_context,
        "sectorIndexStats": sector_index_stats,
        "sectorPeerStats": sector_peer_stats,
        "dailyHistoryCoverage": daily_history_coverage,
        "candleCoverage": {
            "marketSymbols": len(market),
            "symbolsWith50PlusCandles": sum(1 for cs in candles_by_isin.values() if len(cs) >= 50),
            "symbolsWith20PlusCandles": sum(1 for cs in candles_by_isin.values() if len(cs) >= 20),
            "snapshotDate": candle_status.get("marketDate"),
            "source": candle_status.get("source", "TSETMC CDN daily OHLCV"),
        },
        "technicalStats": technical_stats,
        "supportResistance": support_resistance_by_isin,
        "intradayCandles": intraday_candles,
    }
    write_progress("writing_snapshot", 96, message="اعتبارسنجی و ذخیره فایل بازار")
    if not isinstance(output.get("market"), list) or len(output["market"]) < 500 or not output.get("fetchedAtUtc"):
        raise RuntimeError("Refusing to publish an invalid market snapshot")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    temp_output = OUT.with_suffix(OUT.suffix + ".tmp")
    temp_output.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp_output.replace(OUT)
    status_path = Path("data/source-status.json")
    status_path.write_text(json.dumps({
        "status": "success", "lastAttemptAtUtc": fetched_at,
        "lastSuccessAtUtc": fetched_at, "lastSuccessMarketDate": market_date,
        "marketSource": market_source, "marketCount": len(market), "error": None,
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    write_progress("complete", 100, len(output["market"]), len(output["market"]), "market.json با موفقیت و با داده معتبر بروزرسانی شد")
    print(json.dumps({
        "ok": True,
        "fetchedAtUtc": output["fetchedAtUtc"],
        "marketCount": output["marketCount"],
        "catalogCount": output["catalogCount"],
        "screenerCount": output["screenerCount"],
        "preliminaryCandidateCount": len(prelim),
        "detailStatsCount": len(detail_stats),
        "intradaySymbolCount": len(intraday_candles),
        "intradayAvailable45m": sum(1 for v in intraday_candles.values() if v.get("timeframes", {}).get("45m", {}).get("available")),
        "intradayAvailable15m": sum(1 for v in intraday_candles.values() if v.get("timeframes", {}).get("15m", {}).get("available")),
        "confirmationHistoryDates": confirmation_history["windowDates"],
        "technicalHistoryCount": sum(1 for v in technical_stats.values() if v.get("available")),
        "candleCoverage": output["candleCoverage"],
        "dailyHistoryCoverage": {
            "targetTradingSessions": daily_history_coverage["targetTradingSessions"],
            "symbolsChecked": daily_history_coverage["symbolsChecked"],
            "symbolsWith65Sessions": daily_history_coverage["symbolsWith65Sessions"],
            "symbolsBelow65Sessions": daily_history_coverage["symbolsBelow65Sessions"],
        },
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
        # Record failed attempts independently; never replace the last good market snapshot.
        try:
            old_snapshot = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
            status_path = Path("data/source-status.json")
            old_status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.exists() else {}
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text(json.dumps({
                "status": "failed",
                "lastAttemptAtUtc": datetime.now(timezone.utc).isoformat(),
                "lastSuccessAtUtc": old_status.get("lastSuccessAtUtc") or old_snapshot.get("fetchedAtUtc"),
                "lastSuccessMarketDate": old_status.get("lastSuccessMarketDate") or old_snapshot.get("marketDate"),
                "marketSource": old_status.get("marketSource") or old_snapshot.get("marketSource") or old_snapshot.get("source"),
                "marketCount": len(old_snapshot.get("market") or []),
                "error": str(exc)[:500],
            }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        except Exception as status_exc:
            print("SOURCE_STATUS_WRITE_ERROR:", type(status_exc).__name__, str(status_exc)[:200], file=sys.stderr)
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
