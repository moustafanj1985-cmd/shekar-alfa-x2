#!/usr/bin/env python3
"""Compare Agah API endpoints through one curl_cffi browser-like session.

Run locally with: python scripts/probe_agah_endpoints.py
The same script is also used by the GitHub Actions diagnostic step.
"""
import json
from curl_cffi import requests

BASE = "https://research.agah.com/backend"
HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
    "Referer": "https://research.agah.com/",
    "Origin": "https://research.agah.com",
}
ENDPOINTS = [
    ("summary", BASE + "/landing/baseInfo"),
    ("market", BASE + "/market/instrumentInfo"),
    ("catalog", BASE + "/stock/all"),
    ("screener_meta", BASE + "/stockScreener/baseInfo"),
    ("screener_data", BASE + "/stockScreener/data"),
]


def create_session():
    """Create a browser-like curl_cffi session with optional trusted market proxy."""
    import os
    from urllib.parse import urlsplit

    session = requests.Session(impersonate="chrome")
    proxy_url = os.environ.get("MARKET_PROXY_URL", "").strip()
    if proxy_url:
        parsed = urlsplit(proxy_url)
        if parsed.scheme not in ("http", "https", "socks5", "socks5h") or not parsed.netloc:
            raise RuntimeError("MARKET_PROXY_URL must be a valid http(s) or socks5 proxy URL")
        # Never print the proxy URL: it may contain credentials.
        session.proxies.update({"http": proxy_url, "https": proxy_url})
        print("MARKET_PROXY_CONFIGURED: true", flush=True)
    else:
        print("MARKET_PROXY_CONFIGURED: false (direct connection)", flush=True)
    return session


def main():
    session = create_session()
    try:
        landing = session.get("https://research.agah.com/", headers=HEADERS, timeout=30)
        print("AGAH_LANDING_STATUS:", landing.status_code, flush=True)
        print("AGAH_LANDING_BYTES:", len(landing.content), flush=True)
    except Exception as exc:
        print("AGAH_LANDING_ERROR:", type(exc).__name__, str(exc)[:300], flush=True)

    results = {}
    for name, url in ENDPOINTS:
        try:
            response = session.get(url, headers=HEADERS, timeout=30)
            result = {
                "httpStatus": response.status_code,
                "contentType": response.headers.get("content-type"),
                "responseBytes": len(response.content),
            }
            try:
                payload = response.json()
                result["jsonType"] = type(payload).__name__
                if isinstance(payload, dict):
                    data = payload.get("data")
                    result["jsonKeys"] = list(payload.keys())
                    result["isSuccess"] = payload.get("isSuccess")
                    result["dataType"] = type(data).__name__
                    if isinstance(data, list):
                        result["dataLen"] = len(data)
                        if data and isinstance(data[0], dict):
                            result["firstRowKeys"] = list(data[0].keys())[:25]
                    elif isinstance(data, dict):
                        result["dataKeys"] = list(data.keys())[:25]
                elif isinstance(payload, list):
                    result["topLevelLen"] = len(payload)
            except Exception as exc:
                result["jsonParseError"] = type(exc).__name__ + ": " + str(exc)[:200]
                result["responseHead"] = (response.text or "")[:300].replace("\\n", " ")
            results[name] = result
            print("AGAH_ENDPOINT_" + name.upper() + ":", json.dumps(result, ensure_ascii=False), flush=True)
        except Exception as exc:
            result = {"transportError": type(exc).__name__ + ": " + str(exc)[:300]}
            results[name] = result
            print("AGAH_ENDPOINT_" + name.upper() + ":", json.dumps(result, ensure_ascii=False), flush=True)

    empty_or_failed = [
        name for name, result in results.items()
        if result.get("transportError")
        or result.get("httpStatus", 0) < 200
        or result.get("httpStatus", 0) >= 300
        or result.get("isSuccess") is False
        or result.get("dataLen") == 0
    ]
    print("AGAH_ENDPOINTS_EMPTY_OR_FAILED:", ",".join(empty_or_failed) if empty_or_failed else "none", flush=True)


if __name__ == "__main__":
    main()
