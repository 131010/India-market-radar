# Market data: sources, delay classes and limits

Every dataset below has a row in `public.data_freshness` (`provider`, `delay_class`, `status`, `last_success_at`,
`last_data_at`, `notes`). A failed or empty run never updates `last_success_at`, so stale data cannot look fresh.

| Dataset | Provider | Delay class | Coverage | Adjusted for splits/bonus? |
|---|---|---|---|---|
| `security_master` | NSE `EQUITY_L.csv` (fallback: repo `universe.csv`) | reference | ~2,430 NSE equities: symbol, ISIN, name, series, listing date, face value, lot | n/a |
| `eod_prices_nse` | NSE bhavcopy (`price_bars`, provider `nse_bhavcopy`) | **end of day** | every NSE equity, one file per trading day | **No** (raw prices) |
| `intraday_15m` | Yahoo Finance via yfinance (`intraday_price_bars`, provider `yahoo_finance_unofficial`) | **delayed** | radar stocks + Nifty 500 | n/a |
| Yahoo daily history | Yahoo (`price_bars`, provider `yahoo_finance`) | end of day | stocks that appear in the radar | Yes (`adjusted_close`) |

Nothing here is real-time. Yahoo intraday bars are typically about 15 minutes behind the exchange, but Yahoo gives no verified
delay, so `delay_minutes = 0` means **unknown**, never "no delay".

## Workflows
- **Collect NSE end-of-day prices** (`market-data-eod.yml`): refreshes the security master, then loads the last N days.
  Weekdays 18:00 IST. Manual run options: `days` (use 120+ to backfill), `dry_run` (fetch and validate only, writes nothing).
  Days already loaded are skipped, so a missed run repairs itself.
- **Collect Yahoo intraday prices** (`yahoo-intraday.yml`): every 15 minutes in market hours, 09:15 to 16:00 IST.
  Each run fetches the whole day's bars, so a missed run is repaired by the next one.

## First run: do a dry run
The end-of-day parser accepts NSE's current (UDiFF) and legacy bhavcopy layouts and validates every row, but it was tested on
synthetic files. Run **Collect NSE end-of-day prices** once with `dry_run` ticked and read the run summary: it shows which
format NSE served, row counts, invalid rows, and sample rows. If NSE changes the layout the run fails loudly with the headers it saw.

## Limits and decisions
- **Corporate actions:** bhavcopy prices are unadjusted. Do not compute multi-year returns from `nse_bhavcopy` across a split or
  bonus. A corporate-actions source is not connected yet; until then adjusted history exists only for Yahoo-tracked stocks.
- **BSE:** `stocks.bse_code` is empty. No reachable BSE source has been verified.
- **Market cap** is not stored (needs shares outstanding, which no connected source provides reliably).
- **Free tier:** intraday bars older than `INTRADAY_RETENTION_DAYS` (default 30; 0 disables) are deleted. Collection for the radar
  stocks only: set `INTRADAY_UNIVERSE=tracked`. Daily bars grow by about 2,000 rows per trading day (about 0.5M rows a year).
