#!/usr/bin/env python3
"""Read-only daily OHLC smoke test for one symbol. Does not write cache files."""
import json
from pathlib import Path
from publish_tindex_candles import create_session, fetch_symbol_daily, normalize_symbol

normalization_cases = [
    ("سیسکو", "سیسکو"),
    ("سيـسكو", "سیسکو"),
    ("كگل", "کگل"),
    ("فولـاد", "فولاد"),
]
for source, expected in normalization_cases:
    actual = normalize_symbol(source)
    if actual != expected:
        raise SystemExit(f"Persian normalization failed: {source!r} -> {actual!r}")
print("Persian/Arabic normalization: PASS")

market_data = json.loads(Path("data/market.json").read_text(encoding="utf-8"))
market_date = market_data.get("marketDate")
rows = market_data.get("market") or []
matches = [
    row for row in rows
    if normalize_symbol(row.get("symbol")) == normalize_symbol("سیسکو")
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
ins_code, candles, cadence, provider, adjusted_candles, adjusted_error = fetch_symbol_daily(
    session, "سیسکو", isin, market_date
)
if len(candles) < 3 or len(adjusted_candles) < 3:
    raise SystemExit(f"Insufficient raw/adjusted daily candles: raw={len(candles)} adjusted={len(adjusted_candles)} error={adjusted_error}")
print(json.dumps({
    "test": "single-symbol-read-only",
    "symbol": "سیسکو",
    "isin": isin,
    "provider": provider,
    "marketDate": market_date,
    "provider": provider,
    "rawCandleCount": len(candles),
    "adjustedCandleCount": len(adjusted_candles),
    "candleCount": len(candles),
    "firstCandleDate": candles[0]["time"],
    "latestCandleDate": candles[-1]["time"],
    "cadence": cadence,
    "adjustedError": adjusted_error,
    "validDaily": True
}, ensure_ascii=False))
