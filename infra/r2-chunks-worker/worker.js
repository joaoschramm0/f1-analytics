const ALLOWED_ORIGIN = "https://f1-analytics-two.vercel.app";
const LIVE_RE = /^\/live\/([1-9]\d{0,11})\/w_(0|[1-9]\d{0,5})\.json\.gz$/;
const TELEMETRY_RE = /^\/telemetry\/([1-9]\d{0,11})\/([1-9]\d{0,2})_([1-9]\d{0,2})\.json\.gz$/;
const CHUNK_CACHE_CONTROL = "public, max-age=31536000, immutable";
const NOT_FOUND_CACHE_CONTROL = "public, max-age=300";

function baseHeaders(extra = {}) {
  const headers = new Headers(extra);
  headers.set("access-control-allow-origin", ALLOWED_ORIGIN);
  headers.set("vary", "Origin");
  headers.set("x-content-type-options", "nosniff");
  return headers;
}

function forbiddenResponse() {
  return new Response("Forbidden", {
    status: 403,
    headers: {
      "cache-control": "no-store",
      "vary": "Origin",
      "x-content-type-options": "nosniff",
    },
  });
}

function isAllowedPath(pathname) {
  const liveMatch = LIVE_RE.exec(pathname);
  if (liveMatch) {
    return Number(liveMatch[2]) % 60 === 0;
  }
  return TELEMETRY_RE.test(pathname);
}

export default {
  async fetch(request, env) {
    const origin = request.headers.get("Origin");

    if (request.method === "OPTIONS") {
      if (origin !== ALLOWED_ORIGIN) {
        return forbiddenResponse();
      }
      return new Response(null, {
        status: 204,
        headers: baseHeaders({
          "access-control-allow-methods": "GET, HEAD, OPTIONS",
          "access-control-max-age": "86400",
          "cache-control": "public, max-age=86400",
        }),
      });
    }

    if (request.method !== "GET" && request.method !== "HEAD") {
      return new Response("Method Not Allowed", {
        status: 405,
        headers: baseHeaders({
          "allow": "GET, HEAD, OPTIONS",
          "cache-control": "no-store",
        }),
      });
    }

    if (origin !== null && origin !== ALLOWED_ORIGIN) {
      return forbiddenResponse();
    }

    const url = new URL(request.url);
    if (url.search !== "") {
      return new Response("Query parameters are not allowed", {
        status: 400,
        headers: baseHeaders({ "cache-control": "no-store" }),
      });
    }

    if (!isAllowedPath(url.pathname)) {
      return new Response("Not Found", {
        status: 404,
        headers: baseHeaders({ "cache-control": NOT_FOUND_CACHE_CONTROL }),
      });
    }

    if (env.CHUNK_LIMITER) {
      const ip = request.headers.get("CF-Connecting-IP") || "unknown";
      const { success } = await env.CHUNK_LIMITER.limit({ key: ip });
      if (!success) {
        return new Response("Too Many Requests", {
          status: 429,
          headers: baseHeaders({
            "retry-after": "60",
            "cache-control": "no-store",
          }),
        });
      }
    }

    const key = url.pathname.slice(1);
    if (request.method === "HEAD") {
      const head = await env.CHUNKS.head(key);
      if (!head) {
        return new Response(null, {
          status: 404,
          headers: baseHeaders({ "cache-control": NOT_FOUND_CACHE_CONTROL }),
        });
      }
      const headers = baseHeaders();
      head.writeHttpMetadata(headers);
      if (!headers.has("content-type")) headers.set("content-type", "application/json; charset=utf-8");
      if (!headers.has("content-encoding")) headers.set("content-encoding", "gzip");
      headers.set("cache-control", CHUNK_CACHE_CONTROL);
      headers.set("etag", head.httpEtag);
      headers.set("content-length", String(head.size));
      return new Response(null, { status: 200, headers });
    }

    const object = await env.CHUNKS.get(key);
    if (!object) {
      return new Response("Not Found", {
        status: 404,
        headers: baseHeaders({ "cache-control": NOT_FOUND_CACHE_CONTROL }),
      });
    }

    const headers = baseHeaders();
    object.writeHttpMetadata(headers);
    if (!headers.has("content-type")) headers.set("content-type", "application/json; charset=utf-8");
    if (!headers.has("content-encoding")) headers.set("content-encoding", "gzip");
    headers.set("cache-control", CHUNK_CACHE_CONTROL);
    headers.set("etag", object.httpEtag);

    return new Response(object.body, {
      status: 200,
      headers,
      encodeBody: "manual",
    });
  },
};
