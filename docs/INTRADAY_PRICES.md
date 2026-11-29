# Yahoo Finance intraday collection (experimental)

## What is enabled

- Separate GitHub Actions workflow: `.github/workflows/yahoo-intraday.yml`.
- Scheduled every five minutes in the UTC hours covering the NSE session on weekdays; the Python collector independently checks 09:15–15:35 Asia/Kolkata.
- Requests Yahoo Finance 15-minute OHLCV candles for the symbols currently in `data.json` plus Nifty 50 (`^NSEI`).
- Upserts into Supabase `intraday_price_bars` using provider `yahoo_finance_unofficial`.
- Existing 90-minute news/radar workflow and daily price history/outcome calculations are unchanged.
- No intraday bars are exported to the public website by this integration.

## Important limitations

- This uses the unofficial `yfinance` package and Yahoo's undocumented Finance endpoints. It is experimental and can be rate-limited, changed, or unavailable.
- Yahoo's 15-minute candle interval is **not proof of a 15-minute exchange-data delay**. The collector stores `delay_minutes = 0` only as an explicit unknown/unverified sentinel; it does not mean real-time or zero-delay.
- Yahoo's published help says data displayed on Yahoo Finance must not be redistributed. The yfinance project says it is unaffiliated with Yahoo and that the API is intended for personal use. Do not republish these bars or build a public chart/data feed from them without the necessary permission.
- Intraday history is limited by Yahoo; yfinance documents a maximum 60-day lookback for 15-minute data. This collector requests only the current day's bars.
- GitHub Actions is best-effort and this schedule does not guarantee a run every five minutes. It cannot provide a dependable one-minute feed.
- The collector follows the tracked symbols in the latest `data.json`; the full 2,420-stock universe is not polled every run.

## Table fields

Bars use 900-second intervals. `source_published_at` is Yahoo's candle timestamp, `retrieved_at` is collection time, and `delay_minutes=0` means the exchange-delay value is unknown/unverified. Daily `price_bars` remains the input for historical signal outcomes.
