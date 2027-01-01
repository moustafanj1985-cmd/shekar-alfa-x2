#!/usr/bin/env python3
"""Publish validated raw and adjusted daily OHLCV history from the Cloudflare market-data Worker."""
import json
import math
import os
import statistics
import time
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, date, timedelta
from pathlib import Path
from urllib.parse import quote

import jdatetime
from curl_cffi import requests
from candle_validation import validate_daily_cache_payload

MARKET_FILE = Path("data/market.json")
CANDLE_DIR = Path("data/candles")
STATUS_FILE = Path("data/candles-status.json")
INSTRUMENT_MAP_FILE = Path("data/tsetmc-instrument-map.json")
INDICES_FILE = Path("data/indices.json")
BASE = "https://Api.BrsApi.ir/Tsetmc"
BRSAPI_PUBLIC_EXAMPLE_KEY = "FreeSV0E1LSgB9RDjuf0QorSLViX8pPG"
BRSAPI_MIN_INTERVAL_SECONDS = 1.05
_brsapi_rate_lock = threading.Lock()
_brsapi_last_request = 0.0
PAUSE_SECONDS = 0.05
TIMEOUT = (4, 12)
DATA_VERSION = 4
SOURCE_RAW = "Mofid Bourse View quotes/history adjusted=false"
SOURCE_ADJUSTED = "Mofid Bourse View quotes/history adjusted=true"
SOURCE_BRSAPI_RAW = "BrsApi Candlestick type=2"
SOURCE_BRSAPI_ADJUSTED = "BrsApi Candlestick type=3"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://www.tsetmc.com/",
    "Origin": "https://www.tsetmc.com",
}
TINDEX_SLUG_OVERRIDES = {"فنقره": "نقره", "ونگین": "گنگین", "فساپ": "فپوشش"}
MARKET_INDEX_SLUGS = ["TEDPIX", "TEDPIX-EQUAL-WEIGHT", "IFB-INDEX"]
SECTOR_INDEX_SLUGS = [
    "tse-sector-etf", "tse-sector-chemicals", "tse-sector-investment-companies",
    "tse-sector-base-metals", "tse-sector-pharmaceuticals", "tse-sector-food-and-beverage",
    "tse-sector-cement-lime-gypsum", "tse-sector-automotive-and-parts",
    "tse-sector-insurance-and-pension", "tse-sector-real-estate-development",
    "tse-sector-agriculture", "tse-sector-other-non-metallic-minerals",
    "tse-sector-metal-ore-mining", "tse-sector-computer-services", "tse-sector-sugar",
    "tse-sector-banks", "tse-sector-transport-and-logistics",
    "tse-sector-electrical-machinery", "tse-sector-financial-auxiliary-services",
    "tse-sector-petroleum-products", "tse-sector-other-financial-intermediation",
    "tse-sector-utilities", "tse-sector-rubber-and-plastic",
    "tse-sector-industrial-conglomerates", "tse-sector-fabricated-metal-products",
]


def create_session():
    """Use a browser-impersonating TLS client for upstream and Worker requests."""
    session = requests.Session(impersonate="chrome")
    session.headers.update(HEADERS)
    # A Cloudflare Worker is an HTTP API gateway, not an HTTP CONNECT proxy.
    # Daily OHLC history is fetched through /history/{ISIN}; legacy TSETMC paths remain explicit.
    worker_url = os.environ.get("TSETMC_WORKER_URL", "").strip()
    if worker_url:
        from urllib.parse import urlsplit
        parsed = urlsplit(worker_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise RuntimeError("TSETMC_WORKER_URL must be an absolute HTTP(S) URL")
        session.tsetmc_worker_url = worker_url.rstrip("/")
        print("TSETMC_WORKER_CONFIGURED: true", flush=True)
    else:
        proxy_url = os.environ.get("TSETMC_PROXY_URL", "").strip() or os.environ.get("MARKET_PROXY_URL", "").strip()
        if proxy_url:
            from urllib.parse import urlsplit
            parsed = urlsplit(proxy_url)
            if parsed.scheme not in ("http", "https", "socks5", "socks5h") or not parsed.netloc:
                raise RuntimeError("TSETMC_PROXY_URL / MARKET_PROXY_URL is not a valid supported proxy URL")
            session.proxies.update({"http": proxy_url, "https": proxy_url})
            print("TSETMC_PROXY_CONFIGURED: true (HTTP proxy)", flush=True)
        else:
            print("TSETMC_PROXY_CONFIGURED: false (direct connection)", flush=True)
    return session


def request_with_retry(session, url, headers=None):
    """Retry transient CDN/network failures with bounded exponential backoff."""
    last_error = None
    request_url = url
    worker_base = getattr(session, "tsetmc_worker_url", "")
    if worker_base:
        from urllib.parse import unquote, urlsplit
        parsed_url = urlsplit(url)
        if parsed_url.netloc.lower() == "cdn.tsetmc.com":
            search_match = __import__("re").fullmatch(r"/api/Instrument/GetInstrumentSearch/(.+)", parsed_url.path)
            chart_match = __import__("re").fullmatch(r"/api/ClosingPrice/GetChartData/(\d+)/D", parsed_url.path)
            if search_match:
                symbol = unquote(search_match.group(1))
                request_url = worker_base + "/search/" + quote(symbol, safe="")
            elif chart_match:
                request_url = worker_base + "/chart/" + chart_match.group(1) + "/D"
            else:
                raise RuntimeError("TSETMC Worker does not support this upstream endpoint")
    for attempt in range(1, 4):
        try:
            response = session.get(request_url, headers=headers, timeout=(10, 25))
            if response.status_code in (408, 425, 429, 500, 502, 503, 504):
                raise RuntimeError("transient HTTP " + str(response.status_code))
            response.raise_for_status()
            return response
        except Exception as exc:
            last_error = exc
            if attempt < 3:
                delay = 1.5 * attempt
                print(
                    "TSETMC_RETRY attempt={}/3 delay={}s error={}".format(
                        attempt, delay, type(exc).__name__
                    ), flush=True
                )
                time.sleep(delay)
    raise RuntimeError(
        "TSETMC request failed after 3 attempts: {}: {}".format(
            type(last_error).__name__, str(last_error)[:180]
        )
    ) from last_error


def parse_date(value):
    text = str(value or "").strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    if len(text) >= 10 and text[4:5] == "-":
        return text[:10]
    return None


def number(record, *keys):
    for key in keys:
        value = record.get(key)
        if value is None or value == "":
            continue
        try:
            result = float(value)
        except (TypeError, ValueError):
            continue
        if result > 0:
            return result
    return None


def validate_daily_cadence(candles):
    """Validate daily spacing relative to the instrument's actual history age.

    IPOs are not required to have 50 bars. A short history is valid when it has
    at least three distinct daily observations and its cadence is consistent
    with trading-day data. Weekly/monthly aggregates remain invalid.
    """
    dates = []
    for candle in candles:
        try:
            dates.append(datetime.strptime(candle["time"], "%Y-%m-%d").date())
        except (KeyError, TypeError, ValueError):
            return False, "تاریخ کندل نامعتبر است", {}
    dates = sorted(set(dates))
    if len(dates) < 3:
        return False, "INSUFFICIENT_HISTORY: کمتر از سه روز معاملاتی معتبر", {
            "uniqueDates": len(dates),
            "historyStartDate": dates[0].isoformat() if dates else None,
        }
    recent_dates = dates[-41:]
    gaps = [(b - a).days for a, b in zip(recent_dates, recent_dates[1:]) if b > a]
    median_gap = statistics.median(gaps) if gaps else None
    cutoff = dates[-1] - timedelta(days=60)
    recent_count = sum(1 for d in dates if d >= cutoff)
    history_span = (dates[-1] - dates[0]).days
    minimum_recent = min(12, len(dates)) if history_span <= 60 else 12
    diagnostics = {
        "uniqueDates": len(dates),
        "medianCalendarGapDays": median_gap,
        "barsLast60CalendarDays": recent_count,
        "minimumBarsLast60CalendarDays": minimum_recent,
        "historyStartDate": dates[0].isoformat(),
        "historyEndDate": dates[-1].isoformat(),
        "historySpanCalendarDays": history_span,
        "shortHistory": len(dates) < 50,
        "latestDate": dates[-1].isoformat(),
    }
    if median_gap is None or median_gap > 4.5 or recent_count < minimum_recent:
        return False, "تناوب کندل‌ها روزانه نیست یا داده روزانه اخیر ناکافی است", diagnostics
    return True, "daily cadence verified", diagnostics


def decode_tsetmc_daily(payload, market_date):
    """Decode daily OHLCV from either ChartData or the daily closing-price list."""
    records = None
    if isinstance(payload, dict):
        for key in ("closingPriceChartData", "closingPriceDaily", "instrumentCalendar"):
            candidate = payload.get(key)
            if isinstance(candidate, list) and candidate:
                records = candidate
                break
    if not isinstance(records, list) or not records:
        raise RuntimeError("TSETMC پاسخ تاریخچه روزانه خالی یا با ساختار ناشناخته بود")
    candles = []
    for row in records:
        if not isinstance(row, dict):
            continue
        day = parse_date(
            row.get("dEven") or row.get("dEvenR") or row.get("date")
            or row.get("devenrlc") or row.get("DEven")
        )
        if not day:
            continue
        op = number(row, "pFirst", "priceFirst", "firstPrice", "firstprice", "open")
        hi = number(row, "pMax", "priceMax", "maxValue", "highValue", "high")
        lo = number(row, "pMin", "priceMin", "minValue", "lowValue", "low")
        close = number(
            row, "pClosing", "closingPrice", "closingprice", "close",
            "pDrCotVal", "lastPrice",
        )
        if None in (op, hi, lo, close):
            continue
        if lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        volume = number(row, "qTotTran5J", "tradeVolume", "tradevolume", "volume")
        value = number(row, "qTotCap", "tradeValue", "tradevalue", "value")
        candles.append({
            "time": day, "open": op, "high": hi, "low": lo, "close": close,
            "volume": volume, "value": value, "partial": False,
        })
    candles.sort(key=lambda x: x["time"])
    deduped = {c["time"]: c for c in candles}
    candles = list(deduped.values())
    if not candles:
        raise RuntimeError("TSETMC هیچ کندل OHLC معتبر نداشت")

    latest = datetime.strptime(candles[-1]["time"], "%Y-%m-%d").date()
    target = datetime.strptime(market_date, "%Y-%m-%d").date()
    age = (target - latest).days
    if age < 0:
        raise RuntimeError(f"تاریخ کندل آینده است: {candles[-1]['time']} > {market_date}")
    if age > 14:
        raise RuntimeError(f"آخرین کندل بیش از ۱۴ روز قدیمی است: {candles[-1]['time']}")

    try:
        from zoneinfo import ZoneInfo
        now = datetime.now(ZoneInfo("Asia/Tehran"))
        if candles[-1]["time"] == market_date and (now.hour * 60 + now.minute) < 12 * 60 + 30:
            candles[-1]["partial"] = True
    except Exception:
        pass

    ok, reason, cadence = validate_daily_cadence(candles)
    if not ok:
        raise RuntimeError(reason + ": " + json.dumps(cadence, ensure_ascii=False))
    return candles[-1300:], cadence



def decode_mofid_daily(payload, market_date, symbol, adjusted=False):
    """Decode and validate Mofid Bourse View's daily OHLCV arrays."""
    if not isinstance(payload, dict) or payload.get("s") != "ok":
        raise RuntimeError("Mofid history returned an invalid status for " + symbol)
    keys = ("t", "o", "h", "l", "c", "v", "val")
    arrays = [payload.get(key) for key in keys]
    if any(not isinstance(values, list) for values in arrays):
        raise RuntimeError("Mofid history is missing daily OHLCV arrays for " + symbol)
    lengths = {len(values) for values in arrays}
    if len(lengths) != 1 or not lengths or next(iter(lengths)) == 0:
        raise RuntimeError("Mofid history arrays are empty or have mismatched lengths for " + symbol)

    from zoneinfo import ZoneInfo
    tehran = ZoneInfo("Asia/Tehran")
    candles = []
    for index in range(len(arrays[0])):
        try:
            timestamp = float(arrays[0][index])
            op, hi, lo, close = (float(arrays[i][index]) for i in range(1, 5))
            volume = float(arrays[5][index] or 0)
            value = float(arrays[6][index] or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if not all(math.isfinite(v) for v in (timestamp, op, hi, lo, close, volume, value)):
            continue
        if timestamp <= 0 or min(op, hi, lo, close) <= 0 or volume < 0 or value < 0:
            continue
        if lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        day = datetime.fromtimestamp(timestamp, timezone.utc).astimezone(tehran).date().isoformat()
        candles.append({
            "time": day, "open": op, "high": hi, "low": lo, "close": close,
            "volume": volume, "value": value, "partial": False,
        })

    candles.sort(key=lambda item: item["time"])
    deduped = {item["time"]: item for item in candles}
    candles = list(deduped.values())
    if not candles:
        raise RuntimeError("Mofid history has no valid OHLC rows for " + symbol)

    latest = datetime.strptime(candles[-1]["time"], "%Y-%m-%d").date()
    target = datetime.strptime(market_date, "%Y-%m-%d").date()
    age = (target - latest).days
    if age < 0:
        raise RuntimeError("Mofid candle date is in the future for " + symbol)
    if age > 4:
        raise RuntimeError("Mofid latest candle is older than 4 calendar days for " + symbol)

    try:
        now = datetime.now(tehran)
        if candles[-1]["time"] == market_date and (now.hour * 60 + now.minute) < 12 * 60 + 30:
            candles[-1]["partial"] = True
    except Exception:
        pass

    ok, reason, cadence = validate_daily_cadence(candles)
    if not ok:
        label = "adjusted" if adjusted else "raw"
        raise RuntimeError(f"Mofid {label} daily cadence invalid for {symbol}: " +
                           json.dumps(cadence, ensure_ascii=False) + " (" + reason + ")")
    return candles[-1300:], cadence


def jalali_to_iso(value):
    """Convert BrsApi Jalali YYYY-MM-DD dates to Gregorian ISO dates."""
    text = str(value or "").strip().replace("/", "-")
    parts = text.split("-")
    if len(parts) != 3:
        raise ValueError("invalid BrsApi Jalali date")
    year, month, day = (int(part) for part in parts)
    return jdatetime.date(year, month, day).togregorian().isoformat()


def request_brsapi_candles(session, symbol, candle_type):
    """Fetch one documented BrsApi daily-candlestick dataset with global pacing."""
    global _brsapi_last_request
    api_key = (os.environ.get("BRS_API_KEY") or "").strip() or BRSAPI_PUBLIC_EXAMPLE_KEY
    with _brsapi_rate_lock:
        wait = BRSAPI_MIN_INTERVAL_SECONDS - (time.monotonic() - _brsapi_last_request)
        if wait > 0:
            time.sleep(wait)
        url = BASE + "/Candlestick.php"
        last_error = None
        for attempt in range(1, 4):
            try:
                response = session.get(
                    url,
                    params={"key": api_key, "type": str(candle_type), "l18": symbol},
                    headers={"Accept": "application/json, text/plain, */*"},
                    timeout=(10, 30),
                )
                _brsapi_last_request = time.monotonic()
                if response.status_code in (408, 425, 429, 500, 502, 503, 504):
                    raise RuntimeError("transient HTTP " + str(response.status_code))
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise RuntimeError("BrsApi candle response is not a JSON object")
                return payload
            except Exception as exc:
                last_error = exc
                _brsapi_last_request = time.monotonic()
                if attempt < 3:
                    time.sleep(1.5 * attempt)
        status_code = getattr(getattr(last_error, "response", None), "status_code", None)
        safe_detail = "HTTP {}".format(status_code) if status_code else type(last_error).__name__
        raise RuntimeError(
            "BrsApi Candlestick type={} failed after 3 attempts ({})".format(
                candle_type, safe_detail
            )
        ) from last_error


def decode_brsapi_daily(payload, symbol, candle_type, market_date):
    """Decode and validate BrsApi's documented raw/adjusted daily candle schema."""
    expected_key = "candle_daily" if int(candle_type) == 2 else "candle_daily_adjusted"
    rows = payload.get(expected_key)
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("BrsApi response missing " + expected_key)
    candles = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            day = jalali_to_iso(row.get("date"))
            op = float(row.get("open"))
            hi = float(row.get("high"))
            lo = float(row.get("low"))
            close = float(row.get("close"))
            volume = float(row.get("volume") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if not all(math.isfinite(v) for v in (op, hi, lo, close, volume)):
            continue
        if min(op, hi, lo, close) <= 0 or volume < 0:
            continue
        if lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        candles.append({
            "time": day, "open": op, "high": hi, "low": lo,
            "close": close, "volume": volume, "value": None, "partial": False,
        })
    candles.sort(key=lambda item: item["time"])
    deduped = {item["time"]: item for item in candles}
    candles = list(deduped.values())
    if not candles:
        raise RuntimeError("BrsApi returned no valid OHLC rows for " + symbol)
    latest = datetime.strptime(candles[-1]["time"], "%Y-%m-%d").date()
    target = datetime.strptime(market_date, "%Y-%m-%d").date()
    age = (target - latest).days
    if age < 0:
        raise RuntimeError("BrsApi candle date is in the future")
    if age > 4:
        raise RuntimeError("BrsApi latest candle is older than 4 calendar days")
    ok, reason, cadence = validate_daily_cadence(candles)
    if not ok:
        raise RuntimeError(reason + ": " + json.dumps(cadence, ensure_ascii=False))
    return candles[-1300:], cadence


def normalize_symbol(value):
    """Normalize Arabic/Persian spelling variants for symbol matching only."""
    text = unicodedata.normalize("NFC", str(value or ""))
    replacements = {
        "ي": "ی", "ى": "ی", "ك": "ک",
        "ۀ": "ه", "ة": "ه", "أ": "ا", "إ": "ا", "ٱ": "ا",
        "ـ": "", "\u200c": "", "\u200e": "", "\u200f": "",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    text = "".join(
        char for char in text
        if unicodedata.category(char) != "Mn"
        and not ("\u202a" <= char <= "\u202e")
    )
    return " ".join(text.split())


def resolve_tsetmc_ins_code(session, symbol, expected_isin=None):
    """Resolve the numeric TSETMC InsCode from its public symbol-search endpoint."""
    query = quote(symbol, safe="")
    url = f"https://cdn.tsetmc.com/api/Instrument/GetInstrumentSearch/{query}"
    response = request_with_retry(session, url)
    payload = response.json()
    rows = payload.get("instrumentSearch") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("TSETMC instrument search returned an unknown schema")
    exact = [
        row for row in rows
        if normalize_symbol(row.get("lVal18AFC")) == normalize_symbol(symbol)
        and str(row.get("insCode") or "").strip().isdigit()
    ]
    if expected_isin:
        isin_matches = [
            row for row in exact
            if str(row.get("cIsin") or row.get("instrumentIsin") or "").strip() == expected_isin
        ]
        if isin_matches:
            exact = isin_matches
    if len(exact) != 1:
        raise RuntimeError(
            "TSETMC symbol search did not resolve one exact instrument "
            f"(matches={len(exact)})"
        )
    return str(exact[0]["insCode"])



def request_mofid_bundle(session, isin):
    """Fetch raw and adjusted daily OHLCV through the Cloudflare Worker."""
    worker_base = getattr(session, "tsetmc_worker_url", "")
    if not worker_base:
        raise RuntimeError("TSETMC_WORKER_URL must point to the Cloudflare market-data Worker")
    url = worker_base + "/history/" + quote(isin, safe="") + "?days=3650"
    last_error = None
    for attempt in range(1, 4):
        try:
            response = session.get(
                url,
                headers={"Accept": "application/json"},
                timeout=(8, 50),
            )
            if response.status_code in (408, 425, 429, 500, 502, 503, 504):
                raise RuntimeError("transient HTTP " + str(response.status_code))
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("isin") != isin:
                raise RuntimeError("Mofid Worker returned a mismatched ISIN or unknown schema")
            if payload.get("source") != "Mofid Bourse View quotes/history":
                raise RuntimeError("Mofid Worker source marker is missing")
            if not isinstance(payload.get("raw"), dict):
                raise RuntimeError("Mofid Worker response is missing raw daily candles")
            return payload
        except Exception as exc:
            last_error = exc
            if attempt < 3:
                delay = 1.5 * attempt
                print("MOFID_RETRY attempt={}/3 delay={}s error={}".format(
                    attempt, delay, type(exc).__name__
                ), flush=True)
                time.sleep(delay)
    raise RuntimeError(
        "Mofid history request failed after 3 attempts: {}: {}".format(
            type(last_error).__name__, str(last_error)[:180]
        )
    ) from last_error


def fetch_symbol_daily(session, symbol, isin, market_date, cached_ins_code=None):
    """Fetch validated OHLCV from Mofid first, then BrsApi if Mofid has no usable raw history."""
    try:
        bundle = request_mofid_bundle(session, isin)
        candles, cadence = decode_mofid_daily(
            bundle["raw"], market_date, symbol, adjusted=False
        )
        adjusted_candles = []
        adjusted_error = bundle.get("adjustedError")
        if isinstance(bundle.get("adjusted"), dict):
            try:
                adjusted_candles, _ = decode_mofid_daily(
                    bundle["adjusted"], market_date, symbol, adjusted=True
                )
            except Exception as exc:
                adjusted_error = str(exc)[:220]
        elif not adjusted_error:
            adjusted_error = "Mofid Worker did not return adjusted candles"
        return None, candles[-1300:], cadence, "Mofid-BourseView-OHLC", adjusted_candles, adjusted_error
    except Exception as mofid_error:
        api_key = (os.environ.get("BRS_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "Mofid Bourse View failed; BrsApi fallback skipped because BRS_API_KEY is not configured: "
                + str(mofid_error)[:180]
            ) from mofid_error
        print("MOFID_FALLBACK_BRSAPI symbol={} reason={}".format(
            symbol, str(mofid_error)[:160]
        ), flush=True)
        try:
            raw_payload = request_brsapi_candles(session, symbol, 2)
            candles, cadence = decode_brsapi_daily(raw_payload, symbol, 2, market_date)
        except Exception as brs_error:
            raise RuntimeError(
                "Mofid failed: {}; BrsApi fallback failed: {}".format(
                    str(mofid_error)[:100], str(brs_error)[:120]
                )
            ) from brs_error
        adjusted_candles = []
        adjusted_error = None
        try:
            adjusted_payload = request_brsapi_candles(session, symbol, 3)
            adjusted_candles, _ = decode_brsapi_daily(
                adjusted_payload, symbol, 3, market_date
            )
        except Exception as exc:
            adjusted_error = str(exc)[:220]
        return None, candles[-1300:], cadence, "BrsApi-Candlestick", adjusted_candles, adjusted_error


def _valid_daily_file(path, isin, market_date, min_count=3):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("dataVersion") != DATA_VERSION or payload.get("source") not in {SOURCE_RAW, SOURCE_BRSAPI_RAW}:
            return False
        valid, _ = validate_daily_cache_payload(
            payload, expected_isin=isin, market_date=market_date,
            max_age_days=4, min_count=min_count,
        )
        return valid
    except Exception:
        return False


def main():
    if not MARKET_FILE.exists():
        raise RuntimeError("data/market.json is missing; publish the market snapshot first")
    market_data = json.loads(MARKET_FILE.read_text(encoding="utf-8"))
    market = market_data.get("market") or []
    market_date = market_data.get("marketDate")
    if not market or not market_date:
        raise RuntimeError("Market symbols/date missing from data/market.json")

    CANDLE_DIR.mkdir(parents=True, exist_ok=True)
    previous_status = {}
    if STATUS_FILE.exists():
        try:
            previous_status = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    same_market_day = previous_status.get("marketDate") == market_date
    missing_only = os.environ.get("CANDLE_MISSING_ONLY", "").strip().lower() in {"1", "true", "yes"}
    instrument_map = {}
    if INSTRUMENT_MAP_FILE.exists():
        try:
            saved_map = json.loads(INSTRUMENT_MAP_FILE.read_text(encoding="utf-8"))
            instrument_map = saved_map.get("instruments") or {}
        except Exception:
            instrument_map = {}
    success, failed, insufficient_history, skipped, total = 0, [], [], 0, 0
    stale_cache = []
    daily_bars_total, median_gaps = 0, []
    pending = []
    worker_local = threading.local()
    started_at = time.monotonic()

    for row in market:
        isin = str(row.get("instrumentIsin") or "").strip()
        symbol = str(row.get("symbol") or "").strip()
        if not isin or not symbol:
            skipped += 1
            continue
        total += 1
        target = CANDLE_DIR / (isin + ".json")
        # Backfill mode is deliberately non-destructive: never overwrite an existing archive file.
        if missing_only and target.exists():
            skipped += 1
            continue
        if same_market_day and target.exists():
            try:
                cached = json.loads(target.read_text(encoding="utf-8"))
                cache_valid, _ = validate_daily_cache_payload(
                    cached, expected_isin=isin, market_date=market_date,
                    max_age_days=4, min_count=3,
                )
                cache_valid = (
                    cache_valid
                    and cached.get("dataVersion") == DATA_VERSION
                    and cached.get("source") in {SOURCE_RAW, SOURCE_BRSAPI_RAW}
                    and cached.get("adjustedSource") in {SOURCE_ADJUSTED, SOURCE_BRSAPI_ADJUSTED}
                    and int(cached.get("adjustedCandleCount") or 0) >= 3
                )
                if cache_valid and cached.get("marketDate") == market_date:
                    success += 1
                    daily_bars_total += int(cached.get("candleCount") or 0)
                    if cached.get("insCode"):
                        instrument_map[isin] = {
                            "symbol": symbol, "insCode": str(cached["insCode"]),
                            "updatedAtUtc": cached.get("fetchedAtUtc"),
                        }
                    continue
            except Exception:
                pass
        mapped = instrument_map.get(isin) or {}
        cached_ins_code = (
            str(mapped.get("insCode") or "").strip()
            if str(mapped.get("symbol") or "") == symbol else ""
        )
        pending.append((row, symbol, isin, target, cached_ins_code))

    def fetch_and_store(item):
        row, symbol, isin, target, cached_ins_code = item
        # Each worker owns its own requests.Session; sharing a Session across
        # threads can corrupt connection state and is not thread-safe.
        if not hasattr(worker_local, "session"):
            worker_local.session = create_session()
        try:
            ins_code, candles, cadence, provider, adjusted_candles, adjusted_error = fetch_symbol_daily(
                worker_local.session, symbol, isin, market_date, cached_ins_code
            )
            record = {
                "dataVersion": DATA_VERSION,
                "isin": isin, "symbol": symbol, "insCode": ins_code,
                "marketDate": market_date,
                "latestCandleDate": candles[-1]["time"],
                "source": SOURCE_BRSAPI_RAW if provider == "BrsApi-Candlestick" else SOURCE_RAW,
                "adjustedSource": (
                    SOURCE_BRSAPI_ADJUSTED if provider == "BrsApi-Candlestick" and adjusted_candles
                    else SOURCE_ADJUSTED if adjusted_candles else None
                ),
                "adjustedCandleCount": len(adjusted_candles),
                "adjustedCandles": adjusted_candles,
                "adjustedError": adjusted_error,
                "interval": "daily", "historyRange": "up-to-3650-calendar-days",
                "provider": ("BrsApi Candlestick fallback" if provider == "BrsApi-Candlestick" else "Mofid Bourse View OHLC by ISIN"),
                "frequencyValidated": True, "cadence": cadence,
                "fetchedAtUtc": datetime.now(timezone.utc).isoformat(),
                "candleCount": len(candles), "candles": candles,
            }
            temp = target.with_suffix(".json.tmp")
            temp.write_text(
                json.dumps(record, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            temp.replace(target)
            time.sleep(PAUSE_SECONDS)
            return {"ok": True, "isin": isin, "symbol": symbol,
                    "bars": len(candles), "insCode": ins_code,
                    "medianGap": cadence.get("medianCalendarGapDays"),
                    "provider": provider}
        except Exception as exc:
            time.sleep(PAUSE_SECONDS)
            error_text = str(exc)[:240]
            return {"ok": False, "isin": isin, "symbol": symbol,
                    "insufficient_history": error_text.startswith("INSUFFICIENT_HISTORY:"),
                    "error": error_text}

    # Bounded parallelism reduces the full-market refresh wall time while
    # retaining per-symbol validation, retries, and atomic cache replacement.
    max_workers = max(2, min(6, int(os.environ.get('DAILY_CANDLE_WORKERS', '4'))))
    completed = 0
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(fetch_and_store, item) for item in pending]
        for future in as_completed(futures):
            result = future.result()
            completed += 1
            if result["ok"]:
                success += 1
                daily_bars_total += result["bars"]
                if result["insCode"]:
                    instrument_map[result["isin"]] = {
                        "symbol": result["symbol"], "insCode": result["insCode"],
                        "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
                    }
                if result["medianGap"] is not None:
                    median_gaps.append(float(result["medianGap"]))
            else:
                target_list = insufficient_history if result.get("insufficient_history") else failed
                target_list.append({
                    "isin": result["isin"], "symbol": result["symbol"],
                    "error": result["error"],
                })
                # Preserve and explicitly report a still-valid prior cache when
                # the upstream source is temporarily unreachable.
                cached_path = CANDLE_DIR / (result["isin"] + ".json")
                if _valid_daily_file(cached_path, result["isin"], market_date, min_count=3):
                    try:
                        cached_payload = json.loads(cached_path.read_text(encoding="utf-8"))
                        stale_cache.append({
                            "isin": result["isin"], "symbol": result["symbol"],
                            "cacheMarketDate": cached_payload.get("marketDate"),
                            "latestCandleDate": cached_payload.get("latestCandleDate"),
                        })
                    except Exception:
                        pass
            if completed % 25 == 0 or completed == len(pending):
                INSTRUMENT_MAP_FILE.parent.mkdir(parents=True, exist_ok=True)
                temp_map = INSTRUMENT_MAP_FILE.with_suffix(".json.tmp")
                temp_map.write_text(json.dumps({
                    "dataVersion": 1,
                    "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
                    "instruments": instrument_map,
                }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                temp_map.replace(INSTRUMENT_MAP_FILE)
                elapsed = time.monotonic() - started_at
                print(json.dumps({
                    "progress": completed, "pendingSymbols": len(pending),
                    "marketSymbols": len(market), "success": success,
                    "failed": len(failed), "dailyBars": daily_bars_total,
                    "workers": max_workers, "elapsedSeconds": round(elapsed, 1),
                    "cachedInsCodes": 0,
                    "estimatedRemainingSeconds": round((elapsed / completed) * (len(pending) - completed), 1) if completed else None,
                }, ensure_ascii=False))

    if instrument_map:
        INSTRUMENT_MAP_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp_map = INSTRUMENT_MAP_FILE.with_suffix(".json.tmp")
        temp_map.write_text(json.dumps({
            "dataVersion": 1,
            "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
            "instruments": instrument_map,
        }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temp_map.replace(INSTRUMENT_MAP_FILE)

    # Index history remains sequential and uses a dedicated session.
    session = create_session()
    market_indices, sector_indices = {}, {}
    for slug in MARKET_INDEX_SLUGS + SECTOR_INDEX_SLUGS:
        encoded = quote(slug, safe="")
        url = f"https://tindex.app/_data/indicators/{encoded}/history/?range=6m&lang=en"
        try:
            response = request_with_retry(session, url, headers={"Referer": "https://tindex.app/en/indicators/tse-sectors/"})
            response.raise_for_status()
            result = response.json()
            if not result.get("success") or not (result.get("data") or {}).get("points"):
                raise RuntimeError(result.get("message") or "No index history")
            target_map = market_indices if slug in MARKET_INDEX_SLUGS else sector_indices
            target_map[slug] = result["data"]
        except Exception as exc:
            print("INDEX_ERROR", slug, type(exc).__name__, str(exc)[:160])
        time.sleep(0.25)

    INDICES_FILE.write_text(json.dumps({
        "marketDate": market_date,
        "fetchedAtUtc": datetime.now(timezone.utc).isoformat(),
        "source": "Tindex public index history route",
        "marketIndices": market_indices,
        "sectorIndices": sector_indices,
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    error_categories = {
        "stale_history": sum("older than 4 calendar days" in item.get("error", "") for item in failed),
        "empty_or_mismatched_arrays": sum("arrays are empty or have mismatched lengths" in item.get("error", "") for item in failed),
        "insufficient_history": len(insufficient_history) + sum("INSUFFICIENT_HISTORY" in item.get("error", "") for item in failed),
        "network_or_upstream": sum(
            any(token in item.get("error", "").lower() for token in (
                "timeout", "timed out", "http ", "upstream", "connection", "502", "503", "429"
            )) for item in failed
        ),
        "other": 0,
    }
    error_categories["other"] = max(
        0, len(failed) - error_categories["stale_history"]
        - error_categories["empty_or_mismatched_arrays"]
        - error_categories["insufficient_history"]
        - error_categories["network_or_upstream"]
    )

    status = {
        "dataVersion": DATA_VERSION, "interval": "daily",
        "frequencyValidation": "at least 3 unique daily bars; median calendar gap <= 4.5 days; recent minimum scales with observed history span",
        "marketDate": market_date,
        "fetchedAtUtc": datetime.now(timezone.utc).isoformat(),
        "source": "Mofid Bourse View with BrsApi Candlestick fallback",
        "marketSymbols": len(market), "attempted": total,
        "runMode": "missing-only" if missing_only else "full-refresh",
        "preexistingFilesSkipped": skipped if missing_only else 0,
        "missingFilesAttempted": len(pending),
        "successfulSymbols": success,
        "symbolsWith3PlusValidDailyCandles": sum(
            1 for row in market
            if _valid_daily_file(
                CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json"),
                str(row.get("instrumentIsin") or ""), market_date, min_count=3,
            )
        ),
        "symbolsWith50PlusCandles": sum(
            1 for row in market
            if _valid_daily_file(
                CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json"),
                str(row.get("instrumentIsin") or ""), market_date, min_count=50,
            )
        ),
        "symbolsWithShortHistory": sum(
            1 for row in market
            if _valid_daily_file(
                CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json"),
                str(row.get("instrumentIsin") or ""), market_date, min_count=3,
            ) and not _valid_daily_file(
                CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json"),
                str(row.get("instrumentIsin") or ""), market_date, min_count=50,
            )
        ),
        "failedCount": len(failed),
        "errorCategories": error_categories,
        "insufficientHistoryCount": len(insufficient_history),
        "staleCacheCount": len(stale_cache),
        "staleCache": stale_cache[:100],
        "freshCoveragePercent": round((success / max(1, total - skipped)) * 100, 1) if total > skipped else 0,
        "degraded": bool(stale_cache) or bool(failed),
        "insufficientHistory": insufficient_history[:100], "marketIndexCount": len(market_indices),
        "sectorIndexCount": len(sector_indices),
        "indexHistoryCount": len(market_indices) + len(sector_indices),
        "skippedCount": skipped, "failed": failed[:100],
        "averageMedianCalendarGapDays": round(statistics.mean(median_gaps), 2) if median_gaps else None,
        "totalDailyBars": daily_bars_total,
        "instrumentMapCount": len(instrument_map),
        "workers": max_workers,
        "elapsedSeconds": round(time.monotonic() - started_at, 1),
    }
    STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(status, ensure_ascii=False))
    eligible_total = total - skipped - len(insufficient_history)
    usable_with_recent_cache = success + len(stale_cache)
    required_coverage = max(1, int(eligible_total * 0.70)) if eligible_total else 0
    if eligible_total > 0 and usable_with_recent_cache < required_coverage:
        message = (
            f"Only {success} fresh + {len(stale_cache)} recent cached / "
            f"{eligible_total} symbols have usable validated daily OHLC history"
        )
        if missing_only:
            # Missing-only backfills are incremental: publish every individually
            # validated success and the failure report, then retry only files
            # that remain absent on the next run. Never discard good partial work
            # because the whole missing set did not reach the full-refresh threshold.
            print("PARTIAL_BACKFILL_PUBLISH: " + message, flush=True)
        else:
            raise RuntimeError(message)
    if stale_cache:
        print(
            "DEGRADED_CACHE_FALLBACK: fresh={} recent_cached={} total_usable={}".format(
                success, len(stale_cache), usable_with_recent_cache
            ), flush=True
        )


if __name__ == "__main__":
    main()
