# Intraday prices — implementation notes

## Current state

- News and radar refresh: GitHub Actions every 90 minutes (UTC cron).
- Existing daily history: retained in `price_bars`; no change to signal outcome calculations.
- Intraday storage: migration in `supabase/migrations/20261129_intraday_price_bars.sql`.
- Intraday collection and public display: intentionally not enabled until a provider confirms public website redistribution rights.

## Why the intraday feed is gated

The website is public. A free personal broker API key or Yahoo Finance data must not be assumed to permit public redistribution. Obtain written permission or a data agreement that explicitly covers:
- NSE cash-equity and Nifty/index instruments required by the site;
- 15-minute delayed data;
- one-minute snapshot/candle frequency;
- public website display and caching;
- retention in Supabase and historical use.

NSE's published 15-minute delayed-data product is generated every minute, but its tariff and data-sharing terms apply. The website must not call its existing Yahoo daily prices "15-minute delayed".

## Intended runtime once a permitted source is available

1. A separate external scheduler invokes the intraday collector every minute during NSE market hours (09:15–15:30 Asia/Kolkata, trading days).
2. The collector requests the permitted feed, validates source timestamps and the required delay, and upserts one-minute bars into `intraday_price_bars`.
3. A public JSON export exposes only fields permitted by the data agreement and includes `source_published_at`, `retrieved_at`, `delay_minutes`, and provider attribution.
4. The website labels the data as 15-minute delayed and shows the source timestamp. It warns when the feed is stale.
5. Daily `price_bars` remains the source for long-horizon signal outcomes unless a separately validated methodology is introduced.

## Scheduler limitation

GitHub Actions scheduled workflows have a minimum interval of five minutes and are best-effort; they cannot provide a dependable one-minute schedule. Use a dedicated scheduler only after the provider and credentials are confirmed.
