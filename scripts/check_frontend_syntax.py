#!/usr/bin/env python3
import re
from pathlib import Path

html = Path("index.html").read_text(encoding="utf-8")
blocks = re.findall(r"<script[^>]*>(.*?)</script>", html, flags=re.S | re.I)
if not blocks:
    raise SystemExit("No inline JavaScript block found")
Path("/tmp/shekar-alfa-x2-inline.js").write_text("\n".join(blocks), encoding="utf-8")
print(f"Extracted {len(blocks)} inline script block(s), {sum(len(x) for x in blocks)} characters")
