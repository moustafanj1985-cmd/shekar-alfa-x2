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

def get_json(session, name, url):
    response = session.get(url, headers=HEADERS, timeout=30)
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
        "Symbol", "CompanyName", "InstrumentIsin", "IndustryCode", "PToE", "Eps", "Roe",
        "IndividualBuyMinusSellPerCapital", "IndividualBuyPerCapita", "IndividualSellPerCapita",
        "CustomerPowerByFormula", "SuspiciousValue", "LastPrice", "TradeQuantity", "TradeCapital",
        "ReturnOf30DaysAgo", "ReturnOf365DaysAgo",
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

    output = {
        "source": "Agah public market API",
        "fetchedAtUtc": datetime.now(timezone.utc).isoformat(),
        "marketCount": len(market),
        "catalogCount": len(catalog),
        "screenerCount": len(screener),
        "marketDistribution": counts,
        "market": market,
        "summary": summary,
        "screenerColumns": screener_meta["columns"],
        "screener": screener,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({
        "ok": True,
        "fetchedAtUtc": output["fetchedAtUtc"],
        "marketCount": output["marketCount"],
        "catalogCount": output["catalogCount"],
        "screenerCount": output["screenerCount"],
        "marketDistribution": counts,
        "bytes": OUT.stat().st_size,
    }, ensure_ascii=False))
    
if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
