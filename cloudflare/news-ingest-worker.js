/**
 * India Market Radar — full-market news ingestion worker.
 * Deploy verification marker: Worker-native RSS parser is active.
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
 *   SUPABASE_URL (optional; built-in project URL fallback)
 *   SUPABASE_SERVICE_ROLE_KEY (secret; never expose to the browser)
 *   RSS_FEEDS (optional Text JSON array)
 */
const USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";
// Generic NSE page used when an announcement has no document link of its own (e.g. mutual fund NAV declarations).
const NSE_GENERIC_LINK = "https://www.nseindia.com/companies-listing/corporate-filings-announcements";
// Per-run insert budget: keeps a run well inside Cloudflare's subrequest limit even if a feed returns thousands of items.
const MAX_ROWS_PER_RUN = 1500;
const INSERT_BATCH_SIZE = 500;
const SUPABASE_URL_FALLBACK = "https://frwehaewtfpjzjuhtfit.supabase.co";

function getSupabaseUrl(env) {
  const url = env.SUPABASE_URL || SUPABASE_URL_FALLBACK;
  return url.endsWith("/") ? url.slice(0, -1) : url;
}

const DEFAULT_FEEDS = [
  { name: "NSE — All-company announcements", url: "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml", fallbackUrls: ["https://archives.nseindia.com/content/RSS/Online_announcements.xml"] },
  { name: "BSE — All-company announcements", url: "https://www.bseindia.com/data/xml/announcements.xml" },
  { name: "PIB — Government press releases", url: "https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3&reg=3", fallbackUrls: ["https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3&reg=48", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=1"] },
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

// RSS parser compatibility fix (kept Worker-native; no DOMParser dependency).
// Cloudflare Workers do not provide the browser DOMParser API. Parse the
// small RSS/Atom subset we need using XML tag boundaries instead.
function decodeXml(value) {
  return value
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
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
  const match = xml.match(new RegExp(
    "<(?:[\\w.-]+:)?" + tagName + "\\b[^>]*>([\\s\\S]*?)<\\/(?:[\\w.-]+:)?" + tagName + "\\s*>", "i"
  ));
  return match ? decodeXml(match[1]) : "";
}
// NSE/BSE/PIB/RBI often publish Indian local times without a timezone.
const MONTHS = { jan: 0, feb: 1, mar: 2, apr: 3, may: 4, jun: 5, jul: 6, aug: 7, sep: 8, oct: 9, nov: 10, dec: 11 };
// "07 Dec 2026 10:15 AM", "07-Dec-2026 10:15:30", "07/12/2026 10:15": Indian local time, returned as UTC ms.
function parseLooseIstDate(s) {
  const time = String.raw`(?:[ ,T]+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?)?$`;
  let day, mon, year, m = s.match(new RegExp(String.raw`^(\d{1,2})[ \-/]([A-Za-z]{3})[a-z]*[ \-/,]+(\d{4})` + time));
  if (m) { day = +m[1]; mon = MONTHS[m[2].toLowerCase()]; year = +m[3]; }
  else {
    m = s.match(new RegExp(String.raw`^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})` + time));
    if (!m) return null;
    day = +m[1]; mon = +m[2] - 1; year = +m[3];
  }
  if (mon === undefined || mon < 0 || mon > 11 || day < 1 || day > 31) return null;
  let hh = +(m[4] || 0); const mm = +(m[5] || 0), ss = +(m[6] || 0);
  if (m[7]) { const pm = /p/i.test(m[7]); if (hh < 1 || hh > 12) return null; if (hh === 12) hh = pm ? 12 : 0; else if (pm) hh += 12; }
  if (hh > 23 || mm > 59 || ss > 59) return null;
  const check = new Date(Date.UTC(year, mon, day));
  if (check.getUTCFullYear() !== year || check.getUTCMonth() !== mon || check.getUTCDate() !== day) return null;
  return Date.UTC(year, mon, day, hh, mm, ss) - 330 * 60 * 1000;
}

function parsePubDate(raw, sourceName, now) {
  const s = String(raw).trim();
  const hasZone = /(?:GMT|UTC|Z|[+-][0-9]{2}:?[0-9]{2})$/i.test(s);
  const indian = /^(NSE|BSE|PIB|RBI)/i.test(sourceName);
  const iso = /^\d{4}-\d{2}-\d{2}T/.test(s);
  // Day-first numeric dates (07/12/2026 = 7 December) must not reach Date.parse, which reads them month-first.
  if (indian && /^\d{1,2}[/.-]\d{1,2}[/.-]\d{4}/.test(s)) {
    const dayFirst = parseLooseIstDate(s);
    return dayFirst === null ? null : new Date(dayFirst);
  }
  let ms = hasZone ? Date.parse(s) : Date.parse(iso ? s + "Z" : s + " GMT");
  if (Number.isNaN(ms)) {
    const loose = indian ? parseLooseIstDate(s) : null;
    return loose === null ? null : new Date(loose);
  }
  const IST = 330 * 60 * 1000;
  if (indian && (!hasZone || ms > (now || Date.now()) + 10 * 60 * 1000)) ms -= IST;
  return new Date(ms);
}

// When <link> is empty: a URL guid, an enclosure, or (exchange feeds only) a URL on the exchange's own domain inside the item.
function fallbackLink(node, sourceName) {
  const guid = tagText(node, "guid");
  if (/^https?:\/\//i.test(guid)) return guid;
  const enc = node.match(/<(?:[\w.-]+:)?enclosure\b[^>]*\burl\s*=\s*(["'])(.*?)\1/i);
  if (enc) return decodeXml(enc[2]);
  const suffix = /^NSE/i.test(sourceName) ? "nseindia.com" : /^BSE/i.test(sourceName) ? "bseindia.com" : null;
  if (!suffix) return "";
  for (const raw of node.match(/https?:\/\/[^\s"'< >\]]+/gi) || []) {
    try {
      const url = decodeXml(raw);
      const host = new URL(url).hostname.toLowerCase();
      if (host === suffix || host.endsWith("." + suffix)) return url;
    } catch { /* ignore malformed URLs */ }
  }
  return "";
}

// Short single-line description for official feeds only (NSE, BSE, PIB, RBI); null when empty or just the title.
function summaryOf(text, title) {
  const t = String(text || "").replace(/\s+/g, " ").trim().slice(0, 600);
  return t && t !== String(title || "").trim() ? t : null;
}

function parseFeedDetailed(xmlText, sourceName, now = Date.now()) {
  if (!/<(?:[\w.-]+:)?(?:rss|feed|RDF)\b/i.test(xmlText) &&
      !/<(?:[\w.-]+:)?(?:item|entry)\b/i.test(xmlText)) {
    throw new Error("Feed response does not look like RSS or Atom XML");
  }
  const nodes = xmlText.match(/<(?:[\w.-]+:)?(?:item|entry)\b[^>]*>[\s\S]*?<\/(?:[\w.-]+:)?(?:item|entry)\s*>/gi) || [];
  const skipped = { no_title: 0, no_link: 0, no_date: 0, link_fallback_used: 0, linkless_accepted: 0, date_first_seen: 0 };
  const official = /^(NSE|BSE|PIB|RBI)/i.test(sourceName);
  let rejectedSample = null;
  const reject = (reason, node) => { skipped[reason]++; if (!rejectedSample) rejectedSample = reason + ": " + snippetOf(node, 420); };
  const items = [];
  for (const node of nodes) {
    const title = tagText(node, "title");
    const published = tagText(node, "pubDate") || tagText(node, "published") ||
      tagText(node, "updated") || tagText(node, "date");
    let link = tagText(node, "link");
    if (!link) {
      const linkTag = node.match(/<(?:[\w.-]+:)?link\b([^>]*)\/?\s*>/i);
      if (linkTag) {
        const href = linkTag[1].match(/\bhref\s*=\s*(["'])(.*?)\1/i);
        if (href) link = decodeXml(href[2]);
      }
    }
    if (!link.trim()) {
      const fallback = fallbackLink(node, sourceName);
      if (fallback) { link = fallback; skipped.link_fallback_used++; }
    }
    // NSE publishes real announcements (e.g. NAV declarations) with no document link; keep them under a generic NSE link.
    let linkless = false;
    if (!link.trim() && title.trim() && /^NSE/i.test(sourceName)) {
      link = NSE_GENERIC_LINK;
      linkless = true;
      skipped.linkless_accepted++;
    }
    let date = published ? parsePubDate(published, sourceName) : null;
    let dateSource = "feed";
    // PIB items carry no date at all. Use the time we first see them and label it as such; never invent a publish time.
    if (!published && /^PIB/i.test(sourceName)) {
      date = new Date(now);
      dateSource = "first_seen";
      skipped.date_first_seen++;
    }
    if (!title.trim()) { reject("no_title", node); continue; }
    if (!link.trim()) { reject("no_link", node); continue; }
    if (!date || Number.isNaN(date.getTime())) { reject("no_date", node); continue; }
    items.push({
      title, source: sourceName.slice(0, 120), source_url: link.trim().slice(0, 2000), published_at: date.toISOString(),
      summary: official ? summaryOf(tagText(node, "description"), title) : null, date_source: dateSource, linkless
    });
  }
  return { items, raw: nodes.length, skipped, rejected_sample: rejectedSample };
}
function parseFeed(xmlText, sourceName) { return parseFeedDetailed(xmlText, sourceName).items; }
function snippetOf(text, max = 220) { return String(text || "").replace(/[\u0000-\u001f]+/g, " ").replace(/\s+/g, " ").trim().slice(0, max); }
function diagnose(t) {
  if (t.status === "ok") {
    if (t.items > 0) {
      const rejected = (t.raw_items || 0) - t.items;
      return rejected > 0 && rejected / t.raw_items >= 0.2 ? "partial_rejection" : "items_found";
    }
    return t.raw_items > 0 ? "all_items_rejected" : "empty_feed";
  }
  if (t.http_status === 403 || t.http_status === 401) return "blocked_" + t.http_status;
  if (t.http_status >= 500) return "server_error";
  if (/does not look like RSS/i.test(t.error || "")) return "not_a_feed";
  if (t.http_status >= 400) return "http_" + t.http_status;
  return "network_error";
}

async function fingerprint(item) {
  const raw = (item.linkless ? [item.source, "nolink", item.title, item.published_at] : [item.source, item.source_url]).join("|").toLowerCase();
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(raw));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

// Saves the latest outcome of every feed so failures are visible without Cloudflare dashboard access.
async function saveFeedStatus(env, telemetry) {
  const now = new Date().toISOString();
  const base = (t) => ({
    source: t.source, status: t.status, items: t.items ?? null, error: t.error ?? null,
    attempts: t.attempts && t.attempts.length ? t.attempts : null,
    duration_ms: t.duration_ms ?? null, last_attempt_at: now,
    http_status: t.http_status ?? null, content_type: t.content_type ?? null,
    body_bytes: t.body_bytes ?? null, raw_items: t.raw_items ?? null,
    recent_items: t.recent_items ?? null, skipped: t.skipped ?? null,
    diagnosis: diagnose(t), snippet: t.snippet ?? null, rejected_sample: t.rejected_sample ?? null, newest_item_at: t.newest_item_at ?? null
  });
  const okItems = telemetry.filter((t) => t.status === "ok" && t.items > 0)
    .map((t) => ({ ...base(t), last_success_at: now, last_items_at: now }));
  const okEmpty = telemetry.filter((t) => t.status === "ok" && !(t.items > 0) && !(t.raw_items > 0))
    .map((t) => ({ ...base(t), last_success_at: now }));
  const suspect = telemetry.filter((t) => t.status === "ok" && !(t.items > 0) && t.raw_items > 0).map(base);
  const bad = telemetry.filter((t) => t.status !== "ok").map(base);
  for (const rows of [okItems, okEmpty, suspect, bad]) {
    if (!rows.length) continue;
    try {
      const response = await fetch(getSupabaseUrl(env) + "/rest/v1/news_feed_status?on_conflict=source", {
        method: "POST",
        headers: {
          "apikey": env.SUPABASE_SERVICE_ROLE_KEY,
          "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY,
          "Content-Type": "application/json",
          "Prefer": "resolution=merge-duplicates,return=minimal"
        },
        body: JSON.stringify(rows)
      });
      if (!response.ok) console.error("news_feed_status save failed: HTTP " + response.status);
    } catch (error) {
      console.error("news_feed_status save error: " + String(error).slice(0, 200));
    }
  }
}

async function ingest(env) {
  const supabaseUrl = getSupabaseUrl(env);
  if (!env.SUPABASE_SERVICE_ROLE_KEY) {
    throw new Error("Missing SUPABASE_SERVICE_ROLE_KEY Worker secret");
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
    const attempts = [];
    let usedHost = null;
    let diag = {};
    try {
      const candidateUrls = [feed.url, ...(Array.isArray(feed.fallbackUrls) ? feed.fallbackUrls : [])];
      let parsed = null;
      let lastError = null;
      for (const candidateUrl of candidateUrls) {
        const host = new URL(candidateUrl).host;
        for (let attempt = 1; attempt <= 2; attempt++) {
          let bodyText = "";
          diag = {};
          try {
            const isPib = /pib\.gov\.in/i.test(candidateUrl);
            const response = await fetch(candidateUrl, {
              headers: {
                "User-Agent": USER_AGENT,
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
                "Accept-Language": "en-IN,en;q=0.9",
                "Referer": isPib ? "https://pib.gov.in/" : "https://www.nseindia.com/"
              },
              signal: AbortSignal.timeout(12000)
            });
            bodyText = await response.text();
            diag = { http_status: response.status, content_type: (response.headers.get("content-type") || "").slice(0,80), body_bytes: new TextEncoder().encode(bodyText).length };
            if (!response.ok) {
              const httpError = new Error("HTTP " + response.status);
              httpError.status = response.status;
              throw httpError;
            }
            const detail = parseFeedDetailed(bodyText, feed.name);
            parsed = detail.items;
            diag.raw_items = detail.raw;
            diag.skipped = detail.skipped;
            diag.rejected_sample = detail.rejected_sample;
            if (!parsed.length) diag.snippet = snippetOf(bodyText);
            usedHost = host;
            break;
          } catch (error) {
            diag.snippet = snippetOf(bodyText);
            lastError = error;
            attempts.push(host + " #" + attempt + ": " + String(error.message || error).slice(0, 80));
            // Retry once for transient failures (5xx, 429, timeouts); never for 4xx blocks.
            const retryable = !error.status || error.status >= 500 || error.status === 429;
            if (!retryable || attempt === 2) break;
            await new Promise((resolve) => setTimeout(resolve, 400));
          }
        }
        if (parsed !== null) break;
      }
      if (parsed === null) throw lastError || new Error("All feed endpoints failed");
      const newest = parsed.reduce((m, i) => (i.published_at > m ? i.published_at : m), "");
      const windowStart = Date.now() - 7 * 24 * 60 * 60 * 1000;
      telemetry.push({
        source: feed.name, status: "ok", items: parsed.length, used_host: usedHost, attempts,
        duration_ms: Date.now() - started, ...diag, newest_item_at: newest || null,
        recent_items: parsed.filter((i) => Date.parse(i.published_at) >= windowStart).length
      });
      return parsed;
    } catch (error) {
      telemetry.push({
        source: feed.name, status: "error", attempts,
        error: String(error).slice(0, 240), duration_ms: Date.now() - started, ...diag
      });
      return [];
    }
  }));

  await saveFeedStatus(env, telemetry);

  const all = results.flat();
  const cutoff = Date.now() - 7 * 24 * 60 * 60 * 1000;
  const recent = all.filter((item) => Date.parse(item.published_at) >= cutoff);
  const unique = new Map();
  for (const item of recent) {
    item.fingerprint = await fingerprint(item);
    unique.set(item.fingerprint, item);
  }
  const allRows = [...unique.values()].sort((x, y) => (x.published_at < y.published_at ? 1 : x.published_at > y.published_at ? -1 : 0));
  const truncated = Math.max(0, allRows.length - MAX_ROWS_PER_RUN);
  const rows = allRows.slice(0, MAX_ROWS_PER_RUN).map((i) => ({
    fingerprint: i.fingerprint, title: i.title, source: i.source, source_url: i.source_url,
    published_at: i.published_at, summary: i.summary ?? null, date_source: i.date_source || "feed"
  }));
  let inserted = 0;

  // Newest first, in batches of 500: at most 3 requests per run.
  for (let i = 0; i < rows.length; i += INSERT_BATCH_SIZE) {
    const batch = rows.slice(i, i + INSERT_BATCH_SIZE);
    const endpoint = supabaseUrl +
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
    items_truncated_by_cap: truncated,
    completed_at: new Date().toISOString()
  }));

  if (telemetry.length && telemetry.every((item) => item.status === "error")) {
    throw new Error("All configured RSS feeds failed");
  }
  return { feeds: telemetry, items_sent: inserted, items_truncated: truncated };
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

    if (url.pathname === "/companies" && request.method === "GET") {
      if (!env.SUPABASE_SERVICE_ROLE_KEY) return Response.json({ ok: false, error: "Company search is not configured" }, { status: 503, headers: cors });
      const requestedLimit = Number(url.searchParams.get("limit") || 40);
      const limit = Math.max(1, Math.min(1000, Number.isFinite(requestedLimit) ? requestedLimit : 40));
      const requestedOffset = Number(url.searchParams.get("offset") || 0);
      const offset = Math.max(0, Math.min(100000, Number.isFinite(requestedOffset) ? Math.floor(requestedOffset) : 0));
      const query = (url.searchParams.get("q") || "").trim().toUpperCase().replace(/[^A-Z0-9 .&-]/g, "").slice(0, 60);
      const all = url.searchParams.get("all") === "true";
      const params = new URLSearchParams({ select: "symbol,company_name,series,industry,isin,master_source", exchange: "eq.NSE", active: "eq.true", order: "company_name.asc", limit: String(limit), offset: String(offset) });
      if (query) params.set("or", "(symbol.ilike.*" + query + "*,company_name.ilike.*" + query + "*)");
      const response = await fetch(getSupabaseUrl(env) + "/rest/v1/stocks?" + params.toString(), {
        headers: {
          "apikey": env.SUPABASE_SERVICE_ROLE_KEY,
          "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY,
          "Prefer": "count=exact",
          "Range-Unit": "items",
          "Range": offset + "-" + (offset + limit - 1)
        }
      });
      if (!response.ok) return Response.json({ ok: false, error: "Company search unavailable" }, { status: 502, headers: cors });
      const companies = await response.json();
      const contentRange = response.headers.get("Content-Range") || "";
      const totalPart = contentRange.split("/").pop();
      const total = totalPart && totalPart !== "*" ? Number(totalPart) : null;
      return Response.json({ ok: true, count: companies.length, total: Number.isFinite(total) ? total : null, offset, companies }, {
        headers: { ...cors, "Cache-Control": all ? "public, max-age=300, s-maxage=300" : "public, max-age=60, s-maxage=60" }
      });
    }

    if (url.pathname === "/company-financials" && request.method === "GET") {
      if (!env.SUPABASE_SERVICE_ROLE_KEY) return Response.json({ ok: false, error: "Financial data is not configured" }, { status: 503, headers: cors });
      const symbol = (url.searchParams.get("symbol") || "").trim().toUpperCase().replace(/[^A-Z0-9&.-]/g, "").slice(0, 30);
      if (!symbol) return Response.json({ ok: false, error: "A valid NSE symbol is required" }, { status: 400, headers: cors });
      const statement = url.searchParams.get("statement") || "income";
      const periodType = url.searchParams.get("period_type") || "annual";
      if (!["income", "balance_sheet", "cash_flow"].includes(statement) || !["annual", "quarterly"].includes(periodType)) {
        return Response.json({ ok: false, error: "Invalid statement or period type" }, { status: 400, headers: cors });
      }
      const params = new URLSearchParams({
        select: "id,symbol,statement,period_type,basis,period_end,currency,unit,data,provider,source_url,fetched_at",
        symbol: "eq." + symbol, statement: "eq." + statement, period_type: "eq." + periodType,
        order: "period_end.desc", limit: "20"
      });
      const response = await fetch(getSupabaseUrl(env) + "/rest/v1/company_financial_statements?" + params.toString(), {
        headers: { "apikey": env.SUPABASE_SERVICE_ROLE_KEY, "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY }
      });
      if (!response.ok) return Response.json({ ok: false, error: "Financial statements unavailable" }, { status: 502, headers: cors });
      const statements = await response.json();
      const stockParams = new URLSearchParams({ select: "symbol,company_name,series,industry,isin", symbol: "eq." + symbol, exchange: "eq.NSE", limit: "1" });
      const stockResponse = await fetch(getSupabaseUrl(env) + "/rest/v1/stocks?" + stockParams.toString(), {
        headers: { "apikey": env.SUPABASE_SERVICE_ROLE_KEY, "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY }
      });
      const companies = stockResponse.ok ? await stockResponse.json() : [];
      return Response.json({ ok: true, company: companies[0] || null, statements }, {
        headers: { ...cors, "Cache-Control": "public, max-age=300, s-maxage=300" }
      });
    }

    if (url.pathname === "/news" && request.method === "GET") {
      const missingBindings = [];
      if (!env.SUPABASE_SERVICE_ROLE_KEY) missingBindings.push("SUPABASE_SERVICE_ROLE_KEY");
      if (missingBindings.length) {
        return Response.json({
          ok: false,
          error: "Worker configuration is missing required bindings",
          missing: missingBindings
        }, { status: 503, headers: cors });
      }
      const requestedLimit = Number(url.searchParams.get("limit") || 100);
      const limit = Math.max(1, Math.min(250, Number.isFinite(requestedLimit) ? requestedLimit : 100));
      const baseUrl = getSupabaseUrl(env);
      const endpoint = baseUrl +
        "/rest/v1/live_news_items?select=id,title,source,source_url,published_at,ingested_at,summary,date_source&order=published_at.desc&limit=" + limit;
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

    if (url.pathname === "/feeds" && request.method === "GET") {
      if (!env.SUPABASE_SERVICE_ROLE_KEY) {
        return Response.json({ ok: false, error: "Worker configuration is missing required bindings" }, { status: 503, headers: cors });
      }
      const response = await fetch(getSupabaseUrl(env) + "/rest/v1/news_feed_status?select=*&order=source.asc", {
        headers: { "apikey": env.SUPABASE_SERVICE_ROLE_KEY, "Authorization": "Bearer " + env.SUPABASE_SERVICE_ROLE_KEY }
      });
      if (!response.ok) return Response.json({ ok: false, error: "Feed status unavailable" }, { status: 502, headers: cors });
      const rows = await response.json();
      const nowMs = Date.now();
      const feeds = rows.map((f) => ({
        ...f, minutes_since_success: f.last_success_at ? Math.round((nowMs - Date.parse(f.last_success_at)) / 60000) : null
      }));
      return Response.json({
        ok: true, generated_at: new Date(nowMs).toISOString(), total: feeds.length,
        failing: feeds.filter((f) => f.status !== "ok").map((f) => f.source),
        suspect: feeds.filter((f) => ["all_items_rejected", "partial_rejection", "not_a_feed"].includes(f.diagnosis)).map((f) => f.source),
        empty: feeds.filter((f) => f.diagnosis === "empty_feed").map((f) => f.source), feeds
      }, { headers: { ...cors, "Cache-Control": "public, max-age=30, s-maxage=30" } });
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
