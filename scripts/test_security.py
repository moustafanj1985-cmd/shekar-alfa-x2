#!/usr/bin/env python3
"""Regression tests for local-server privacy and request-origin protections."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import collector


def check(condition, message):
    if not condition:
        raise AssertionError(message)


port = collector.PORT
check(collector.is_local_host_header(f"localhost:{port}"), "localhost Host should be accepted")
check(collector.is_local_host_header(f"127.0.0.1:{port}"), "IPv4 loopback Host should be accepted")
check(not collector.is_local_host_header(f"localhost.evil.test:{port}"), "suffix host must be rejected")
check(not collector.is_local_host_header(f"evil.test:{port}"), "remote Host must be rejected")
check(not collector.is_local_host_header("localhost"), "missing port must be rejected")
check(collector.is_local_origin(f"http://localhost:{port}"), "same local Origin should be accepted")
check(collector.is_local_origin(f"http://127.0.0.1:{port}"), "loopback Origin should be accepted")
check(not collector.is_local_origin(f"https://localhost:{port}"), "unexpected scheme must be rejected")
check(not collector.is_local_origin(f"http://localhost.evil.test:{port}"), "foreign Origin must be rejected")
check(not collector.is_local_origin("null"), "opaque Origin must be rejected")

for public_path in ("/", "/index.html", "/data/market.json", "/data/candles-status.json", "/data/candles/12345.json"):
    check(collector.is_public_static_path(public_path), f"public static path should be allowed: {public_path}")
for private_path in ("/.env", "/watchlist.json", "/config.example.env", "/data/journal.json",
                     "/data/monitoring.json", "/data/alert-state.json", "/data/intraday-cache/x.json",
                     "/collector.py", "/README.md", "/data/../watchlist.json", "/data/indices.json"):
    check(not collector.is_public_static_path(private_path), f"private/non-public path must be blocked: {private_path}")

print("PASS: local Host/Origin checks and private-file serving allowlist")
