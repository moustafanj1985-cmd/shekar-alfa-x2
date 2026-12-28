#!/usr/bin/env python3
"""Fetch public Agah market snapshots and publish same-origin JSON for GitHub Pages."""
import json
import os
import sys
from datetime import datetime, timezone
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
    sector_medians = {}
    for sector, values in sector_pes.items():
        values.sort()
        sector_medians[sector] = values[(len(values) - 1) // 2]

    prelim = [
        row for row in screener
        if isinstance(row.get("PToE"), (int, float))
        and 0 < row["PToE"] < 12
        and row.get("SectorCode") is not None
        and row["PToE"] < sector_medians.get(str(row["SectorCode"]), float("inf"))
        and (row.get("MaximumCashFlow") or 0) > 0
        and (row.get("CustomerPowerByFormula") or 0) >= 1.5
        and (row.get("SuspiciousValue") or 0) >= 2
    ]
    detail_stats = {}
    import time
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

    fetched_at = datetime.now(timezone.utc).isoformat()
    trade_dates = [str(row.get("LastTradeDateTime", ""))[:10] for row in screener if row.get("LastTradeDateTime")]
    market_date = max(trade_dates) if trade_dates else datetime.now().date().isoformat()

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
        "source": "Agah public market API",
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
        "sectorMedianPe": sector_medians,
        "detailStats": detail_stats,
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
