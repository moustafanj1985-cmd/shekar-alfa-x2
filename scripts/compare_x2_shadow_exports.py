#!/usr/bin/env python3
"""Compare current X2 and Algosaham shadow-filter CSV exports by symbol."""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Iterable

ALIASES = ("نماد", "نماد معاملاتی", "symbol", "ticker", "inscode", "instrument")
TRANSLATION = str.maketrans({
    "ي": "ی", "ى": "ی", "ك": "ک", "‌": "", "\u200c": "",
    "\u200f": "", "\ufeff": "",
})


def normalize_symbol(value: object) -> str:
    text = str(value or "").strip().translate(TRANSLATION)
    text = re.sub(r"\s+", "", text).upper()
    return text


def read_export(path: Path, column: str | None = None) -> dict[str, dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path}: CSV header is missing")
        chosen = column
        if chosen is None:
            by_lower = {name.strip().lower(): name for name in reader.fieldnames}
            chosen = next((by_lower[a.lower()] for a in ALIASES if a.lower() in by_lower), None)
        if chosen not in reader.fieldnames:
            raise ValueError(
                f"{path}: symbol column not found; headers={reader.fieldnames}; "
                "pass --baseline-column / --experiment-column"
            )
        rows: dict[str, dict[str, str]] = {}
        for row in reader:
            key = normalize_symbol(row.get(chosen))
            if key:
                rows.setdefault(key, row)
        return rows


def write_rows(path: Path, rows: Iterable[dict[str, str]]) -> None:
    materialized = list(rows)
    if not materialized:
        path.write_text("", encoding="utf-8")
        return
    fields = list(materialized[0])
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(materialized)


def compare(baseline: dict[str, dict[str, str]], experiment: dict[str, dict[str, str]]) -> dict:
    common = sorted(baseline.keys() & experiment.keys())
    only_base = sorted(baseline.keys() - experiment.keys())
    only_exp = sorted(experiment.keys() - baseline.keys())
    return {
        "baseline_count": len(baseline),
        "experiment_count": len(experiment),
        "overlap_count": len(common),
        "baseline_only_count": len(only_base),
        "experiment_only_count": len(only_exp),
        "overlap": common,
        "baseline_only": only_base,
        "experiment_only": only_exp,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path, help="CSV export from current X2")
    parser.add_argument("--experiment", required=True, type=Path, help="CSV export from Algosaham filter A or B")
    parser.add_argument("--baseline-column")
    parser.add_argument("--experiment-column")
    parser.add_argument("--out", type=Path, default=Path("shadow-comparison"))
    args = parser.parse_args()

    baseline = read_export(args.baseline, args.baseline_column)
    experiment = read_export(args.experiment, args.experiment_column)
    result = compare(baseline, experiment)
    args.out.mkdir(parents=True, exist_ok=True)
    write_rows(args.out / "overlap.csv", (baseline[s] for s in result["overlap"]))
    write_rows(args.out / "baseline-only.csv", (baseline[s] for s in result["baseline_only"]))
    write_rows(args.out / "experiment-only.csv", (experiment[s] for s in result["experiment_only"]))
    (args.out / "summary.json").write_text(
        json.dumps({k: v for k, v in result.items() if not isinstance(v, list)},
                   ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({k: v for k, v in result.items() if not isinstance(v, list)},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
