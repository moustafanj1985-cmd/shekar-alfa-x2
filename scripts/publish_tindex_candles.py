#!/usr/bin/env python3
"""Publish real daily OHLCV history from TSETMC ChartData.

The previous Tindex route returned weekly-looking bars for some symbols despite
an interval=daily request. This collector now uses TSETMC's daily ChartData
endpoint directly and rejects histories whose cadence is not genuinely daily.
"""
import json
import os
import statistics
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, date, timedelta
from pathlib import Path
from urllib.parse import quote

import requests
from candle_validation import validate_daily_cache_payload
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

MARKET_FILE = Path("data/market.json")
CANDLE_DIR = Path("data/candles")
STATUS_FILE = Path("data/candles-status.json")
INDICES_FILE = Path("data/indices.json")
BASE = "https://cdn.tsetmc.com/api"
PAUSE_SECONDS = 0.12
TIMEOUT = (8, 25)
DATA_VERSION = 2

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
    retry = Retry(
        total=3, connect=3, read=2, backoff_factor=0.7,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",), raise_on_status=False,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.headers.update(HEADERS)
    return session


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
    """Reject weekly/monthly bars masquerading as daily history."""
    dates = []
    for candle in candles:
        try:
            dates.append(datetime.strptime(candle["time"], "%Y-%m-%d").date())
        except (KeyError, TypeError, ValueError):
            return False, "تاریخ کندل نامعتبر است", {}
    dates = sorted(set(dates))
    if len(dates) < 50:
        return False, f"تاریخچه روزانه کافی نیست: {len(dates)} کندل", {"uniqueDates": len(dates)}
    gaps = [(b - a).days for a, b in zip(dates[-41:-1], dates[-40:]) if b > a]
    median_gap = statistics.median(gaps) if gaps else None
    cutoff = dates[-1] - timedelta(days=60)
    recent_count = sum(1 for d in dates if d >= cutoff)
    diagnostics = {
        "uniqueDates": len(dates),
        "medianCalendarGapDays": median_gap,
        "barsLast60CalendarDays": recent_count,
        "latestDate": dates[-1].isoformat(),
    }
    if median_gap is None or median_gap > 3.5 or recent_count < 12:
        return False, "تناوب کندل‌ها روزانه نیست یا داده روزانه اخیر ناکافی است", diagnostics
    return True, "daily cadence verified", diagnostics


def decode_tsetmc_daily(payload, market_date):
    records = payload.get("closingPriceChartData") if isinstance(payload, dict) else None
    if not isinstance(records, list) or not records:
        raise RuntimeError("TSETMC ChartData پاسخ closingPriceChartData خالی داد")
    candles = []
    for row in records:
        day = parse_date(row.get("dEven") or row.get("date"))
        if not day:
            continue
        op = number(row, "pFirst", "priceFirst", "open")
        hi = number(row, "pMax", "priceMax", "high")
        lo = number(row, "pMin", "priceMin", "low")
        close = number(row, "pClosing", "closingPrice", "close", "pDrCotVal")
        if None in (op, hi, lo, close):
            continue
        if lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        volume = number(row, "qTotTran5J", "tradeVolume", "volume")
        value = number(row, "qTotCap", "tradeValue", "value")
        candles.append({
            "time": day, "open": op, "high": hi, "low": lo, "close": close,
            "volume": volume, "value": value, "partial": False,
        })
    candles.sort(key=lambda x: x["time"])
    deduped = {c["time"]: c for c in candles}
    candles = list(deduped.values())
    if not candles:
        raise RuntimeError("TSETMC ChartData هیچ کندل OHLC معتبر نداشت")

    latest = datetime.strptime(candles[-1]["time"], "%Y-%m-%d").date()
    target = datetime.strptime(market_date, "%Y-%m-%d").date()
    age = (target - latest).days
    if age < 0:
        raise RuntimeError(f"تاریخ کندل آینده است: {candles[-1]['time']} > {market_date}")
    if age > 14:
        raise RuntimeError(f"آخرین کندل بیش از ۱۴ روز قدیمی است: {candles[-1]['time']}")

    # During the live session, the current daily bar is incomplete and must
    # never participate in completed-daily technical confirmations.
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


def fetch_symbol_daily(session, symbol, isin, market_date):
    search_url = BASE + "/Instrument/GetInstrumentSearch/" + quote(str(symbol), safe="")
    search = session.get(search_url, timeout=TIMEOUT)
    search.raise_for_status()
    matches = (search.json() or {}).get("instrumentSearch") or []
    exact = [x for x in matches if str(x.get("cIsin") or "").strip().upper() == str(isin).strip().upper()]
    if not exact:
        exact = [x for x in matches if str(x.get("lVal18AFC") or "").strip() == str(symbol).strip()]
    if not exact or not exact[0].get("insCode"):
        raise RuntimeError("تطبیق دقیق نماد/ISIN در TSETMC ناموفق بود")
    ins_code = str(exact[0]["insCode"])
    url = BASE + "/ClosingPrice/GetChartData/" + ins_code + "/D"
    response = session.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    candles, cadence = decode_tsetmc_daily(response.json(), market_date)
    return ins_code, candles, cadence



def fetch_brsapi_daily(symbol, isin, market_date):
    """Independent BrsApi history provider; requires BRS_API_KEY repository secret."""
    api_key = os.getenv("BRS_API_KEY") or os.getenv("TSETMC_API_KEY")
    if not api_key:
        raise RuntimeError("BRS_API_KEY is not configured")
    try:
        import jdatetime
    except ImportError as exc:
        raise RuntimeError("jdatetime dependency is unavailable") from exc

    response = requests.get(
        "https://Api.BrsApi.ir/Tsetmc/History.php",
        params={"key": api_key, "type": "0", "l18": symbol},
        headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, dict):
        rows = payload.get("data") or payload.get("history") or payload.get("result") or []
    else:
        rows = payload
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("BrsApi returned no daily history rows")

    candles = []
    for row in rows:
        raw_date = str(row.get("date") or "").strip()
        try:
            parts = raw_date.replace("/", "-").split("-")
            if len(parts) != 3:
                continue
            year, month, day = map(int, parts)
            if year < 1700:
                gregorian = jdatetime.date(year, month, day).togregorian()
            else:
                gregorian = date(year, month, day)
            day_text = gregorian.isoformat()
        except (TypeError, ValueError):
            continue

        def val(key):
            try:
                x = float(row.get(key))
                return x if x > 0 else None
            except (TypeError, ValueError):
                return None

        op, hi, lo, close = val("pf"), val("pmax"), val("pmin"), val("pc")
        if None in (op, hi, lo, close) or lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        candles.append({
            "time": day_text, "open": op, "high": hi, "low": lo, "close": close,
            "volume": val("tvol"), "value": val("tval"), "partial": False,
        })

    candles.sort(key=lambda x: x["time"])
    candles = list({c["time"]: c for c in candles}.values())
    if not candles:
        raise RuntimeError("BrsApi had no complete OHLC rows")
    latest = datetime.strptime(candles[-1]["time"], "%Y-%m-%d").date()
    target = datetime.strptime(market_date, "%Y-%m-%d").date()
    age = (target - latest).days
    if age < 0 or age > 14:
        raise RuntimeError(f"BrsApi history is stale or future-dated: {candles[-1]['time']}")
    ok, reason, cadence = validate_daily_cadence(candles)
    if not ok:
        raise RuntimeError("BrsApi: " + reason + ": " + json.dumps(cadence, ensure_ascii=False))
    return "brsapi:" + str(isin), candles[-1300:], cadence


def fetch_best_daily(symbol, isin, market_date, tsetmc_session):
    """Race independent providers; publish the first fully validated daily series."""
    providers = []
    if os.getenv("BRS_API_KEY") or os.getenv("TSETMC_API_KEY"):
        providers.append(("BrsApi", lambda: fetch_brsapi_daily(symbol, isin, market_date)))
    providers.append(("TSETMC-CDN", lambda: fetch_symbol_daily(
        tsetmc_session, symbol, isin, market_date
    )))
    pool = ThreadPoolExecutor(max_workers=len(providers))
    futures = {pool.submit(fn): name for name, fn in providers}
    errors = []
    try:
        for future in as_completed(futures):
            provider = futures[future]
            try:
                result = future.result()
                for other in futures:
                    if other is not future:
                        other.cancel()
                pool.shutdown(wait=False, cancel_futures=True)
                return provider, result
            except Exception as exc:
                errors.append(f"{provider}: {str(exc)[:180]}")
        raise RuntimeError("All daily history providers failed: " + " | ".join(errors))
    finally:
        # Do not block a successful fast provider on a slower fallback server.
        pool.shutdown(wait=False, cancel_futures=True)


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
    success, failed, skipped, total = 0, [], 0, 0
    daily_bars_total, median_gaps = 0, []
    provider_counts = {}
    pending = []
    worker_local = threading.local()

    for row in market:
        isin = str(row.get("instrumentIsin") or "").strip()
        symbol = str(row.get("symbol") or "").strip()
        if not isin or not symbol:
            skipped += 1
            continue
        total += 1
        target = CANDLE_DIR / (isin + ".json")
        if same_market_day and target.exists():
            try:
                cached = json.loads(target.read_text(encoding="utf-8"))
                cache_valid, _ = validate_daily_cache_payload(
                    cached, expected_isin=isin, market_date=market_date,
                    max_age_days=0, min_count=50,
                )
                if cache_valid and cached.get("marketDate") == market_date:
                    success += 1
                    daily_bars_total += int(cached.get("candleCount") or 0)
                    continue
            except Exception:
                pass
        pending.append((row, symbol, isin, target))

    def fetch_and_store(item):
        row, symbol, isin, target = item
        # Each worker owns its own requests.Session; sharing a Session across
        # threads can corrupt connection state and is not thread-safe.
        if not hasattr(worker_local, "session"):
            worker_local.session = create_session()
        try:
            provider, (ins_code, candles, cadence) = fetch_best_daily(
                symbol, isin, market_date, worker_local.session
            )
            record = {
                "dataVersion": DATA_VERSION,
                "isin": isin, "symbol": symbol, "insCode": ins_code,
                "marketDate": market_date,
                "latestCandleDate": candles[-1]["time"],
                "source": provider,
                "interval": "daily", "historyRange": "all-available",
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
            return {"ok": True, "provider": provider, "bars": len(candles),
                    "medianGap": cadence.get("medianCalendarGapDays")}
        except Exception as exc:
            time.sleep(PAUSE_SECONDS)
            return {"ok": False, "isin": isin, "symbol": symbol,
                    "error": str(exc)[:240]}

    # Bounded parallelism reduces the full-market refresh wall time while
    # retaining per-symbol validation, retries, and atomic cache replacement.
    max_workers = 10
    completed = 0
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(fetch_and_store, item) for item in pending]
        for future in as_completed(futures):
            result = future.result()
            completed += 1
            if result["ok"]:
                success += 1
                provider_counts[result["provider"]] = provider_counts.get(result["provider"], 0) + 1
                daily_bars_total += result["bars"]
                if result["medianGap"] is not None:
                    median_gaps.append(float(result["medianGap"]))
            else:
                failed.append({
                    "isin": result["isin"], "symbol": result["symbol"],
                    "error": result["error"],
                })
            if completed % 25 == 0 or completed == len(pending):
                print(json.dumps({
                    "progress": completed, "pendingSymbols": len(pending),
                    "marketSymbols": len(market), "success": success,
                    "failed": len(failed), "dailyBars": daily_bars_total,
                    "workers": max_workers,
                }, ensure_ascii=False))

    # Index history remains sequential and uses a dedicated session.
    session = create_session()
    market_indices, sector_indices = {}, {}
    for slug in MARKET_INDEX_SLUGS + SECTOR_INDEX_SLUGS:
        encoded = quote(slug, safe="")
        url = f"https://tindex.app/_data/indicators/{encoded}/history/?range=6m&lang=en"
        try:
            response = session.get(url, headers={"Referer": "https://tindex.app/en/indicators/tse-sectors/"}, timeout=TIMEOUT)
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

    status = {
        "dataVersion": DATA_VERSION, "interval": "daily",
        "frequencyValidation": "median gap <= 3.5 calendar days and >= 12 bars in latest 60 days",
        "marketDate": market_date,
        "fetchedAtUtc": datetime.now(timezone.utc).isoformat(),
        "source": "parallel providers: BrsApi History.php + TSETMC CDN ChartData (first valid response)",
        "providerCounts": provider_counts,
        "marketSymbols": len(market), "attempted": total,
        "successfulSymbols": success,
        "symbolsWith50PlusCandles": sum(
            1 for row in market
            if (CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json")).exists()
            and json.loads((CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json")).read_text(encoding="utf-8")).get("dataVersion") == DATA_VERSION
            and json.loads((CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json")).read_text(encoding="utf-8")).get("candleCount", 0) >= 50
        ),
        "failedCount": len(failed), "marketIndexCount": len(market_indices),
        "sectorIndexCount": len(sector_indices),
        "indexHistoryCount": len(market_indices) + len(sector_indices),
        "skippedCount": skipped, "failed": failed[:100],
        "averageMedianCalendarGapDays": round(statistics.mean(median_gaps), 2) if median_gaps else None,
        "totalDailyBars": daily_bars_total,
    }
    STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(status, ensure_ascii=False))
    if success < max(1, int(total * 0.70)):
        raise RuntimeError(f"Only {success}/{total} symbols received validated daily OHLC history")


if __name__ == "__main__":
    main()
