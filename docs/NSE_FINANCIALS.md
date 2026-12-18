# NSE annual financial statement fallback

The financial statement refresh keeps Yahoo Finance as its first provider and uses NSE Integrated Filing XBRL as a fallback when Yahoo returns no annual income statement for a symbol.

## Required GitHub secret

NSE's Integrated Filing JSON endpoint is protected by Akamai and is not an official key-based API. The fallback therefore accepts a browser session cookie through the repository Actions secret `NSE_COOKIE`.

1. Open [NSE India](https://www.nseindia.com/) in Chrome and wait for the page to load.
2. Open Developer Tools → Network, select a request to `nseindia.com`, and copy its request `Cookie` header.
3. In the repository, open Settings → Secrets and variables → Actions → New repository secret.
4. Name it `NSE_COOKIE` and paste the cookie value there. Never paste it into a commit, issue, or chat.
5. Run **Refresh NSE company financial statements** with `symbols=RELIANCE` and `force=true` to backfill Reliance.

NSE cookies are short-lived and may expire within hours. If NSE starts returning blocked/empty responses, refresh the secret with a new cookie. The refresh workflow records an explicit fallback error and does not create zero-valued statements.

## Data handling

- Only March 31 year-end XBRL filings are mapped into annual periods.
- Income and cash-flow values use the filing's year-to-date context; balance-sheet values use the year-end instant context.
- Missing XBRL facts remain absent. Reported zeroes remain zero.
- NSE values are stored in absolute INR (EPS in INR/share) with the original XBRL URL, filing basis, provider, and fetch timestamp.
- This is a secondary provider fallback; it does not alter the News, market-price, or company-search endpoints.
