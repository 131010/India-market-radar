# India Market Radar — live-data migration

## Current decision

The public site has a zero-monthly-budget requirement and asks for entire NSE/BSE coverage. There is no verified free licence in this repository for unrestricted real-time redistribution of the full exchange market. Therefore:

- Do not describe Yahoo Finance/yfinance values as exchange-live.
- Do not publish broker personal-use API data to the public site.
- Keep the current GitHub Pages frontend and Supabase project.
- Use official/permissioned announcement feeds and publisher RSS headline metadata only where their terms permit the intended public display.
- Treat market prices as delayed/indicative until a provider confirms exchange delay and public-display rights in writing.

## What this commit adds

- `cloudflare/news-ingest-worker.js`: configurable RSS/Atom ingestion, 5-minute cron, stable fingerprint deduplication, headline-only storage, and Supabase REST writes.
- `cloudflare/wrangler.toml`: Worker deployment configuration and the current project RSS sources.
- `supabase/migrations/20261206_live_news_items.sql`: public read-only headline table, indexed by publication time, with Realtime publication enabled.
- This is a first ingestion layer, not a promise of instant news. Cron polling is nominally every five minutes, and source publication/refresh latency varies.

## Required setup by repository owner

### 1. Apply the Supabase migration

In Supabase Dashboard → SQL Editor, run the complete file:
`supabase/migrations/20261206_live_news_items.sql`.

The table is public-read only. The Worker uses a server-side service-role key to insert. Never place the service-role key in the website, GitHub Pages, or a public repository.

### 2. Deploy the Cloudflare Worker

1. Create/sign in to a Cloudflare account.
2. From the repository root, install Wrangler locally: `npm install --save-dev wrangler`.
3. Authenticate: `npx wrangler login`.
4. Deploy: `npx wrangler deploy --config cloudflare/wrangler.toml`.
5. Add the Worker secret: `npx wrangler secret put SUPABASE_URL` (value: existing Supabase project URL).
6. Add the Worker secret: `npx wrangler secret put SUPABASE_SERVICE_ROLE_KEY` (value from Supabase project API keys; never send it in chat).
7. Configure approved feed sources as a JSON array using `npx wrangler secret put RSS_FEEDS` (for example, `[{"name":"Approved source","url":"https://example.com/feed.xml"}]`). The repository intentionally defaults to an empty feed list until public-display permissions are checked.
8. Add a strong manual-trigger secret with `npx wrangler secret put WORKER_ADMIN_TOKEN`.
9. Confirm the Worker Cron Trigger is listed as `*/5 * * * *` and inspect Worker logs.
10. Test `https://YOUR-WORKER.workers.dev/health` in a browser.
11. Test ingestion with `curl -X POST -H "Authorization: Bearer YOUR_WORKER_ADMIN_TOKEN" https://YOUR-WORKER.workers.dev/run` (keep the admin token private).

The Worker exposes `/news` as a read-only, limited JSON endpoint. It exposes `/run` only when the `WORKER_ADMIN_TOKEN` is configured and supplied.

### 3. Frontend connection

The homepage now includes a Latest market news panel and polls the Worker `/news` endpoint once per minute. After deploying the Worker, edit `const LIVE_NEWS_API = "";` in `index.html` to the full Worker URL ending in `/news`, commit the change, and allow GitHub Pages to redeploy. No Supabase anon key is needed in the browser: the Worker reads the limited headline fields server-side. Never expose the service-role key in the website.

### 4. Feed permissions

The Worker is configurable through `RSS_FEEDS` in `cloudflare/wrangler.toml`. Before enabling a feed on a public product, verify that its terms allow automated access and public display of headline metadata and source links. The existing scraper's RSS sources (Economic Times, Moneycontrol, Zerodha Pulse, Business Standard and Mint) are candidates to review, not pre-approved feeds. Do not republish article bodies or full summaries without permission. Add NSE/BSE feed URLs only after verifying the exact official endpoints and permitted use.

## Market prices: what remains blocked

The repository's existing `scripts/yahoo_intraday.py` collects experimental 15-minute Yahoo candles for tracked symbols only, into Supabase. Its own documentation says this is unofficial, not a verified delay, not public display data, and not full-universe coverage. Do not treat it as a live market feed.

For public live NSE/BSE prices across the entire market, the owner must obtain a written quote/licence from a provider (e.g. TrueData or an exchange-authorised distributor) explicitly covering:
- NSE and BSE cash equities, and whether F&O/indices are included;
- public display to anonymous visitors;
- redistribution/broadcast rights;
- user/concurrent-connection limits;
- permitted latency and retention/history;
- any exchange approval, attribution, and per-user fees.

Until that licence exists, the public site must label prices accurately as delayed, indicative, or end-of-day and must not claim Groww-equivalent live prices.

## Next implementation step

After the owner applies the SQL migration, deploys the Worker, configures its secrets, and supplies the deployed Worker URL (not any secret), set `LIVE_NEWS_API` in `index.html` and verify that headlines render. Do not ask the owner to disclose the service-role key or Worker admin token in chat.
