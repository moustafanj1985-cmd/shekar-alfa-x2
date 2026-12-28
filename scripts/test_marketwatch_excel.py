import json
from datetime import datetime, timezone
from io import BytesIO

from curl_cffi import requests
from openpyxl import load_workbook

TSETMC_HEADERS = {
    "Accept": "application/json,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel,*/*",
    "Referer": "https://www.tsetmc.com/",
    "Origin": "https://www.tsetmc.com",
}
AGAH_HEADERS = {
    "Accept": "*/*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://research.agah.com/",
    "Content-Type": "application/json",
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}
URLS = [
    ("legacy_https_excel", "https://old.tsetmc.com/tsev2/excel/MarketWatchPlus.aspx?d=0", TSETMC_HEADERS),
    ("legacy_http_excel", "http://old.tsetmc.com/tsev2/excel/MarketWatchPlus.aspx?d=0", TSETMC_HEADERS),
    ("cdn_marketwatch", "https://cdn.tsetmc.com/api/ClosingPrice/GetMarketWatch?market=0&industrialGroup=&paperTypes%5B0%5D=1&paperTypes%5B1%5D=2&paperTypes%5B2%5D=3&paperTypes%5B3%5D=4&paperTypes%5B4%5D=5&paperTypes%5B5%5D=6&paperTypes%5B6%5D=7&paperTypes%5B7%5D=8&paperTypes%5B8%5D=9&showTraded=false&withBestLimits=false&hEven=0&RefID=0", TSETMC_HEADERS),
    ("cdn_client_types", "https://cdn.tsetmc.com/api/ClientType/GetClientTypeAll", TSETMC_HEADERS),
    ("webgw_cash_marketwatch", "https://webgw.tse.ir/InstrumentProvider/api/v1/MarketWatch/MarketWatchCash/fa", TSETMC_HEADERS),
    ("agah_full_market", "https://research.agah.com/backend/market/instrumentInfo", AGAH_HEADERS),
    ("agah_stock_catalog", "https://research.agah.com/backend/stock/all", AGAH_HEADERS),
    ("agah_market_summary", "https://research.agah.com/backend/landing/baseInfo", AGAH_HEADERS),
]

def inspect_response(name, url, response):
    result = {
        "name": name,
        "url": url,
        "http_status": response.status_code,
        "content_type": response.headers.get("Content-Type"),
        "bytes": len(response.content),
    }
    response.raise_for_status()
    body = response.content
    if not body:
        result.update({"error": "empty response", "usable": False})
        return result

    if body.startswith(b"PK"):
        wb = load_workbook(BytesIO(body), read_only=True, data_only=True)
        ws = wb.active
        iterator = ws.iter_rows(values_only=True)
        header = next(iterator, ())
        count = 0
        sample = []
        for row in iterator:
            if any(v is not None for v in row):
                count += 1
                if len(sample) < 3:
                    sample.append([str(v) if v is not None else None for v in row[:10]])
        result.update({
            "format": "xlsx",
            "sheet": ws.title,
            "columns": len(header),
            "header": [str(v) if v is not None else None for v in header],
            "instrument_rows": count,
            "sample": sample,
            "usable": count > 0,
        })
        return result

    try:
        payload = response.json()
        result["format"] = "json"
        result["top_level_keys"] = list(payload.keys())[:30] if isinstance(payload, dict) else []
        data = payload.get("data") if isinstance(payload, dict) and "data" in payload else payload
        if isinstance(data, list):
            count = len(data)
        elif isinstance(data, dict):
            count = sum(len(v) for v in data.values() if isinstance(v, list))
        else:
            count = 0
        result["record_count"] = count
        result["sample"] = str(data)[:1400]
        result["usable"] = count > 0 or (name == "agah_market_summary" and isinstance(data, dict) and bool(data))
    except Exception:
        result["format"] = "unknown"
        result["preview"] = body[:400].decode("utf-8", errors="replace")
        result["usable"] = False
    return result

def main():
    session = requests.Session(impersonate="chrome")
    results = []
    for name, url, headers in URLS:
        print(f"\\n--- Testing {name} ---")
        try:
            response = session.get(url, headers=headers, timeout=18)
            print("HTTP:", response.status_code, "| bytes:", len(response.content),
                  "| type:", response.headers.get("Content-Type"))
            item = inspect_response(name, url, response)
            results.append(item)
            print(json.dumps(item, ensure_ascii=False)[:3500])
        except Exception as exc:
            item = {"name": name, "url": url, "usable": False, "error": repr(exc)}
            results.append(item)
            print("FAILED:", repr(exc))

    output = {
        "tested_at_utc": datetime.now(timezone.utc).isoformat(),
        "results": results,
        "working_sources": [r["name"] for r in results if r.get("usable")],
    }
    with open("marketwatch-test-result.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print("\\n=== SUMMARY ===")
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if not output["working_sources"]:
        raise RuntimeError("No tested TSETMC or Agah endpoint returned usable market data.")

if __name__ == "__main__":
    main()
