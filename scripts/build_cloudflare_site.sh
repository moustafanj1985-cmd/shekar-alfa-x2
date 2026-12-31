#!/usr/bin/env bash
# Build a deliberately allowlisted static bundle for Cloudflare Pages.
# Never publish the repository root: it contains local runtime and private-state files.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/dist"

test -s "$ROOT/index.html"
test -s "$ROOT/watchlist-details.js"
test -s "$ROOT/data/market.json"
test -s "$ROOT/data/candles-status.json"
test -d "$ROOT/data/candles"

rm -rf "$OUT"
mkdir -p "$OUT/data/candles"
cp "$ROOT/index.html" "$ROOT/watchlist-details.js" "$ROOT/mobile-collector.js" "$ROOT/sw.js" "$OUT/"
cp "$ROOT/data/market.json" "$ROOT/data/candles-status.json" "$OUT/data/"
if [ -s "$ROOT/data/source-status.json" ]; then
  cp "$ROOT/data/source-status.json" "$OUT/data/"
fi
cp -R "$ROOT/data/candles/." "$OUT/data/candles/"
cp "$ROOT/_headers" "$OUT/_headers"

# Fail closed if any unexpected runtime/private file entered the public bundle.
if find "$OUT" -type f | grep -E '/(collector\.py|watchlist\.json|journal\.json|monitoring\.json|.*\.env)$' >/dev/null; then
  echo "Unexpected private/runtime file found in static bundle" >&2
  exit 1
fi

echo "Cloudflare Pages bundle ready:"
find "$OUT" -type f | wc -l
du -sh "$OUT"
