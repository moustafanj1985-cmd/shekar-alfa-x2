#!/usr/bin/env python3
"""Read-only client for Algoseham's publicly accessible OHLCV candle endpoint.

This module is intentionally shadow-only: it does not publish data, change the
existing X2 provider, or infer hourly timestamps from the session-date field.
"""
from __future__ import annotations

import json
import math
from datetime import date
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://algosaham.ir/api/symbol/candles"
SUPPORTED_INTERVALS = {"D", "60"}


class AlgoSahamCandleError(RuntimeError):
    """Raised when Algoseham candle data cannot be trusted."""


def decode_candles(payload, ins_code, adjusted=False, interval="D"):
    """Validate and normalize Algoseham's compact OHLCV arrays.

    Daily rows: [YYYYMMDD, open, high, low, close, volume]
    Hourly rows: [YYYYMMDD, open, high, low, close, volume, unix_timestamp]

    Hourly timestamps are retained as raw epoch seconds. Their timezone/
    bar-boundary convention must be validated separately before display use.
    """
    if interval not in SUPPORTED_INTERVALS:
        raise AlgoSahamCandleError("unsupported interval: " + str(interval))
    if interval == "60" and adjusted:
        raise AlgoSahamCandleError("Algoseham chart marks intraday data as unadjusted")

    if not isinstance(payload, dict):
        raise AlgoSahamCandleError("response is not a JSON object")
    if str(payload.get("insCode") or "") != str(ins_code):
        raise AlgoSahamCandleError("instrument code mismatch")
    if payload.get("interval") != interval:
        raise AlgoSahamCandleError("interval mismatch")
    if payload.get("adjusted") is not bool(adjusted):
        raise AlgoSahamCandleError("adjustment flag mismatch")

    rows = payload.get("candles")
    if not isinstance(rows, list) or not rows:
        raise AlgoSahamCandleError("candle array is empty or missing")

    parsed = []
    seen = set()
    expected_len = 6 if interval == "D" else 7
    for index, row in enumerate(rows):
        if not isinstance(row, list) or len(row) != expected_len:
            raise AlgoSahamCandleError("invalid row shape at index " + str(index))
        try:
            day_text = str(int(row[0]))
            if len(day_text) != 8:
                raise ValueError("invalid YYYYMMDD")
            day = date(int(day_text[:4]), int(day_text[4:6]), int(day_text[6:8]))
            op, high, low, close, volume = (float(value) for value in row[1:6])
            timestamp = int(row[6]) if interval == "60" else None
        except (TypeError, ValueError, OverflowError):
            raise AlgoSahamCandleError("non-numeric or invalid candle at index " + str(index))

        values = (op, high, low, close, volume)
        if not all(math.isfinite(value) for value in values):
            raise AlgoSahamCandleError("non-finite value at index " + str(index))
        if min(op, high, low, close) <= 0 or volume < 0:
            raise AlgoSahamCandleError("non-positive OHLC or negative volume at index " + str(index))
        if low > min(op, close) or high < max(op, close) or low > high:
            raise AlgoSahamCandleError("OHLC range inconsistency at index " + str(index))

        if interval == "D":
            key = day.isoformat()
        else:
            if timestamp is None or timestamp <= 0:
                raise AlgoSahamCandleError("invalid hourly epoch timestamp at index " + str(index))
            key = timestamp
        if key in seen:
            raise AlgoSahamCandleError("duplicate candle key: " + str(key))
        seen.add(key)

        item = {
            "time": day.isoformat(),
            "open": op,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "partial": False,
        }
        if timestamp is not None:
            item["timestamp"] = timestamp
        parsed.append(item)

    parsed.sort(key=lambda item: item["timestamp"] if interval == "60" else item["time"])
    return {
        "insCode": str(ins_code),
        "source": "algosaham-public-api",
        "interval": interval,
        "adjusted": bool(adjusted),
        "candleCount": len(parsed),
        "firstDate": parsed[0]["time"],
        "latestDate": parsed[-1]["time"],
        "candles": parsed,
    }


def fetch_candles(ins_code, adjusted=False, interval="D", timeout=20):
    """Fetch and validate candles without login credentials or browser cookies."""
    code = str(ins_code).strip()
    if not code.isdigit():
        raise AlgoSahamCandleError("insCode must contain digits only")
    if interval not in SUPPORTED_INTERVALS:
        raise AlgoSahamCandleError("unsupported interval: " + str(interval))
    if interval == "60" and adjusted:
        raise AlgoSahamCandleError("hourly candles are only available unadjusted")

    query = urlencode({
        "insCode": code,
        "adjusted": "1" if adjusted else "0",
        **({"interval": interval} if interval != "D" else {}),
    })
    request = Request(
        BASE_URL + "?" + query,
        headers={
            "Accept": "application/json",
            "User-Agent": "ShekarAlfaX2/0.1 (read-only candle validation)",
        },
        method="GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise AlgoSahamCandleError("Algoseham HTTP " + str(response.status))
            payload = json.loads(response.read().decode("utf-8"))
    except AlgoSahamCandleError:
        raise
    except Exception as exc:
        raise AlgoSahamCandleError("Algoseham request failed: " + type(exc).__name__) from exc

    return decode_candles(payload, code, adjusted=adjusted, interval=interval)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Read-only Algoseham candle probe")
    parser.add_argument("ins_code", help="TSETMC instrument code")
    parser.add_argument("--interval", choices=sorted(SUPPORTED_INTERVALS), default="D")
    parser.add_argument("--adjusted", action="store_true")
    args = parser.parse_args()
    result = fetch_candles(args.ins_code, adjusted=args.adjusted, interval=args.interval)
    print(json.dumps({key: value for key, value in result.items() if key != "candles"}, ensure_ascii=False))
    print(json.dumps(result["candles"][-3:], ensure_ascii=False))
