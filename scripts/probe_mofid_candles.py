#!/usr/bin/env python3
"""Read-only diagnostic for Mofid public intraday candles (Folad)."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone, timedelta
from curl_cffi import requests

BASE = "https://bv.emofid.com/gateway"
REFERER = "https://bv.emofid.com/market"
SESSION = requests.Session(impersonate="chrome")
CLOCK_OFFSET_MS = 0


def headers():
    return {
        "Referer": REFERER,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "fa-IR,fa;q=0.9,en;q=0.8",
        "accept-info": f"{(int(time.time() * 1000) + CLOCK_OFFSET_MS) * 4564567}.3094776426",
    }


def get(path, params=None):
    response = SESSION.get(BASE + path, params=params, headers=headers(), timeout=20)
    if response.status_code == 401 and path != "/epoch":
        epoch = SESSION.get(BASE + "/epoch", headers={"Referer": REFERER, "Accept": "text/plain,*/*"}, timeout=15)
        epoch.raise_for_status()
        raw = epoch.text.strip().strip('"')
        try:
            server_ms = int(raw)
        except ValueError:
            payload = epoch.json()
            server_ms = int(payload.get("epoch") or payload.get("time") or payload.get("data"))
        global CLOCK_OFFSET_MS
        CLOCK_OFFSET_MS = server_ms - int(time.time() * 1000)
        response = SESSION.get(BASE + path, params=params, headers=headers(), timeout=20)
    response.raise_for_status()
    return response.json()


def main():
    tickers = get("/stockTickers")
    if isinstance(tickers, dict):
        tickers = tickers.get("d") or tickers.get("data") or tickers.get("result") or []
    matches = [
        row for row in tickers
        if str(row.get("s") or "").replace("ي", "ی").replace("ك", "ک") == "فولاد"
        and row.get("t") in (None, "CommonStock", "Right")
    ]
    if len(matches) != 1:
        raise RuntimeError(f"Mofid ticker lookup for فولاد returned {len(matches)} exact matches")
    isin = matches[0]["i"]
    now = int(time.time())
    output = {"provider": "Mofid public Bourse View gateway", "symbol": "فولاد", "isin": isin, "testedAtUtc": datetime.now(timezone.utc).isoformat(), "timeframes": {}}
    for resolution in ("1", "5", "15"):
        payload = get("/quotes/history", {
            "symbol": isin,
            "resolution": resolution,
            "from_time": now - 7 * 86400,
            "to_time": now,
            "adjusted": "false",
        })
        if payload.get("s") != "ok":
            raise RuntimeError(f"Mofid {resolution}m history status: {payload.get('s')!r}")
        cols = [payload.get(k) or [] for k in ("t", "o", "h", "l", "c", "v", "val")]
        count = min(map(len, cols)) if cols else 0
        if count == 0:
            raise RuntimeError(f"Mofid returned zero {resolution}m candles for فولاد")
        last_epoch = cols[0][-1]
        last_time = datetime.fromtimestamp(last_epoch, timezone(timedelta(hours=3, minutes=30))).isoformat()
        output["timeframes"][resolution + "m"] = {
            "count": count,
            "firstEpoch": cols[0][0],
            "lastCandleTehran": last_time,
            "lastCloseRial": cols[4][-1],
            "lastVolume": cols[5][-1],
            "ohlcvValid": all(len(c) >= count for c in cols[:6]),
        }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
