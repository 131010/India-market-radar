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
7. Confirm the Worker Cron Trigger is listed as `*/5 * * * *` and inspect Worker logs.

The Worker has a `/health` endpoint. A manual POST to `/run` can test ingestion after secrets are configured.

### 3. Frontend connection

The existing site currently hydrates from `data.json` and polls it every five minutes. The new table is not yet wired into the visible news UI: that requires the Supabase project public anon/publishable key and a deliberate UI integration. The anon key is intended for browser use when RLS is correctly configured; never use the service-role key in the browser.

### 4. Feed permissions

The Worker is configurable through `RSS_FEEDS` in `cloudflare/wrangler.toml`. Before enabling a feed on a public product, verify that its terms allow automated access and public display of headline metadata and source links. Do not republish article bodies or full summaries without permission. Add NSE/BSE feed URLs only after verifying the exact official endpoints and permitted use.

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

Once the owner provides the Supabase anon/publishable key (not the service-role key), and confirms the migration and Worker deployment, wire `live_news_items` into the existing news UI using Supabase Realtime with a polling fallback. Do not ask the owner to disclose the service-role key in chat.
