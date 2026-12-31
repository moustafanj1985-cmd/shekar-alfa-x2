const UPSTREAM = "https://cdn.tsetmc.com";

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
    .replace(/[\\u064B-\\u065F\\u0670]/g, "")
    .replace(/\\u200c/g, "")
    .replace(/[\\u200e\\u200f\\u202a-\\u202e]/g, "")
    .replace(/\\s+/g, " ")
    .trim();
}

function json(body, status = 200, extra = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "access-control-allow-origin": "*",
      "access-control-allow-methods": "GET, OPTIONS",
      "access-control-allow-headers": "Accept, Content-Type",
      "cache-control": "no-store",
      ...extra,
    },
  });
}

export default {
  async fetch(request) {
    const url = new URL(request.url);

    if (request.method === "OPTIONS") {
      return new Response(null, {
        status: 204,
        headers: {
          "access-control-allow-origin": "*",
          "access-control-allow-methods": "GET, OPTIONS",
          "access-control-allow-headers": "Accept, Content-Type",
          "access-control-max-age": "86400",
        },
      });
    }

    if (request.method !== "GET") {
      return json({ error: "method_not_allowed" }, 405);
    }

    if (url.pathname === "/health") {
      return json({ ok: true, service: "shekar-tsetmc-proxy", normalization: "Persian-Arabic lookup" });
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

    try {
      const upstream = await fetch(upstreamUrl, {
        method: "GET",
        headers: {
          "accept": "application/json, text/plain, */*",
          "user-agent": "Mozilla/5.0 (compatible; ShekarAlfaX2/1.0)",
          "referer": "https://www.tsetmc.com/",
        },
        cf: cacheTtl ? { cacheTtl, cacheEverything: true } : undefined,
        signal: AbortSignal.timeout(12000),
      });

      const body = await upstream.text();
      if (!upstream.ok) {
        return json({ error: "upstream_error", status: upstream.status }, 502);
      }

      try {
        JSON.parse(body);
      } catch {
        return json({ error: "upstream_non_json" }, 502);
      }

      return new Response(body, {
        status: 200,
        headers: {
          "content-type": "application/json; charset=utf-8",
          "access-control-allow-origin": "*",
          "cache-control": cacheTtl ? "public, max-age=300" : "no-store",
        },
      });
    } catch (error) {
      return json({ error: "upstream_unavailable", detail: String(error).slice(0, 180) }, 502);
    }
  },
};
