#!/usr/bin/env python3
"""Read-only GitHub-runner probe for TSETMC intraday trade endpoints."""
import json
import time
from datetime import datetime, timezone
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE = "https://cdn.tsetmc.com/api"
SYMBOL = "فولاد"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36",
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://www.tsetmc.com/",
    "Origin": "https://www.tsetmc.com",
}

def main():
    retry = Retry(total=3, connect=3, read=2, backoff_factor=1,
                  status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET",), raise_on_status=False)
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    response = session.get(BASE + "/Instrument/GetInstrumentSearch/" + quote(SYMBOL, safe=""),
                           headers=HEADERS, timeout=(8, 25))
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("instrumentSearch") or []
    exact = [r for r in rows if str(r.get("lVal18AFC") or "").strip() == SYMBOL]
    if not exact:
        raise RuntimeError("TSETMC symbol search did not return an exact فولاد match")
    ins_code = str(exact[0].get("insCode") or "")
    if not ins_code:
        raise RuntimeError("TSETMC exact symbol match has no insCode")

    results = {"source": "TSETMC CDN public API", "symbol": SYMBOL,
               "insCode": ins_code, "testedAtUtc": datetime.now(timezone.utc).isoformat(),
               "routes": []}
    for route, key in (
        (f"/Trade/GetTrade/{ins_code}", "trade"),
        (f"/Trade/GetTradeIntraDay/{ins_code}", "tradeIntraDay"),
    ):
        item = {"route": route}
        try:
            r = session.get(BASE + route, headers=HEADERS, timeout=(8, 30))
            item["httpStatus"] = r.status_code
            r.raise_for_status()
            body = r.json()
            data = body.get(key) if isinstance(body, dict) else None
            item["rowCount"] = len(data) if isinstance(data, list) else 0
            item["sampleKeys"] = list(data[0].keys()) if data else []
            item["hasTradeRows"] = bool(data)
        except Exception as exc:
            item["error"] = f"{type(exc).__name__}: {exc}"
        results["routes"].append(item)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    if not any(x.get("hasTradeRows") for x in results["routes"]):
        raise RuntimeError("TSETMC reachable check produced no usable trade rows")

if __name__ == "__main__":
    main()
