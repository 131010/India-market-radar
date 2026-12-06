/**
 * India Market Radar — full-market news ingestion worker.
 *
 * Primary coverage:
 *   - NSE market-wide corporate announcements RSS
 *   - BSE market-wide corporate announcements RSS
 *   - PIB and RBI official updates
 *
 * Optional RSS_FEEDS binding (JSON array) adds supplementary feeds such as
 * Yahoo Finance symbol feeds. Those supplements do NOT define the company
 * universe; NSE/BSE market-wide feeds are the all-listed-company backbone.
 *
 * Required Worker bindings/secrets:
 *   SUPABASE_URL
 *   SUPABASE_SERVICE_ROLE_KEY (secret; never expose to the browser)
 *   RSS_FEEDS (optional Text JSON array)
 */
const USER_AGENT = "IndiaMarketRadarNewsBot/1.0 (+https://131010.github.io/India-market-radar/)";

const DEFAULT_FEEDS = [
  { name: "NSE — All-company announcements", url: "https://archives.nseindia.com/content/RSS/Online_announcements.xml" },
  { name: "BSE — All-company announcements", url: "https://www.bseindia.com/data/xml/announcements.xml" },
  { name: "PIB — Government press releases", url: "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=1" },
  { name: "RBI — Press releases", url: "https://rbi.org.in/pressreleases_rss.xml" },
  { name: "RBI — Notifications", url: "https://rbi.org.in/notifications_rss.xml" },
  { name: "RBI — Speeches", url: "https://rbi.org.in/speeches_rss.xml" },
  { name: "RBI — Publications", url: "https://rbi.org.in/Publication_rss.xml" },
  // Yahoo Finance symbol feeds are supplementary only; NSE/BSE feeds above
  // remain the market-wide source for all listed-company announcements.
  { name: "Yahoo Finance — NIFTY 50", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5ENSEI&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — BSE Sensex", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EBSESN&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — Bank Nifty", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5ENSEBANK&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — Reliance", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=RELIANCE.NS&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — HDFC Bank", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=HDFCBANK.NS&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — ICICI Bank", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=ICICIBANK.NS&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — Infosys", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=INFY.NS&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — TCS", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=TCS.NS&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — SBI", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=SBIN.NS&region=IN&lang=en-IN" },
  { name: "Yahoo Finance — L&T", url: "https://feeds.finance.yahoo.com/rss/2.0/headline?s=LT.NS&region=IN&lang=en-IN" }
];

// Cloudflare Workers do not provide the browser DOMParser API. Parse the
// small RSS/Atom subset we need using XML-safe tag boundaries instead.
function decodeXml(value) {
  return value
    .replace(/<!\\[CDATA\\[([\\s\\S]*?)\\]\\]>/g, "$1")
    .replace(/<[^>]*>/g, "")
    .replace(/&#(x[0-9a-f]+|[0-9]+);/gi, (_, code) => {
      const n = code[0].toLowerCase() === "x"
        ? parseInt(code.slice(1), 16) : parseInt(code, 10);
      return Number.isFinite(n) && n >= 0 && n <= 0x10ffff
        ? String.fromCodePoint(n) : "";
    })
    .replace(/&quot;/g, '"')
    .replace(/&apos;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .trim();
}

function tagText(xml, tagName) {
  const escaped = tagName.replace(/[.*+?^{}()|[\\]\\\\]/g, "\\\\function textOf(node, tag) {
  const el = node.getElementsByTagName(tag)[0];
  return el ? (el.textContent || "") : "";
}

function parseFeed(xmlText, sourceName) {
  const doc = new DOMParser().parseFromString(xmlText, "application/xml");
  if (doc.querySelector("parsererror")) throw new Error("Feed returned invalid XML");
  const nodes = [...doc.getElementsByTagName("item"), ...doc.getElementsByTagName("entry")];
  return nodes.map((node) => {
    // Keep feed-provided title text intact; Yahoo RSS terms require unmodified display.
    const title = textOf(node, "title");
    const published = textOf(node, "pubDate") || textOf(node, "published") ||
      textOf(node, "updated") || textOf(node, "dc:date");
    let link = textOf(node, "link");
    if (!link) {
      const linkNode = node.getElementsByTagName("link")[0];
      if (linkNode) link = linkNode.getAttribute("href") || "";
    }
    const date = published ? new Date(published.trim()) : null;
    if (!title.trim() || !link.trim() || !date || Number.isNaN(date.getTime())) return null;
    return {
      title: title,
      source: sourceName.slice(0, 120),
      source_url: link.trim().slice(0, 2000),
      published_at: date.toISOString()
    };
  }).filter(Boolean);
}");
  const match = xml.match(new RegExp(
    "<(?:[\\w.-]+:)?" + escaped + "\\b[^>]*>([\\s\\S]*?)<\\/(?:[\\w.-]+:)?" + escaped + "\\s*>", "i"
  ));
  return match ? decodeXml(match[1]) : "";
}

function parseFeed(xmlText, sourceName) {
  if (!/<(?:[\\w.-]+:)?(?:rss|feed|rdf:RDF|RDF)\\b/i.test(xmlText) &&
      !/<(?:[\\w.-]+:)?(?:item|entry)\\b/i.test(xmlText)) {
    throw new Error("Feed response does not look like RSS or Atom XML");
  }
  const nodes = xmlText.match(/<(?:[\\w.-]+:)?(?:item|entry)\\b[^>]*>[\\s\\S]*?<\\/(?:[\\w.-]+:)?(?:item|entry)\\s*>/gi) || [];
  return nodes.map((node) => {
    // Keep feed-provided title text intact; Yahoo RSS terms require unmodified display.
    const title = tagText(node, "title");
    const published = tagText(node, "pubDate") || tagText(node, "published") ||
      tagText(node, "updated") || tagText(node, "date");
    let link = tagText(node, "link");
    if (!link) {
      const linkTag = node.match(/<(?:[\\w.-]+:)?link\\b([^>]*)\\/?\\s*>/i);
      if (linkTag) {
        const href = linkTag[1].match(/\\bhref\\s*=\\s*(["'])(.*?)\\1/i);
        if (href) link = decodeXml(href[2]);
      }
    }
    const date = published ? new Date(published.trim()) : null;
    if (!title.trim() || !link.trim() || !date || Number.isNaN(date.getTime())) return null;
    return {
      title: title,
      source: sourceName.slice(0, 120),
      source_url: link.trim().slice(0, 2000),
      published_at: date.toISOString()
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

  let extraFeeds = [];
  try {
    extraFeeds = JSON.parse(env.RSS_FEEDS || "[]");
  } catch {
    throw new Error("RSS_FEEDS must be a JSON array");
  }
  if (!Array.isArray(extraFeeds)) throw new Error("RSS_FEEDS must be a JSON array");

  const feedMap = new Map();
  for (const feed of [...DEFAULT_FEEDS, ...extraFeeds]) {
    if (feed && typeof feed.name === "string" && typeof feed.url === "string" &&
        /^https:\/\//i.test(feed.url)) {
      feedMap.set(feed.url, feed);
    }
  }
  const feeds = [...feedMap.values()];

  // Fetch feeds concurrently so the market-wide sources are polled in the same run.
  const telemetry = [];
  const results = await Promise.all(feeds.map(async (feed) => {
    const started = Date.now();
    try {
      const response = await fetch(feed.url, {
        headers: {
          "User-Agent": USER_AGENT,
          "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"
        },
        signal: AbortSignal.timeout(12000)
      });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const parsed = parseFeed(await response.text(), feed.name);
      telemetry.push({
        source: feed.name, status: "ok", items: parsed.length,
        duration_ms: Date.now() - started
      });
      return parsed;
    } catch (error) {
      telemetry.push({
        source: feed.name, status: "error",
        error: String(error).slice(0, 240),
        duration_ms: Date.now() - started
      });
      return [];
    }
  }));

  const all = results.flat();
  const cutoff = Date.now() - 7 * 24 * 60 * 60 * 1000;
  const recent = all.filter((item) => Date.parse(item.published_at) >= cutoff);
  const unique = new Map();
  for (const item of recent) {
    item.fingerprint = await fingerprint(item);
    unique.set(item.fingerprint, item);
  }
  const rows = [...unique.values()];
  let inserted = 0;

  // Keep request bodies comfortably sized for PostgREST.
  for (let i = 0; i < rows.length; i += 200) {
    const batch = rows.slice(i, i + 200);
    const endpoint = env.SUPABASE_URL.replace(/\/$/, "") +
      "/rest/v1/live_news_items?on_conflict=fingerprint";
    const response = await fetch(endpoint, {
      method: "POST",
      headers: {
        "apikey": env.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY,
        "Content-Type": "application/json",
        "Prefer": "resolution=ignore-duplicates,return=minimal"
      },
      body: JSON.stringify(batch)
    });
    if (!response.ok) {
      throw new Error("Supabase insert failed: HTTP " + response.status + " " +
        (await response.text()).slice(0, 500));
    }
    inserted += batch.length;
  }

  telemetry.sort((a, b) => a.source.localeCompare(b.source));
  console.log(JSON.stringify({
    event: "full_market_news_ingestion_complete",
    configured_feeds: feeds.length,
    feeds: telemetry,
    unique_recent_items_sent: inserted,
    completed_at: new Date().toISOString()
  }));

  if (telemetry.length && telemetry.every((item) => item.status === "error")) {
    throw new Error("All configured RSS feeds failed");
  }
  return { feeds: telemetry, items_sent: inserted };
}

export default {
  async scheduled(controller, env, ctx) {
    const scheduledAt = new Date(controller.scheduledTime || Date.now()).toISOString();
    console.log(JSON.stringify({
      event: "full_market_news_ingestion_started",
      cron: controller.cron || "unknown",
      scheduled_at: scheduledAt
    }));

    // Return/await the ingestion promise so Cloudflare records the real
    // scheduled invocation outcome in Cron Events.
    try {
      const result = await ingest(env);
      console.log(JSON.stringify({
        event: "full_market_news_scheduled_run_succeeded",
        scheduled_at: scheduledAt,
        items_sent: result.items_sent,
        completed_at: new Date().toISOString()
      }));
    } catch (error) {
      console.error(JSON.stringify({
        event: "full_market_news_ingestion_failed",
        scheduled_at: scheduledAt,
        error: String(error).slice(0, 1000),
        failed_at: new Date().toISOString()
      }));
      throw error;
    }
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    const cors = {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type",
      "Cache-Control": "no-store"
    };
    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });

    if (url.pathname === "/health") {
      return Response.json({
        ok: true,
        service: "india-market-radar-full-market-news-ingest",
        schedule: "*/5 * * * *",
        default_feeds: DEFAULT_FEEDS.length,
        coverage: ["NSE all-company announcements", "BSE all-company announcements", "PIB", "RBI"]
      }, { headers: cors });
    }

    if (url.pathname === "/news" && request.method === "GET") {
      if (!env.SUPABASE_URL || !env.SUPABASE_SERVICE_ROLE_KEY) {
        return Response.json({ ok: false, error: "Worker secrets are not configured" }, { status: 503, headers: cors });
      }
      const requestedLimit = Number(url.searchParams.get("limit") || 100);
      const limit = Math.max(1, Math.min(250, Number.isFinite(requestedLimit) ? requestedLimit : 100));
      const baseUrl = env.SUPABASE_URL.endsWith("/") ? env.SUPABASE_URL.slice(0, -1) : env.SUPABASE_URL;
      const endpoint = baseUrl +
        "/rest/v1/live_news_items?select=id,title,source,source_url,published_at,ingested_at&order=published_at.desc&limit=" + limit;
      const response = await fetch(endpoint, {
        headers: {
          "apikey": env.SUPABASE_SERVICE_ROLE_KEY,
          "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY
        }
      });
      if (!response.ok) {
        return Response.json({ ok: false, error: "News database unavailable" }, { status: 502, headers: cors });
      }
      const items = await response.json();
      return Response.json({ ok: true, items }, {
        headers: { ...cors, "Cache-Control": "public, max-age=20, s-maxage=20" }
      });
    }

    if (url.pathname === "/run" && request.method === "POST") {
      const supplied = request.headers.get("Authorization") || "";
      if (!env.WORKER_ADMIN_TOKEN || supplied !== "Bearer " + env.WORKER_ADMIN_TOKEN) {
        return Response.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: cors });
      }
      const result = await ingest(env);
      return Response.json({ ok: true, ...result }, { headers: cors });
    }
    return new Response("India Market Radar full-market news ingestion worker", {
      status: 200, headers: cors
    });
  }
};
