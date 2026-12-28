import json
from datetime import datetime, timezone
from collections import Counter
from curl_cffi import requests

URLS = {
    "market": "https://research.agah.com/backend/market/instrumentInfo",
    "catalog": "https://research.agah.com/backend/stock/all",
    "summary": "https://research.agah.com/backend/landing/baseInfo",
}
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://research.agah.com/",
    "Origin": "https://research.agah.com",
}
s = requests.Session(impersonate="chrome")
out = {"tested_at_utc": datetime.now(timezone.utc).isoformat(), "checks": {}}
for name, url in URLS.items():
    r = s.get(url, headers=HEADERS, timeout=25)
    r.raise_for_status()
    payload = r.json()
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, list):
        count = len(data)
        keys = sorted(set().union(*(x.keys() for x in data[:50] if isinstance(x, dict)))) if data else []
        markets = dict(Counter(str(x.get("marketName")) for x in data if isinstance(x, dict)))
        sample = data[0] if data else {}
    elif isinstance(data, dict):
        count = len(data)
        keys = sorted(data.keys())
        markets = {}
        sample = data
    else:
        count, keys, markets, sample = 0, [], {}, {}
    out["checks"][name] = {
        "http": r.status_code,
        "bytes": len(r.content),
        "content_type": r.headers.get("content-type"),
        "access_control_allow_origin": r.headers.get("access-control-allow-origin"),
        "isSuccess": payload.get("isSuccess") if isinstance(payload, dict) else None,
        "statusCode": payload.get("statusCode") if isinstance(payload, dict) else None,
        "record_count": count,
        "market_distribution": markets,
        "field_names_first_50": keys,
        "sample_record": sample if name == "market" else (list(sample.items())[:12] if isinstance(sample, dict) else sample),
    }
print(json.dumps(out, ensure_ascii=False, indent=2))
