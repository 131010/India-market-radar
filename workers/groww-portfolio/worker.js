/**
 * India Market Radar — private Groww portfolio API.
 *
 * Required Worker secrets:
 *   GROWW_API_KEY
 *   GROWW_API_SECRET
 *   PORTFOLIO_ACCESS_CODE
 *   SESSION_SIGNING_SECRET
 *
 * Browser access is protected by a user-entered passcode. The passcode is
 * exchanged for an 8-hour HMAC-signed session token; no credential is shipped
 * in the static site. Configure Cloudflare rate limiting on POST /session.
 */
const SITE_ORIGIN = "https://131010.github.io";
const BASE = "https://api.groww.in";
const DATA_URL = "https://131010.github.io/market-radar/data.json";
const UNIVERSE_URL = "https://raw.githubusercontent.com/131010/market-radar/main/universe.csv";
const SESSION_SECONDS = 8 * 60 * 60;
const TOKEN_CACHE_SECONDS = 4 * 60 * 60;

function response(data, status = 200, origin = SITE_ORIGIN) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
      "access-control-allow-origin": origin,
      "access-control-allow-methods": "GET,POST,OPTIONS",
      "access-control-allow-headers": "content-type,authorization",
      "vary": "Origin"
    }
  });
}
function b64url(bytes) {
  let s = "";
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}
function fromB64url(s) {
  const raw = atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}
async function hmacKey(secret) {
  return crypto.subtle.importKey("raw", new TextEncoder().encode(secret), {name:"HMAC",hash:"SHA-256"}, false, ["sign","verify"]);
}
async function issueSession(secret) {
  const now = Math.floor(Date.now()/1000);
  const head = b64url(new TextEncoder().encode(JSON.stringify({alg:"HS256",typ:"JWT"})));
  const body = b64url(new TextEncoder().encode(JSON.stringify({iat:now,exp:now+SESSION_SECONDS,iss:"market-radar-groww"})));
  const input = head + "." + body;
  const sig = await crypto.subtle.sign("HMAC", await hmacKey(secret), new TextEncoder().encode(input));
  return input + "." + b64url(sig);
}
async function validSession(token, secret) {
  try {
    const parts = token.split(".");
    if (parts.length !== 3) return false;
    const input = parts[0] + "." + parts[1];
    const key = await hmacKey(secret);
    const ok = await crypto.subtle.verify("HMAC", key, fromB64url(parts[2]), new TextEncoder().encode(input));
    if (!ok) return false;
    const payload = JSON.parse(new TextDecoder().decode(fromB64url(parts[1])));
    return payload.iss === "market-radar-groww" && payload.exp > Math.floor(Date.now()/1000);
  } catch { return false; }
}
function safeEqual(a, b) {
  const x = new TextEncoder().encode(a), y = new TextEncoder().encode(b);
  let diff = x.length ^ y.length;
  for (let i=0;i<Math.max(x.length,y.length);i++) diff |= (x[i]||0) ^ (y[i]||0);
  return diff === 0;
}
async function growwToken(env) {
  // Cache is edge-local; cache key changes at UTC date boundary. The token
  // itself is never returned to the browser.
  const cache = caches.default;
  const ist = new Date(Date.now() + 330 * 60 * 1000);
  const cacheKey = new Request("https://portfolio-token-cache.internal/" + ist.toISOString().slice(0,10) + "-" + (ist.getUTCHours() >= 6 ? "post6" : "pre6"));
  const hit = await cache.match(cacheKey);
  if (hit) return (await hit.json()).access_token;

  const timestamp = String(Math.floor(Date.now() / 1000));
  const checksumBytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(env.GROWW_API_SECRET + timestamp));
  const checksum = Array.from(new Uint8Array(checksumBytes), b => b.toString(16).padStart(2,"0")).join("");
  const res = await fetch(BASE + "/v1/token/api/access", {
    method:"POST",
    headers:{"Authorization":"Bearer " + env.GROWW_API_KEY,"Content-Type":"application/json","Accept":"application/json"},
    body:JSON.stringify({key_type:"approval",checksum,timestamp})
  });
  const body = await res.json().catch(()=>({}));
  const token = body.access_token || body.token || body.data?.access_token;
  if (!res.ok || !token) throw new Error("Groww token request failed (" + res.status + "): " + (body.message || body.error || "No access token returned. Check daily API-key approval in Groww."));
  // Groww invalidates API tokens at 06:00 IST. Do not cache across that boundary.
  const istNow = new Date(Date.now() + 330 * 60 * 1000);
  const nextSix = new Date(Date.UTC(istNow.getUTCFullYear(), istNow.getUTCMonth(), istNow.getUTCDate(), 6, 0, 0));
  if (istNow.getUTCHours() >= 6) nextSix.setUTCDate(nextSix.getUTCDate() + 1);
  const secondsToBoundary = Math.max(1, Math.floor((nextSix.getTime() - istNow.getTime()) / 1000) - 60);
  const ttl = Math.min(TOKEN_CACHE_SECONDS, secondsToBoundary);
  await cache.put(cacheKey, new Response(JSON.stringify({access_token:token}), {
    headers:{"content-type":"application/json","cache-control":"public, max-age="+ttl}
  }));
  return token;
}
async function getJson(url, headers = {}) {
  const res = await fetch(url, {headers});
  if (!res.ok) throw new Error("Upstream request failed ("+res.status+"): "+url);
  return res.json();
}
function parseCsvLine(line) {
  // RFC-4180-compatible parser: company names can contain commas and quotes.
  const fields = [];
  let value = "", quoted = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === '"') {
      if (quoted && line[i + 1] === '"') { value += '"'; i++; }
      else quoted = !quoted;
    } else if (ch === "," && !quoted) {
      fields.push(value.trim()); value = "";
    } else value += ch;
  }
  fields.push(value.trim());
  return fields;
}
async function buildPortfolio(env) {
  const token = await growwToken(env);
  const [holdingsPayload, data, csvText] = await Promise.all([
    getJson(BASE + "/v1/holdings/user", {"Authorization":"Bearer "+token,"X-API-VERSION":"1.0","Accept":"application/json"}),
    getJson(DATA_URL, {"Accept":"application/json"}),
    (async()=>{const r=await fetch(UNIVERSE_URL);if(!r.ok)throw new Error("Could not load NSE symbol/ISIN master.");return r.text();})()
  ]);
  const holdings = Array.isArray(holdingsPayload) ? holdingsPayload :
    (holdingsPayload.holdings || holdingsPayload.data?.holdings || holdingsPayload.data || []);
  if (!Array.isArray(holdings)) throw new Error("Unexpected Groww holdings response format.");
  const lines = csvText.trim().split(/\r?\n/);
  const header = parseCsvLine(lines.shift());
  const isinIdx = header.indexOf("ISIN NUMBER"), symbolIdx = header.indexOf("SYMBOL");
  const isinMap = new Map();
  for (const line of lines) {
    const row = parseCsvLine(line);
    if (row[isinIdx] && row[symbolIdx]) isinMap.set(row[isinIdx].toUpperCase(), row[symbolIdx].toUpperCase());
  }
  const breadth = data.market?.breadth || {};
  const prices = new Map((breadth.stocks || []).map(x=>[String(x.symbol).toUpperCase(),x]));
  const rows = [];
  let unmapped = 0, unpriced = 0;
  for (const h of holdings) {
    const isin = String(h.isin || "").toUpperCase();
    const symbol = isinMap.get(isin) || String(h.trading_symbol || "").toUpperCase();
    const qty = Number(h.quantity || 0);
    const avg = Number(h.average_price || 0);
    if (!symbol || !Number.isFinite(qty) || qty <= 0 || !Number.isFinite(avg) || avg < 0) continue;
    const p = prices.get(symbol);
    if (!isinMap.has(isin) && !h.trading_symbol) unmapped++;
    if (!p || !(Number(p.price)>0) || !(Number(p.previous_close)>0)) { unpriced++; rows.push({symbol,quantity:qty,average_price:avg,invested:qty*avg,current_value:null,day_change:null,day_change_pct:null,price_as_of:null}); continue; }
    const invested = qty*avg, current = qty*Number(p.price), previous = qty*Number(p.previous_close);
    rows.push({
      symbol, quantity:qty, average_price:avg,
      invested:Number(invested.toFixed(2)), current_value:Number(current.toFixed(2)),
      day_change:Number((current-previous).toFixed(2)),
      day_change_pct:Number(((current/previous-1)*100).toFixed(2)),
      price_as_of:p.as_of
    });
  }
  const valued = rows.filter(x=>x.current_value !== null);
  const invested = rows.reduce((a,x)=>a+x.invested,0);
  const current = valued.reduce((a,x)=>a+x.current_value,0);
  const day = valued.reduce((a,x)=>a+x.day_change,0);
  const previous = current-day;
  const latestDates = [...new Set(valued.map(x=>x.price_as_of).filter(Boolean))];
  const complete = unpriced === 0 && valued.length === rows.length;
  return {
    status: unpriced ? "partial" : "ok",
    source:"Groww holdings + NSE official bhavcopy",
    market_as_of:latestDates.sort().at(-1) || breadth.as_of || null,
    holdings_count:rows.length, valued_count:valued.length,
    invested:Number(invested.toFixed(2)), current_value:complete?Number(current.toFixed(2)):null,
    overall_return:complete?Number((current-invested).toFixed(2)):null,
    overall_return_pct:complete && invested ? Number(((current/invested-1)*100).toFixed(2)) : null,
    day_change:complete?Number(day.toFixed(2)):null,
    day_change_pct:complete && previous ? Number((day/previous*100).toFixed(2)) : null,
    unpriced_count:unpriced, unmapped_count:unmapped,
    rows
  };
}
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const origin = request.headers.get("Origin") || "";
    if (origin && origin !== SITE_ORIGIN) return response({error:"Origin not allowed"},403,"null");
    if (request.method === "OPTIONS") return new Response(null,{status:204,headers:{
      "access-control-allow-origin":SITE_ORIGIN,"access-control-allow-methods":"GET,POST,OPTIONS",
      "access-control-allow-headers":"content-type,authorization","access-control-max-age":"86400","vary":"Origin"
    }});
    if (url.pathname === "/health" && request.method === "GET") return response({ok:true,service:"market-radar-groww-portfolio"});
    if (url.pathname === "/session" && request.method === "POST") {
      let body={}; try {body=await request.json();} catch {}
      if (!env.PORTFOLIO_ACCESS_CODE || !env.SESSION_SIGNING_SECRET) return response({error:"Worker secrets are not configured."},503);
      if (!safeEqual(String(body.passcode||""),env.PORTFOLIO_ACCESS_CODE)) return response({error:"Invalid passcode."},401);
      return response({token:await issueSession(env.SESSION_SIGNING_SECRET),expires_in:SESSION_SECONDS});
    }
    if (url.pathname === "/portfolio" && request.method === "GET") {
      const bearer=(request.headers.get("Authorization")||"").replace(/^Bearer\s+/i,"");
      if (!env.SESSION_SIGNING_SECRET || !await validSession(bearer,env.SESSION_SIGNING_SECRET)) return response({error:"Authentication required."},401);
      try { return response(await buildPortfolio(env)); }
      catch(e) { return response({error:String(e.message||e)},502); }
    }
    return response({error:"Not found"},404);
  }
};
