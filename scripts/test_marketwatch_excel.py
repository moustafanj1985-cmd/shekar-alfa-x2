import json
import sys
from datetime import datetime, timezone

import requests
from openpyxl import load_workbook
from io import BytesIO

URL = "https://old.tsetmc.com/tsev2/excel/MarketWatchPlus.aspx?d=0"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/vnd.ms-excel,*/*",
    "Referer": "https://www.tsetmc.com/",
    "Origin": "https://www.tsetmc.com",
}

def main():
    print("Requesting TSETMC legacy market watch...")
    response = requests.get(URL, headers=HEADERS, timeout=(20, 90))
    print("HTTP:", response.status_code)
    print("Content-Type:", response.headers.get("Content-Type", "unknown"))
    response.raise_for_status()
    data = response.content
    print("Downloaded bytes:", len(data))
    print("File signature:", data[:8].hex())

    if not data:
        raise RuntimeError("TSETMC returned an empty response.")
    if not data.startswith(b"PK"):
        preview = data[:300].decode("utf-8", errors="replace")
        raise RuntimeError("Response is not an XLSX workbook. First bytes: " + repr(preview))

    workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
    sheet = workbook.active
    rows = sheet.iter_rows(values_only=True)
    header = next(rows, ())
    count = 0
    sample = []
    for row in rows:
        if any(value is not None for value in row):
            count += 1
            if len(sample) < 5:
                sample.append([str(v) if v is not None else None for v in row[:12]])

    result = {
        "tested_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": URL,
        "http_status": response.status_code,
        "content_type": response.headers.get("Content-Type"),
        "download_bytes": len(data),
        "sheet_name": sheet.title,
        "column_count": len(header),
        "header": [str(v) if v is not None else None for v in header],
        "instrument_rows": count,
        "sample_first_5_rows": sample,
    }
    with open("marketwatch-test-result.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if count == 0:
        raise RuntimeError("Workbook downloaded but contained no instrument rows.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("TEST FAILED:", str(exc), file=sys.stderr)
        raise
