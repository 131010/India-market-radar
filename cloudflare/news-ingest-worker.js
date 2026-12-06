/**
 * India Market Radar — RSS news ingestion worker.
 *
 * Runs on a Cloudflare Cron Trigger, fetches configured RSS/Atom feeds,
 * stores headline metadata and source links in Supabase, and deduplicates
 * by a stable SHA-256 fingerprint. It deliberately does not copy article
 * bodies or publisher summaries.
 *
 * Required Worker bindings/secrets:
 *   SUPABASE_URL
 *   SUPABASE_SERVICE_ROLE_KEY (secret; never expose to the browser)
 *   RSS_FEEDS (JSON array: [{ "name": "...", "url": "https://..." }])
 */
const USER_AGENT = "IndiaMarketRadarNewsBot/1.0 (+https://131010.github.io/India-market-radar/)";

function textOf(node, tag) {
  const el = node.getElementsByTagName(tag)[0];
  return el ? (el.textContent || "").trim() : "";
}

function parseFeed(xmlText, sourceName) {
  const doc = new DOMParser().parseFromString(xmlText, "application/xml");
  if (doc.querySelector("parsererror")) throw new Error("Feed returned invalid XML");
  const nodes = [...doc.getElementsByTagName("item"), ...doc.getElementsByTagName("entry")];
  return nodes.map((node) => {
    const title = textOf(node, "title");
    const published = textOf(node, "pubDate") || textOf(node, "published") ||
      textOf(node, "updated") || textOf(node, "dc:date");
    let link = textOf(node, "link");
    if (!link) {
      const linkNode = node.getElementsByTagName("link")[0];
      if (linkNode) link = linkNode.getAttribute("href") || "";
    }
    const date = published ? new Date(published) : null;
    if (!title || !link || !date || Number.isNaN(date.getTime())) return null;
    return {
      title: title.replace(/\s+/g, " ").trim().slice(0, 700),
      source: sourceName.slice(0, 120),
      source_url: link.slice(0, 2000),
      published_at: date.toISOString(),
    };
  }).filter(Boolean);
}

async function fingerprint(item) {
  const raw = [item.source_url, item.title, item.published_at].join("|").toLowerCase();
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(raw));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function ingest(env) {
  if (!env.SUPABASE_URL || !env.SUPABASE_SERVICE_ROLE_KEY) {
    throw new Error("Missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY Worker secret");
  }
  let feeds;
  try { feeds = JSON.parse(env.RSS_FEEDS || "[]"); }
  catch { throw new Error("RSS_FEEDS must be a JSON array"); }
  if (!Array.isArray(feeds)) throw new Error("RSS_FEEDS must be a JSON array");
  if (!feeds.length) {
    console.log("RSS_FEEDS is empty; ingestion is safely idle until approved sources are configured.");
    return { feeds: [], items_sent: 0, configured: false };
  }

  const all = [];
  const telemetry = [];
  for (const feed of feeds) {
    if (!feed || !feed.name || !feed.url) continue;
    const started = Date.now();
    try {
      const response = await fetch(feed.url, {
        headers: { "User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml" },
        signal: AbortSignal.timeout(12000),
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const parsed = parseFeed(await response.text(), feed.name);
      all.push(...parsed);
      telemetry.push({ source: feed.name, status: "ok", items: parsed.length, duration_ms: Date.now() - started });
    } catch (error) {
      telemetry.push({ source: feed.name, status: "error", error: String(error).slice(0, 240), duration_ms: Date.now() - started });
    }
  }

  const cutoff = Date.now() - 7 * 24 * 60 * 60 * 1000;
  const recent = all.filter((item) => Date.parse(item.published_at) >= cutoff);
  const unique = new Map();
  for (const item of recent) {
    item.fingerprint = await fingerprint(item);
    unique.set(item.fingerprint, item);
  }
  const rows = [...unique.values()];
  let inserted = 0;
  if (rows.length) {
    const endpoint = env.SUPABASE_URL.replace(/\/$/, "") +
      "/rest/v1/live_news_items?on_conflict=fingerprint";
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        "apikey": env.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY,
        "Content-Type": "application/json",
        "Prefer": "resolution=ignore-duplicates,return=minimal",
      },
      body: JSON.stringify(rows),
    });
    if (!response.ok) throw new Error("Supabase insert failed: HTTP " + response.status + " " + (await response.text()).slice(0, 500));
    inserted = rows.length;
  }

  console.log(JSON.stringify({
    event: "rss_ingestion_complete",
    feeds: telemetry,
    unique_recent_items_sent: inserted,
    completed_at: new Date().toISOString(),
  }));
  if (telemetry.length && telemetry.every((item) => item.status === "error")) {
    throw new Error("All configured RSS feeds failed");
  }
  return { feeds: telemetry, items_sent: inserted };
}

export default {
  async scheduled(controller, env, ctx) {
    ctx.waitUntil(ingest(env));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    const cors = {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      "Cache-Control": "no-store",
    };
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    if (url.pathname === "/health") {
      return Response.json({ ok: true, service: "india-market-radar-news-ingest", schedule: "*/5 * * * *" }, { headers: cors });
    }
    if (url.pathname === "/news" && request.method === "GET") {
      if (!env.SUPABASE_URL || !env.SUPABASE_SERVICE_ROLE_KEY) {
        return Response.json({ ok: false, error: "Worker secrets are not configured" }, { status: 503, headers: cors });
      }
      const baseUrl = env.SUPABASE_URL.endsWith("/") ? env.SUPABASE_URL.slice(0, -1) : env.SUPABASE_URL;
      const endpoint = baseUrl +
        "/rest/v1/live_news_items?select=id,title,source,source_url,published_at,ingested_at&order=published_at.desc&limit=30";
      const response = await fetch(endpoint, {
        headers: {
          "apikey": env.SUPABASE_SERVICE_ROLE_KEY,
          "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY,
        },
      });
      if (!response.ok) {
        return Response.json({ ok: false, error: "News database unavailable" }, { status: 502, headers: cors });
      }
      const items = await response.json();
      return Response.json({ ok: true, items }, { headers: { ...cors, "Cache-Control": "public, max-age=20, s-maxage=20" } });
    }
    if (url.pathname === "/run" && request.method === "POST") {
      const supplied = request.headers.get("Authorization") || "";
      if (!env.WORKER_ADMIN_TOKEN || supplied !== "Bearer " + env.WORKER_ADMIN_TOKEN) {
        return Response.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: cors });
      }
      const result = await ingest(env);
      return Response.json({ ok: true, ...result }, { headers: cors });
    }
    return new Response("India Market Radar news ingestion worker", { status: 200, headers: cors });
  },
};
