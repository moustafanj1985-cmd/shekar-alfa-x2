const UPSTREAM = "https://cdn.tsetmc.com";
const MOFID_UPSTREAM = "https://bv.emofid.com/gateway";

// Normalize Arabic/Persian spelling variants for symbol lookup only.
// Never apply this to InsCode, ISIN, prices, or raw market records.
function normalizePersian(value) {
  return String(value || "")
    .normalize("NFC")
    .replace(/[يى]/g, "ی")
    .replace(/ك/g, "ک")
    .replace(/[ۀة]/g, "ه")
    .replace(/[أإٱ]/g, "ا")
    .replace(/ـ/g, "")
    .replace(/[\u064B-\u065F\u0670]/g, "")
    .replace(/\u200c/g, "")
    .replace(/[\u200e\u200f\u202a-\u202e]/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function json(body, status = 200, extra = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "access-control-allow-origin": "*",
      "access-control-allow-methods": "GET, POST, OPTIONS",
      "access-control-allow-headers": "Accept, Content-Type, Authorization",
      "cache-control": "no-store",
      ...extra,
    },
  });
}

function mofidAcceptInfo(serverOffsetMs = 0) {
  const serverNowMs = BigInt(Math.trunc(Date.now() + serverOffsetMs));
  return (serverNowMs * 4564567n).toString() + ".3094776426";
}

async function fetchMofidHistory(isin, days, adjusted) {
  const nowSeconds = Math.floor(Date.now() / 1000);
  const upstreamUrl = new URL(MOFID_UPSTREAM + "/quotes/history");
  upstreamUrl.searchParams.set("symbol", isin);
  upstreamUrl.searchParams.set("resolution", "1D");
  upstreamUrl.searchParams.set("from_time", String(nowSeconds - days * 86400));
  upstreamUrl.searchParams.set("to_time", String(nowSeconds));
  upstreamUrl.searchParams.set("adjusted", String(adjusted));

  const headers = {
    "accept": "application/json, text/plain, */*",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36",
    "referer": "https://bv.emofid.com/market",
    "origin": "https://bv.emofid.com",
    "accept-info": mofidAcceptInfo(),
  };

  let upstream = await fetch(upstreamUrl.toString(), {
    method: "GET",
    headers,
    cf: { cacheTtl: 900, cacheEverything: true },
    signal: AbortSignal.timeout(20000),
  });

  // Resync the gateway's clock-derived anti-scrape header once if needed.
  if (upstream.status === 401) {
    try {
      const epochResponse = await fetch(MOFID_UPSTREAM + "/epoch", {
        headers: {
          "accept": "text/plain, */*",
          "referer": "https://bv.emofid.com/market",
          "origin": "https://bv.emofid.com",
          "user-agent": headers["user-agent"],
        },
        signal: AbortSignal.timeout(8000),
      });
      const serverMs = Number((await epochResponse.text()).trim());
      if (epochResponse.ok && Number.isFinite(serverMs)) {
        headers["accept-info"] = mofidAcceptInfo(serverMs - Date.now());
        upstream = await fetch(upstreamUrl.toString(), {
          method: "GET",
          headers,
          cf: { cacheTtl: 900, cacheEverything: true },
          signal: AbortSignal.timeout(20000),
        });
      }
    } catch {
      // Preserve the original 401 as the useful upstream error below.
    }
  }

  const body = await upstream.text();
  if (!upstream.ok) {
    throw new Error("Mofid upstream HTTP " + upstream.status + ": " + body.slice(0, 180));
  }

  let payload;
  try {
    payload = JSON.parse(body);
  } catch {
    throw new Error("Mofid upstream returned non-JSON");
  }
  if (!payload || payload.s !== "ok" || !Array.isArray(payload.t)) {
    throw new Error("Mofid history schema/status invalid: " + JSON.stringify({
      status: payload?.s,
      keys: payload && typeof payload === "object" ? Object.keys(payload) : [],
    }));
  }
  return payload;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "access-control-allow-origin": "*",
          "access-control-allow-methods": "GET, POST, OPTIONS",
          "access-control-allow-headers": "Accept, Content-Type, Authorization",
          "access-control-max-age": "86400",
        },
      });
    }

    if (!["GET", "POST"].includes(request.method)) {
      return json({ error: "method_not_allowed" }, 405);
    }

    // Central history store: the phone uploads only newly collected daily bars.
    if (url.pathname.startsWith("/collector/")) {
      if (request.method !== "POST") return json({ error: "method_not_allowed" }, 405);
      const expected = env.COLLECTOR_TOKEN;
      const supplied = request.headers.get("authorization") || "";
      if (!expected || supplied !== "Bearer " + expected) {
        return json({ error: "unauthorized" }, 401);
      }
      if (!env.MARKET_HISTORY) return json({ error: "storage_not_configured" }, 503);
      const uploadPrefix = "/collector/upload/";
      const isin = url.pathname.startsWith(uploadPrefix) ? url.pathname.slice(uploadPrefix.length) : "";
      if (!/^[A-Z0-9]{12}$/.test(isin)) return json({ error: "not_found" }, 404);
      let incoming;
      try { incoming = await request.json(); } catch { return json({ error: "invalid_json" }, 400); }
      if (!incoming || incoming.isin !== isin || !Array.isArray(incoming.candles) || incoming.candles.length > 1500) {
        return json({ error: "invalid_payload" }, 400);
      }
      const validBars = incoming.candles.every(bar => bar && /^\d{4}-\d{2}-\d{2}$/.test(String(bar.time || "")) &&
        ["open","high","low","close"].every(k => Number.isFinite(Number(bar[k])) && Number(bar[k]) > 0) &&
        Number(bar.low) <= Math.min(Number(bar.open), Number(bar.close)) &&
        Number(bar.high) >= Math.max(Number(bar.open), Number(bar.close)) && Number(bar.low) <= Number(bar.high));
      if (!validBars) return json({ error: "invalid_candle" }, 400);
      const key = "candle:" + isin;
      const previous = await env.MARKET_HISTORY.get(key, { type: "json" });
      const mergeBars = (oldBars, newBars) => {
        const byDate = new Map();
        for (const bar of (Array.isArray(oldBars) ? oldBars : [])) byDate.set(bar.time, bar);
        for (const bar of newBars) byDate.set(bar.time, bar);
        return [...byDate.values()].sort((a,b) => a.time.localeCompare(b.time)).slice(-1300);
      };
      const merged = {
        ...(previous && typeof previous === "object" ? previous : {}),
        ...incoming,
        candles: mergeBars(previous?.candles, incoming.candles),
        adjustedCandles: mergeBars(previous?.adjustedCandles, incoming.adjustedCandles || []),
        candleCount: mergeBars(previous?.candles, incoming.candles).length,
        dataVersion: 4,
        interval: "daily",
        frequencyValidated: true,
        updatedAtUtc: new Date().toISOString(),
        storageVersion: 2
      };
      await env.MARKET_HISTORY.put(key, JSON.stringify(merged));
      await env.MARKET_HISTORY.put("meta:last-upload", JSON.stringify({isin, symbol: incoming.symbol || null, marketDate: incoming.marketDate || null, uploadedAtUtc: merged.updatedAtUtc, candleCount: merged.candleCount}));
      return json({ ok: true, isin, candleCount: merged.candleCount, latestDate: merged.candles.at(-1)?.time || null, uploadedAtUtc: merged.updatedAtUtc });
    }

    if (url.pathname === "/central/status" && request.method === "GET") {
      if (!env.MARKET_HISTORY) return json({ error: "storage_not_configured" }, 503);
      const lastUpload = await env.MARKET_HISTORY.get("meta:last-upload", { type: "json" });
      return json({ ok: true, storage: "cloudflare-kv", lastUpload });
    }
    const historyPrefix = "/central/history/";
    const historyIsin = url.pathname.startsWith(historyPrefix) ? url.pathname.slice(historyPrefix.length) : "";
    if (request.method === "GET" && /^[A-Z0-9]{12}$/.test(historyIsin)) {
      if (!env.MARKET_HISTORY) return json({ error: "storage_not_configured" }, 503);
      const value = await env.MARKET_HISTORY.get("candle:" + historyIsin, { type: "json" });
      if (!value) return json({ error: "not_found", isin: historyIsin }, 404);
      // Normalize records written by earlier collector versions for the frontend's strict daily validator.
      const candles = Array.isArray(value.candles) ? value.candles : [];
      const normalized = {
        ...value,
        candleCount: Number(value.candleCount) || candles.length,
        marketDate: value.marketDate || value.latestCandleDate || candles.at(-1)?.time || null,
        interval: value.interval || "daily",
        frequencyValidated: value.frequencyValidated === true || Number(value.dataVersion) === 4,
      };
      return json(normalized, 200, { "cache-control": "public, max-age=60" });
    }

    if (url.pathname === "/health") {
      return json({
        ok: true,
        service: "shekar-tsetmc-proxy",
        normalization: "Persian-Arabic lookup",
        dailyHistoryProvider: "Bourse View OHLC by ISIN",
      });
    }

    const history = url.pathname.match(/^\/history\/([A-Z0-9]{12})$/);
    if (history) {
      const isin = history[1];
      const requestedDays = Number(url.searchParams.get("days") || "3650");
      if (!Number.isInteger(requestedDays) || requestedDays < 1 || requestedDays > 3650) {
        return json({ error: "invalid_days", allowed: "1..3650" }, 400);
      }
      try {
        const raw = await fetchMofidHistory(isin, requestedDays, false);
        let adjusted = null;
        let adjustedError = null;
        try {
          adjusted = await fetchMofidHistory(isin, requestedDays, true);
        } catch (error) {
          adjustedError = String(error).slice(0, 220);
        }
        return json({
          isin,
          source: "Mofid Bourse View quotes/history",
          raw,
          adjusted,
          adjustedError,
        }, 200, { "cache-control": "public, max-age=900" });
      } catch (error) {
        return json({
          error: "history_upstream_unavailable",
          detail: String(error).slice(0, 220),
        }, 502);
      }
    }

    // Allowlisted TSETMC API proxy used by the static frontend to avoid browser CORS/network blocks.
    const proxyPath = url.pathname.match(/^\/tsetmc\/(.+)$/);
    if (proxyPath) {
      let apiPath;
      try { apiPath = decodeURIComponent(proxyPath[1]); } catch { return json({ error: "invalid_path_encoding" }, 400); }
      const allowed =
        /^Instrument\/GetInstrumentSearch\/[^/]{1,120}$/.test(apiPath) ||
        /^ClosingPrice\/GetChartData\/\d+\/D$/.test(apiPath) ||
        /^ClosingPrice\/GetClosingPriceDailyList\/\d+\/0$/.test(apiPath) ||
        /^ClosingPrice\/GetInstrumentCalendar\/\d+$/.test(apiPath) ||
        /^Trade\/GetTrade\/\d+$/.test(apiPath) ||
        /^Trade\/GetTradeIntraDay\/\d+$/.test(apiPath) ||
        /^Trade\/GetTradeHistory\/\d+\/\d{8}\/(?:true|false)$/.test(apiPath);
      if (!allowed) return json({ error: "tsetmc_route_not_allowed" }, 404);
      const upstreamUrl = UPSTREAM + "/api/" + apiPath.split("/").map(encodeURIComponent).join("/");
      let lastError = "unknown";
      for (let attempt = 1; attempt <= 2; attempt++) {
        try {
          const upstream = await fetch(upstreamUrl, {
            headers: {
              "accept": "application/json, text/plain, */*",
              "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36",
              "referer": "https://www.tsetmc.com/",
              "origin": "https://www.tsetmc.com",
            },
            signal: AbortSignal.timeout(15000),
          });
          const body = await upstream.text();
          if (upstream.ok) {
            try { JSON.parse(body); return new Response(body, { status: 200, headers: {
              "content-type": "application/json; charset=utf-8",
              "access-control-allow-origin": "*",
              "cache-control": "no-store",
              "x-upstream-provider": "tsetmc-public-cdn",
              "x-upstream-attempt": String(attempt),
            }}); } catch { lastError = "TSETMC returned non-JSON: " + body.slice(0,160); }
          } else {
            lastError = "TSETMC HTTP " + upstream.status + ": " + body.slice(0,160);
            if (![429,500,502,503,504].includes(upstream.status)) break;
          }
        } catch (error) { lastError = String(error).slice(0,220); }
        if (attempt < 2) await new Promise(resolve => setTimeout(resolve,500));
      }
      return json({ error: "upstream_unavailable", provider: "TSETMC public CDN", attempts: 2, detail: lastError }, 502);
    }

    let upstreamUrl;
    let cacheTtl = 0;

    const search = url.pathname.match(/^\/search\/([^/]+)$/);
    const chart = url.pathname.match(/^\/chart\/(\d+)\/D$/);

    if (search) {
      const symbol = normalizePersian(decodeURIComponent(search[1]));
      if (!symbol || symbol.length > 40) {
        return json({ error: "invalid_symbol" }, 400);
      }
      upstreamUrl = `${UPSTREAM}/api/Instrument/GetInstrumentSearch/${encodeURIComponent(symbol)}`;
    } else if (chart) {
      upstreamUrl = `${UPSTREAM}/api/ClosingPrice/GetChartData/${chart[1]}/D`;
      cacheTtl = 300;
    } else {
      return json({ error: "not_found" }, 404);
    }

    let lastUpstreamError = "unknown";
    const maxAttempts = 2;
    for (let attempt = 1; attempt <= maxAttempts; attempt++) {
      try {
        const upstream = await fetch(upstreamUrl, {
          method: "GET",
          headers: {
            "accept": "application/json, text/plain, */*",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36",
            "referer": "https://www.tsetmc.com/",
            "origin": "https://www.tsetmc.com",
          },
          cf: cacheTtl ? { cacheTtl, cacheEverything: true } : undefined,
          signal: AbortSignal.timeout(15000),
        });

        const body = await upstream.text();
        if (upstream.ok) {
          try {
            JSON.parse(body);
            return new Response(body, {
              status: 200,
              headers: {
                "content-type": "application/json; charset=utf-8",
                "access-control-allow-origin": "*",
                "cache-control": cacheTtl ? "public, max-age=300" : "no-store",
                "x-upstream-provider": "tsetmc-public-cdn",
                "x-upstream-attempt": String(attempt),
              },
            });
          } catch {
            lastUpstreamError = "TSETMC returned non-JSON response: " + body.slice(0, 160);
          }
        } else {
          lastUpstreamError = "TSETMC HTTP " + upstream.status + ": " + body.slice(0, 160);
          if (![429, 500, 502, 503, 504].includes(upstream.status)) break;
        }
      } catch (error) {
        lastUpstreamError = String(error).slice(0, 220);
      }

      if (attempt < maxAttempts) {
        await new Promise(resolve => setTimeout(resolve, 500));
      }
    }

    return json({
      error: "upstream_unavailable",
      provider: "TSETMC public CDN",
      attempts: maxAttempts,
      detail: lastUpstreamError,
    }, 502);
  },
};
