# Private Groww portfolio Worker

This Worker is a separate service from the Market Radar news-ingestion Worker. It is not deployed by GitHub Pages and contains no credentials.

## Required Cloudflare Worker secrets

Set these using the Cloudflare dashboard or `wrangler secret put`:

- `GROWW_API_KEY`: Groww API key
- `GROWW_API_SECRET`: Groww API secret
- `PORTFOLIO_ACCESS_CODE`: a new, long random passcode used only to unlock the private widget
- `SESSION_SIGNING_SECRET`: a separate random signing secret (32+ random bytes)

Do not put any of these values in GitHub, source files, chat, or browser JavaScript.

## Deploy

Create a separate Worker named `market-radar-groww-portfolio` using this folder's Wrangler configuration (`wrangler.toml`). For Cloudflare Workers Builds connected to this repository, set **Root directory** to `workers/groww-portfolio`, leave **Build command** blank, and set **Deploy command** to `npx wrangler deploy`. This prevents the repository-root `wrangler.toml` (which belongs to `india-market-radar`) from being used. After the first successful deployment, add the four secrets above in this Worker’s Settings → Variables and Secrets. Configure a Cloudflare rate-limit rule before enabling browser access: match URI path `/session` and method `POST`, then limit to 5 requests per 60 seconds per IP (block or managed challenge after the threshold). The Worker must remain separate from the existing news Worker.

Health check: `GET /health`

## Authentication

The Dashboard will ask for the private portfolio passcode. The Worker exchanges it for an 8-hour signed session token. The Groww key, secret and Groww access token are never returned to the browser. The session token is held only for the browser session.

## Data and limitations

- Holdings: Groww `GET /v1/holdings/user` (Free plan).
- Invested value: quantity × average price.
- Latest value and day change: Market Radar's public NSE bhavcopy data, matched by ISIN to the NSE symbol.
- Prices are official end-of-day closes, not live intraday quotes. The widget must display the source date.
- Mutual funds are intentionally out of scope.
- Groww access tokens expire daily at 6:00 AM IST. The token checksum timestamp is Unix time in seconds. The Worker requests a token when its edge cache misses. If Groww requires a fresh manual approval in its console, the endpoint reports that authentication error; no unattended-approval assumption is made.
- NSE symbol mapping uses the `ISIN NUMBER` and `SYMBOL` columns in `universe.csv`; the parser supports quoted company names containing commas.
- Market prices come from `market.breadth.stocks` in `data.json` (`symbol`, `price`, `previous_close`, `as_of`). Missing prices produce a partial response and suppress overall current value/return rather than presenting an incomplete total.

## Routes

- `GET /health` — non-sensitive health check.
- `POST /session` with JSON `{"passcode":"..."}` — exchange passcode for short-lived session.
- `GET /portfolio` with `Authorization: Bearer <session-token>` — private portfolio summary.

Allowed browser origin is restricted to `https://131010.github.io`.
