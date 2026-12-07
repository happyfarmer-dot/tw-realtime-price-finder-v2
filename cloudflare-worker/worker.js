/**
 * TW-RealTime-Price-Finder — Cloudflare Worker CORS Proxy
 * 免費額度：每天 100,000 次請求、不休眠、低延遲
 *
 * 部署方式：
 * 1. 登入 https://dash.cloudflare.com/ → 左側「Workers & Pages」→「Create」→「Create Worker」
 * 2. 點「Deploy」後再點「Edit code」，將本檔全部貼上取代原內容，按右上角「Deploy」
 * 3. 複製產生的 https://xxxx.你的帳號.workers.dev 網址，貼到比價網頁右上角「⚙️ 設定」即可！
 */

const ALLOWED_HOST_SUFFIXES = [
  "pchome.com.tw",
  "momoshop.com.tw",
  "carrefour.com.tw",
  "uni-prosperity.com.tw",
  "friday.tw",
  "feebee.com.tw",
  "biggo.com.tw",
];

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, Accept",
};

function isAllowedUrl(rawUrl) {
  try {
    const u = new URL(rawUrl);
    if (u.protocol !== "https:" && u.protocol !== "http:") return false;
    const host = u.hostname.toLowerCase();
    return ALLOWED_HOST_SUFFIXES.some((s) => host === s || host.endsWith("." + s));
  } catch {
    return false;
  }
}

export default {
  async fetch(request) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    const reqUrl = new URL(request.url);

    // 1. Health check (給前端設定頁「測試並套用」驗證用)
    if (reqUrl.pathname === "/api/health" || reqUrl.pathname === "/") {
      return new Response(
        JSON.stringify({
          status: "ok",
          service: "TW-RealTime-Price-Finder-Worker",
          mode: "proxy",
        }),
        {
          status: 200,
          headers: { "Content-Type": "application/json; charset=utf-8", ...CORS_HEADERS },
        }
      );
    }

    // 2. Proxy endpoint: /proxy?url=...
    if (reqUrl.pathname === "/proxy") {
      const target = reqUrl.searchParams.get("url") || "";
      if (!isAllowedUrl(target)) {
        return new Response(JSON.stringify({ error: "Target host not allowed" }), {
          status: 403,
          headers: { "Content-Type": "application/json", ...CORS_HEADERS },
        });
      }

      const headers = new Headers({
        "User-Agent":
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json,*/*;q=0.8",
        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
      });

      const init = {
        method: request.method,
        headers,
        redirect: "follow",
      };
      if (request.method === "POST") {
        headers.set("Content-Type", "application/json");
        init.body = await request.text();
      }

      try {
        const upstream = await fetch(target, init);
        const body = await upstream.text();
        return new Response(body, {
          status: upstream.status,
          headers: {
            "Content-Type": upstream.headers.get("Content-Type") || "text/plain; charset=utf-8",
            "Cache-Control": "public, max-age=60",
            ...CORS_HEADERS,
          },
        });
      } catch (err) {
        return new Response(JSON.stringify({ error: String(err) }), {
          status: 502,
          headers: { "Content-Type": "application/json", ...CORS_HEADERS },
        });
      }
    }

    return new Response("Not Found", { status: 404, headers: CORS_HEADERS });
  },
};
