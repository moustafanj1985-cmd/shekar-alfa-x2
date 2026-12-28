#!/usr/bin/env python3
"""Local web server and scheduled market collector for Shekar Alfa X2.

Run: python collector.py
Open: http://localhost:8000
The market collector reuses scripts/publish_agah_snapshot.py and never overwrites
a valid market snapshot when an upstream request fails.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, urlsplit
import re
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
WATCHLIST_FILE = ROOT / "watchlist.json"
STATUS_FILE = DATA / "collector-status.json"
ALERT_STATE_FILE = DATA / "alert-state.json"
MONITORING_FILE = DATA / "monitoring.json"
MONITORING_ALERTS_FILE = DATA / "monitoring-alerts.json"
PROGRESS_FILE = DATA / "collector-progress.json"
JOURNAL_FILE = DATA / "journal.json"
PORT = int(os.environ.get("PORT", "8000"))
REFRESH_SECONDS = max(60, int(os.environ.get("REFRESH_SECONDS", "180")))
INTRADAY_ENABLED = os.environ.get("INTRADAY_ENABLED", "1") == "1"
INTRADAY_MAX_SYMBOLS = max(1, min(40, int(os.environ.get("INTRADAY_MAX_SYMBOLS", "15"))))
INTRADAY_HISTORY_SESSIONS = max(5, min(30, int(os.environ.get("INTRADAY_HISTORY_SESSIONS", "20"))))
MAX_WATCHLIST = 40
_refresh_lock = threading.Lock()
_status_lock = threading.Lock()
_status = {"running": False, "stage": "waiting", "progress": 0, "message": "در انتظار شروع دریافت", "lastStarted": None, "lastFinished": None, "lastResult": None, "lastError": None}

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default

def write_json_atomic(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)

def normalize_symbol(value: str) -> str:
    return "".join(str(value or "").strip().replace("ي", "ی").replace("ك", "ک").split())

def send_telegram(text: str) -> tuple[bool, str]:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id or os.environ.get("TELEGRAM_ENABLED", "0") != "1":
        return False, "Telegram disabled or credentials missing"
    payload = json.dumps({"chat_id": chat_id, "text": text, "disable_web_page_preview": True}).encode("utf-8")
    request = Request(
        "https://api.telegram.org/bot" + token + "/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
        if result.get("ok"):
            return True, "sent"
        return False, str(result.get("description") or "Telegram API error")
    except Exception as exc:
        return False, str(exc)[:240]

def evaluate_new_x2_signals() -> None:
    """Persist newly qualifying X2 signals; Telegram is an optional delivery channel."""
    monitor = read_json(MONITORING_FILE, {"enabled": False})
    telegram_ready = (
        os.environ.get("TELEGRAM_ENABLED", "0") == "1"
        and bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip())
        and bool(os.environ.get("TELEGRAM_CHAT_ID", "").strip())
    )
    if not monitor.get("enabled") and not telegram_ready:
        return
    data = read_json(DATA / "market.json", {})
    market = data.get("market") or []
    screener = data.get("screener") or []
    if not market or not screener:
        return
    screener_by_isin = {str(row.get("InstrumentIsin")): row for row in screener if row.get("InstrumentIsin")}
    sector_pe = data.get("sectorAveragePe") or {}
    confirmations = data.get("confirmationDays") or {}
    technical = data.get("technicalStats") or {}
    qualifying = {}
    for item in market:
        isin = str(item.get("instrumentIsin") or "")
        row = screener_by_isin.get(isin) or {}
        try:
            pe = float(row.get("PToE"))
            sector = str(row.get("SectorCode") or "")
            avg_pe = float(sector_pe.get(sector))
            value = float(row.get("TradeCapital"))
            avg_value = float((data.get("detailStats") or {}).get(isin, {}).get("capitalAvg30Days"))
            flow = float(row.get("MaximumCashFlow"))
            power = float(row.get("CustomerPowerByFormula"))
            volume_ratio = float(row.get("SuspiciousValue"))
            days = int(confirmations.get(isin, 0))
        except (TypeError, ValueError):
            continue
        if not (0 < pe < 12 and avg_pe > pe and value > avg_value > 0 and
                flow > 0 and power >= 1.5 and volume_ratio >= 2 and days >= 2):
            continue
        tech = technical.get(isin) or {}
        name = str(row.get("Symbol") or item.get("symbol") or isin)
        kind = "تأیید نهایی X2" if tech.get("finalPass") is True else "تأیید بنیادی X2 (۲ از ۳ روز)"
        qualifying[isin] = {
            "symbol": name, "kind": kind, "price": item.get("lastPrice"),
            "flow": flow, "power": power, "pe": pe, "score": tech.get("score"),
        }
    previous = read_json(ALERT_STATE_FILE, {"active": []})
    previous_ids = set(previous.get("active") or [])
    current_ids = set(qualifying)
    new_ids = sorted(current_ids - previous_ids)
    write_json_atomic(ALERT_STATE_FILE, {"active": sorted(current_ids), "updatedAt": now_iso()})
    if not new_ids:
        return
    lines = ["🎯 شکار آلفا X2 — سیگنال جدید"]
    events = []
    for isin in new_ids:
        item = qualifying[isin]
        events.append({
            "id": isin + ":" + now_iso(), "isin": isin, "symbol": item["symbol"],
            "kind": item["kind"], "price": item["price"], "flow": item["flow"],
            "power": item["power"], "pe": item["pe"], "score": item["score"],
            "createdAt": now_iso(),
        })
        lines.append(
            item["symbol"] + " | " + item["kind"] +
            " | P/E " + str(round(item["pe"], 2)) +
            " | قدرت خریدار " + str(round(item["power"], 2)) +
            " | پول حقیقی " + format(item["flow"], ",.0f") + " ریال" +
            (" | امتیاز تکنیکال " + str(item["score"]) if item["score"] is not None else "")
        )
    if monitor.get("enabled"):
        ledger = read_json(MONITORING_ALERTS_FILE, {"items": []})
        items = ledger.get("items") if isinstance(ledger.get("items"), list) else []
        items.extend(events)
        write_json_atomic(MONITORING_ALERTS_FILE, {"items": items[-500:], "updatedAt": now_iso()})
    if telegram_ready:
        if len(new_ids) > 15:
            lines.append("و " + str(len(new_ids) - 15) + " نماد دیگر")
        ok, message = send_telegram("\\n".join(lines))
        if not ok:
            print("TELEGRAM_SEND_ERROR:", message)

def refresh_market_loop() -> None:
    while True:
        if _refresh_lock.acquire(blocking=False):
            started = now_iso()
            with _status_lock:
                _status.update({
                    "running": True, "stage": "starting", "progress": 1,
                    "message": "شروع دریافت داده بازار", "lastStarted": started, "lastError": None,
                })
            try:
                write_json_atomic(PROGRESS_FILE, {
                    "stage": "starting", "percent": 1, "message": "شروع دریافت داده بازار",
                    "updatedAtUtc": now_iso(),
                })
                with _status_lock:
                    _status.update({"stage": "fetching", "progress": 3, "message": "دریافت تابلو، غربالگر و تاریخچه کندلی"})
                result = subprocess.run(
                    [sys.executable, str(ROOT / "scripts" / "publish_agah_snapshot.py")],
                    cwd=ROOT, capture_output=True, text=True, timeout=900,
                    env=os.environ.copy(),
                )
                if result.returncode != 0:
                    raise RuntimeError((result.stderr or result.stdout or "collector failed")[-1800:])
                with _status_lock:
                    _status.update({"stage": "validating", "progress": 98, "message": "اعتبارسنجی فایل market.json"})
                market_file = DATA / "market.json"
                snapshot = read_json(market_file, None)
                market_rows = snapshot.get("market") if isinstance(snapshot, dict) else None
                if (not isinstance(market_rows, list) or len(market_rows) < 500 or
                        not snapshot.get("fetchedAtUtc") or not snapshot.get("marketDate")):
                    raise RuntimeError("market.json ساخته نشد یا اعتبارسنجی آن ناموفق بود؛ داده قبلی حفظ شد")
                summary = {
                    "marketCount": len(market_rows),
                    "marketDate": snapshot.get("marketDate"),
                    "fetchedAtUtc": snapshot.get("fetchedAtUtc"),
                    "dailyHistoryCoverage": snapshot.get("dailyHistoryCoverage") or {},
                    "intradaySymbolCount": len(snapshot.get("intradayCandles") or {}),
                }
                with _status_lock:
                    _status.update({
                        "running": False, "stage": "complete", "progress": 100,
                        "message": "market.json با موفقیت و با داده معتبر بروزرسانی شد",
                        "lastFinished": now_iso(), "lastResult": summary, "lastError": None,
                    })
                evaluate_new_x2_signals()
            except Exception as exc:
                with _status_lock:
                    _status.update({
                        "running": False, "stage": "error", "progress": 0,
                        "message": "دریافت یا اعتبارسنجی داده ناموفق بود",
                        "lastFinished": now_iso(), "lastError": str(exc)[:1800],
                    })
                print("MARKET_REFRESH_ERROR:", str(exc)[:1800], file=sys.stderr)
            finally:
                _refresh_lock.release()
        time.sleep(REFRESH_SECONDS)

def is_local_host_header(host_header: str | None) -> bool:
    """Reject DNS-rebinding and non-loopback Host headers."""
    if not host_header:
        return False
    try:
        parsed = urlsplit("//" + host_header.strip())
        return (
            parsed.username is None and parsed.password is None
            and parsed.hostname in {"localhost", "127.0.0.1"}
            and parsed.port == PORT
            and not parsed.path and not parsed.query and not parsed.fragment
        )
    except ValueError:
        return False


def is_local_origin(origin: str | None) -> bool:
    """Allow browser writes only from this exact local origin."""
    if not origin:
        return False
    try:
        parsed = urlsplit(origin)
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"localhost", "127.0.0.1"}
            and parsed.port == PORT
            and parsed.path in {"", "/"}
            and not parsed.query and not parsed.fragment
            and parsed.username is None and parsed.password is None
        )
    except ValueError:
        return False


def is_public_static_path(path: str) -> bool:
    """Only serve app assets and public market data, never local runtime files."""
    return path in {
        "/", "/index.html", "/data/market.json", "/data/candles-status.json"
    } or bool(re.fullmatch(r"/data/candles/[A-Za-z0-9_-]+\\.json", path))


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'self'; object-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' https://cdn.tsetmc.com https://raw.githubusercontent.com; form-action 'self'; frame-src 'none'; frame-ancestors 'none'")
        super().end_headers()

    def _check_request(self, write=False):
        if not is_local_host_header(self.headers.get("Host")):
            self._json({"error": "host not allowed"}, 403)
            return False
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").lower()
        if fetch_site == "cross-site":
            self._json({"error": "cross-site request blocked"}, 403)
            return False
        origin = self.headers.get("Origin")
        if origin and not is_local_origin(origin):
            self._json({"error": "origin not allowed"}, 403)
            return False
        if write and not is_local_origin(origin):
            self._json({"error": "same-origin required"}, 403)
            return False
        return True

    def _json(self, value, status=200):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._check_request(write=False):
            return
        path = urlparse(self.path).path
        if path == "/api/watchlist":
            payload = read_json(WATCHLIST_FILE, {"symbols": []})
            self._json(payload)
            return
        if path == "/api/journal":
            payload = read_json(JOURNAL_FILE, {"version": 1, "signals": [], "trades": []})
            self._json(payload)
            return
        if path == "/api/status":
            with _status_lock:
                snapshot = dict(_status)
            progress = read_json(PROGRESS_FILE, {})
            if snapshot.get("running") and progress:
                snapshot.update({k: v for k, v in progress.items() if k in ("stage", "percent", "completed", "total", "message", "updatedAtUtc")})
                snapshot["progress"] = progress.get("percent", snapshot.get("progress", 0))
            market = read_json(DATA / "market.json", {})
            snapshot["snapshotValid"] = isinstance(market.get("market"), list) and len(market.get("market") or []) >= 500 and bool(market.get("fetchedAtUtc"))
            snapshot["marketCount"] = len(market.get("market") or [])
            snapshot["marketDate"] = market.get("marketDate")
            snapshot["dailyHistoryCoverage"] = market.get("dailyHistoryCoverage") or {}
            self._json(snapshot)
            return
        if path == "/api/monitoring":
            state = read_json(MONITORING_FILE, {"enabled": False})
            ledger = read_json(MONITORING_ALERTS_FILE, {"items": []})
            self._json({"enabled": bool(state.get("enabled")), "updatedAt": state.get("updatedAt"), "alerts": (ledger.get("items") or [])[-100:]})
            return
        if path == "/":
            self.path = "/index.html"
            return super().do_GET()
        if is_public_static_path(path):
            return super().do_GET()
        self._json({"error": "not found"}, 404)

    def do_HEAD(self):
        self._json({"error": "method not allowed"}, 405)

    def do_POST(self):
        if not self._check_request(write=True):
            return
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._json({"error": "application/json required"}, 415)
            return
        path = urlparse(self.path).path
        if path == "/api/monitoring":
            try:
                length = int(self.headers.get("Content-Length") or "0")
                if length < 2 or length > 4096:
                    raise ValueError("invalid monitoring payload size")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict) or not isinstance(payload.get("enabled"), bool):
                    raise ValueError("enabled must be boolean")
                state = {"enabled": payload["enabled"], "updatedAt": now_iso()}
                write_json_atomic(MONITORING_FILE, state)
                self._json({"ok": True, **state})
            except Exception as exc:
                self._json({"error": str(exc)}, 400)
            return
        if path == "/api/journal":
            if self.headers.get("Content-Length") is None:
                self._json({"error": "content length required"}, 411)
                return
            try:
                length = int(self.headers["Content-Length"])
                if length < 2 or length > 2_000_000:
                    raise ValueError("invalid journal payload size")
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict) or not isinstance(payload.get("signals"), list) or not isinstance(payload.get("trades"), list):
                    raise ValueError("journal must contain signals and trades arrays")
                if len(payload["signals"]) > 10000 or len(payload["trades"]) > 10000:
                    raise ValueError("journal record limit exceeded")
                clean = {"version": 1, "signals": payload["signals"], "trades": payload["trades"], "updatedAt": now_iso()}
                write_json_atomic(JOURNAL_FILE, clean)
                self._json({"ok": True, "signals": len(clean["signals"]), "trades": len(clean["trades"])})
            except Exception as exc:
                self._json({"error": str(exc)}, 400)
            return
        if path != "/api/watchlist":
            self._json({"error": "not found"}, 404)
            return
        if self.headers.get("Content-Length") is None:
            self._json({"error": "content length required"}, 411)
            return
        try:
            length = int(self.headers["Content-Length"])
            if length < 2 or length > 10000:
                raise ValueError("invalid payload size")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            symbols = payload.get("symbols") if isinstance(payload, dict) else None
            if not isinstance(symbols, list):
                raise ValueError("symbols must be a list")
            cleaned = []
            for item in symbols:
                symbol = normalize_symbol(item)
                if symbol and symbol not in cleaned:
                    cleaned.append(symbol)
            if len(cleaned) > MAX_WATCHLIST:
                raise ValueError("حداکثر ۴۰ نماد مجاز است")
            write_json_atomic(WATCHLIST_FILE, {"symbols": cleaned, "updatedAt": now_iso()})
            self._json({"ok": True, "symbols": cleaned})
        except Exception as exc:
            self._json({"error": str(exc)}, 400)

    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

def main():
    DATA.mkdir(exist_ok=True)
    if not WATCHLIST_FILE.exists():
        write_json_atomic(WATCHLIST_FILE, {"symbols": [], "updatedAt": now_iso()})
    thread = threading.Thread(target=refresh_market_loop, name="market-refresh", daemon=True)
    thread.start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    print("Shekar Alfa X2 local server: http://localhost:%d" % PORT)
    print("Market refresh interval: %d seconds" % REFRESH_SECONDS)
    print("Daily OHLC target: 65 valid trading candles where source coverage permits")
    print("Intraday TSETMC trades: %s | max symbols: %d | history sessions (max 30): %d" % (
        "enabled" if INTRADAY_ENABLED else "disabled",
        INTRADAY_MAX_SYMBOLS, INTRADAY_HISTORY_SESSIONS,
    ))
    print("Telegram: %s" % ("enabled" if os.environ.get("TELEGRAM_ENABLED") == "1" else "disabled"))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()

if __name__ == "__main__":
    main()
