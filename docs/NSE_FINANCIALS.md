# NSE company financial statement coverage

The refresh runs over every active NSE issuer in the Supabase security master, in resumable batches. NSE Integrated Filing XBRL is preferred. Yahoo Finance is queried independently for any of the six statement/frequency categories that NSE did not return (annual and quarterly income, balance sheet, and cash flow). A partial NSE response therefore cannot suppress Yahoo coverage for the other statement types.

## Required GitHub secret

NSE's Integrated Filing JSON endpoint is protected by Akamai and is not an official key-based API. The fallback therefore accepts a browser session cookie through the repository Actions secret `NSE_COOKIE`.

1. Open [NSE India](https://www.nseindia.com/) in Chrome and wait for the page to load.
2. Open Developer Tools → Network, select a request to `nseindia.com`, and copy its request `Cookie` header.
3. In the repository, open Settings → Secrets and variables → Actions → New repository secret.
4. Name it `NSE_COOKIE` and paste the cookie value there. Never paste it into a commit, issue, or chat.
5. Run **Refresh NSE company financial statements** with `backfill=true` to process the complete active NSE universe in chained batches; leave `symbols` empty. Targeted `symbols` runs are only for diagnostics, not the full-universe backfill.

NSE cookies are short-lived and may expire within hours. If NSE starts returning blocked/empty responses, refresh the secret with a new cookie. The refresh workflow records an explicit fallback error and does not create zero-valued statements.

## Data handling

- Up to 20 recent Integrated Filing records are inspected per issuer in each refresh; filings include separate standalone/consolidated submissions and revisions.
- Only March 31 year-end XBRL filings are mapped into annual periods.
- Income and cash-flow values use the filing's year-to-date context; balance-sheet values use the year-end instant context.
- Missing XBRL facts remain absent. Reported zeroes remain zero.
- NSE values are stored in absolute INR (EPS in INR/share) with the original XBRL URL, filing basis, provider, and fetch timestamp.
- NSE XBRL remains the preferred source; Yahoo is a category-level fallback, not an all-or-nothing fallback.
- Refresh state is stored per NSE symbol, with success, partial, no-data and error outcomes. No missing values are fabricated.
- This pipeline does not alter the News, market-price, or company-search endpoints.
