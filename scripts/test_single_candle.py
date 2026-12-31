#!/usr/bin/env python3
"""Read-only BrsApi single-symbol daily-candle smoke test. Does not write cache files."""
import json
from pathlib import Path
from publish_tindex_candles import (
    create_session, request_brsapi_candles, decode_brsapi_daily,
)

market_data = json.loads(Path("data/market.json").read_text(encoding="utf-8"))
market_date = market_data.get("marketDate")
rows = market_data.get("market") or []
matches = [
    row for row in rows
    if str(row.get("symbol") or "").strip().replace("ي", "ی").replace("ك", "ک") == "سیسکو"
]
if len(matches) != 1:
    raise SystemExit(f"Expected exactly one سیسکو row in market.json; found {len(matches)}")
row = matches[0]
isin = str(row.get("instrumentIsin") or "").strip()
if isin != "IRO1SSCO0001":
    raise SystemExit(f"Unexpected سیسکو ISIN: {isin}")
if not market_date:
    raise SystemExit("marketDate missing from data/market.json")

session = create_session()
payload = request_brsapi_candles(session, "سیسکو", 2)
candles, cadence = decode_brsapi_daily(payload, "سیسکو", 2, market_date)
print(json.dumps({
    "test": "single-symbol-read-only",
    "symbol": "سیسکو",
    "isin": isin,
    "marketDate": market_date,
    "provider": "BrsApi-Candlestick-type-2",
    "candleCount": len(candles),
    "firstCandleDate": candles[0]["time"],
    "latestCandleDate": candles[-1]["time"],
    "cadence": cadence,
    "validDaily": True
}, ensure_ascii=False))
