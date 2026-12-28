#!/usr/bin/env python3
"""Download daily TSETMC OHLC candles through Tindex's public chart data route."""
import json
import time
import urllib.parse
from datetime import datetime, timezone, date, timedelta
from pathlib import Path

import requests

MARKET_FILE = Path("data/market.json")
CANDLE_DIR = Path("data/candles")
STATUS_FILE = Path("data/candles-status.json")
INDICES_FILE = Path("data/indices.json")
BASE = "https://tindex.app/_data/stock-market/symbol"
PAUSE_SECONDS = 0.40
TIMEOUT_SECONDS = 15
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
    "tse-sector-electrical-machinery", "tse-sector-machinery-and-equipment",
    "tse-sector-financial-auxiliary-services", "tse-sector-petroleum-products",
    "tse-sector-other-financial-intermediation", "tse-sector-utilities",
    "tse-sector-rubber-and-plastic", "tse-sector-industrial-conglomerates",
    "tse-sector-fabricated-metal-products",
]


def decode_candles(payload):
    data = payload.get("data") or {}
    ts = data.get("t") or []
    opens, highs, lows, closes = (data.get(k) or [] for k in ("o", "h", "l", "c"))
    n = min(len(ts), len(opens), len(highs), len(lows), len(closes))
    if n == 0:
        return []
    epoch_days = []
    current = int(ts[0])
    epoch_days.append(current)
    for delta in ts[1:n]:
        current += int(delta)
        epoch_days.append(current)

    partial_raw = data.get("partial") or []
    if len(partial_raw) == n and all(isinstance(x, bool) for x in partial_raw):
        partial_indices = {i for i, flag in enumerate(partial_raw) if flag}
    else:
        partial_indices = {int(x) for x in partial_raw if isinstance(x, (int, float))}

    epoch = date(1970, 1, 1)
    candles = []
    for i in range(n):
        op, hi, lo, close = (float(arr[i]) for arr in (opens, highs, lows, closes))
        # TSETMC can return zero-filled bars for suspension/data gaps.
        if min(op, hi, lo, close) <= 0 or lo > min(op, close) or hi < max(op, close) or lo > hi:
            continue
        day = epoch + timedelta(days=epoch_days[i])
        day_text = day.isoformat()
        candles.append({
            "time": day_text,
            "open": op,
            "high": hi,
            "low": lo,
            "close": close,
            "volume": None,
            "value": None,
            "partial": i in partial_indices,
        })
    return candles


def main():
    if not MARKET_FILE.exists():
        raise RuntimeError("data/market.json is missing; publish the Agah market snapshot first")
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
            previous_status = {}
    same_market_day = previous_status.get("marketDate") == market_date
    session = requests.Session()
    session.headers.update({
        "Accept": "application/json",
        "Origin": "https://tindex.app",
        "User-Agent": "Mozilla/5.0 (compatible; ShekarAlfaX2/1.0; daily OHLC cache)",
    })

    success = 0
    failed = []
    skipped = 0
    total = 0
    started = time.time()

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
                if cached.get("marketDate") == market_date and cached.get("historyRange") == "5y":
                    success += 1
                    continue
            except Exception:
                pass
        slug = TINDEX_SLUG_OVERRIDES.get(symbol, symbol.replace(" ", "-"))
        encoded = urllib.parse.quote(slug, safe="")
        url = f"{BASE}/{encoded}/candles?range=5y&interval=daily"
        headers = {"Referer": f"https://tindex.app/en/stocks/{encoded}/chart/"}

        candles = []
        last_error = None
        for attempt in range(3):
            try:
                response = session.get(url, headers=headers, timeout=TIMEOUT_SECONDS)
                if response.status_code == 429:
                    wait = int(response.headers.get("Retry-After") or (2 ** (attempt + 1)))
                    time.sleep(min(wait, 20))
                    continue
                if response.status_code in (400, 404, 410):
                    last_error = f"HTTP {response.status_code}: symbol/history not found"
                    break
                if response.status_code >= 500:
                    last_error = f"HTTP {response.status_code}: upstream server error"
                    if attempt < 2:
                        time.sleep(1.5 * (attempt + 1))
                    continue
                response.raise_for_status()
                result = response.json()
                if not result.get("success"):
                    last_error = str(result.get("message") or "Tindex returned success=false")[:180]
                    break
                candles = decode_candles(result)
                if len(candles) < 20:
                    last_error = f"Only {len(candles)} complete OHLC bars"
                    break
                last_error = None
                break
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:180]}"
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {str(exc)[:180]}"
                break

        if last_error is None:
            record = {
                "isin": isin,
                "symbol": symbol,
                "marketDate": market_date,
                "source": "TSETMC via Tindex public chart route",
                "historyRange": "5y",
                "fetchedAtUtc": datetime.now(timezone.utc).isoformat(),
                "candleCount": len(candles),
                "candles": candles,
            }
            target.write_text(json.dumps(record, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            success += 1
        else:
            failed.append({"isin": isin, "symbol": symbol, "error": last_error})

        if total % 25 == 0:
            elapsed = round(time.time() - started, 1)
            print(json.dumps({
                "progress": total, "marketSymbols": len(market), "success": success,
                "failed": len(failed), "elapsedSeconds": elapsed,
            }, ensure_ascii=False))
        time.sleep(PAUSE_SECONDS)

    # Store daily market-wide and industry index history for regime confirmation.
    market_indices = {}
    sector_indices = {}
    for slug in MARKET_INDEX_SLUGS + SECTOR_INDEX_SLUGS:
        encoded_slug = urllib.parse.quote(slug, safe="")
        index_url = f"https://tindex.app/_data/indicators/{encoded_slug}/history/?range=6m&lang=en"
        try:
            response = session.get(index_url, headers={"Referer": "https://tindex.app/en/indicators/tse-sectors/"}, timeout=TIMEOUT_SECONDS)
            response.raise_for_status()
            result = response.json()
            if not result.get("success") or not (result.get("data") or {}).get("points"):
                raise RuntimeError(result.get("message") or "No index history")
            target_map = market_indices if slug in MARKET_INDEX_SLUGS else sector_indices
            target_map[slug] = result["data"]
        except Exception as exc:
            print("INDEX_ERROR", slug, type(exc).__name__, str(exc)[:160])
        time.sleep(0.35)

    indices_record = {
        "marketDate": market_date,
        "fetchedAtUtc": datetime.now(timezone.utc).isoformat(),
        "source": "Tindex public history route",
        "marketIndices": market_indices,
        "sectorIndices": sector_indices,
    }
    INDICES_FILE.write_text(json.dumps(indices_record, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    status = {
        "marketDate": market_date,
        "fetchedAtUtc": datetime.now(timezone.utc).isoformat(),
        "source": "TSETMC via Tindex public chart route",
        "marketSymbols": len(market),
        "attempted": total,
        "successfulSymbols": success,
        "symbolsWith50PlusCandles": sum(
            1 for row in market
            if (CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json")).exists()
            and json.loads((CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json")).read_text(encoding="utf-8")).get("marketDate") == market_date
            and json.loads((CANDLE_DIR / (str(row.get("instrumentIsin") or "") + ".json")).read_text(encoding="utf-8")).get("candleCount", 0) >= 50
        ),
        "failedCount": len(failed),
        "marketIndexCount": len(market_indices),
        "sectorIndexCount": len(sector_indices),
        "indexHistoryCount": len(market_indices) + len(sector_indices),
        "skippedCount": skipped,
        "failed": failed[:100],
        "elapsedSeconds": round(time.time() - started, 1),
    }
    STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(status, ensure_ascii=False))
    if success < max(1, int(total * 0.70)):
        raise RuntimeError(f"Only {success}/{total} symbols received usable OHLC history")


if __name__ == "__main__":
    main()
