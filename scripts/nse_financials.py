"""NSE Integrated Filing XBRL ingestion.

The NSE listing endpoint is undocumented and browser-cookie protected. This
module establishes a browser-like session, bounds/retries HTTP requests,
parses official exchange XBRL attachments, and maps reported values into the
existing Supabase statement schema.
"""
from datetime import date, datetime, timezone


PROVIDER = "NSE Integrated Filing XBRL"
MAX_FILINGS_PER_SYMBOL = 8
# NSE's listing endpoint can be slower than the 12s limit previously used.
# Keep the connect timeout bounded while allowing a realistic response window.
REQUEST_TIMEOUT = (10, 30)
LISTING_RETRIES = 1
NSE_BASE = "https://www.nseindia.com"
INTEGRATED_FILING_URL = (
    "https://www.nseindia.com/companies-listing/corporate-integrated-filing"
)


def _iso_date(value):
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except (TypeError, ValueError):
        return None


def _values(filing, prefix):
    values = {}
    for name in dir(filing):
        if name.startswith(prefix) and not name.startswith("__"):
            value = getattr(filing, name, None)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                values[name[len(prefix):]] = float(value)
    return values


def _row(symbol, filing, statement, period_type, period_end, values, fetched_at):
    if not values or not period_end:
        return None
    basis = "nse_consolidated" if getattr(filing, "is_consolidated", False) else "nse_standalone"
    return {
        "symbol": symbol,
        "statement": statement,
        "period_type": period_type,
        "basis": basis,
        "period_end": period_end,
        "currency": "INR",
        "unit": "absolute INR from NSE XBRL; EPS in INR/share",
        "data": values,
        "provider": PROVIDER,
        "source_url": getattr(filing, "xbrl_url", None) or None,
        "fetched_at": fetched_at,
    }


def filing_rows_from_filings(symbol, filings, fetched_at=None):
    """Map XBRL filings to quarterly statements and March year-end statements.

    Income statement q_* values are quarter-only. Cash-flow cf_* values are
    year-to-date, so quarterly values are derived as the difference from the
    preceding cumulative filing in the same fiscal year. Annual values use
    the March year-end YTD filing. Missing facts remain missing.
    """
    fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    output = []
    previous_cashflow = {}

    ordered = sorted(
        filings,
        key=lambda f: (_iso_date(getattr(f, "ytd_end", None) or getattr(f, "period_end", None)) or "")
    )
    for filing in ordered:
        period_end = _iso_date(getattr(filing, "period_end", None))
        ytd_end = _iso_date(getattr(filing, "ytd_end", None) or getattr(filing, "period_end", None))
        ytd_start = _iso_date(getattr(filing, "ytd_start", None))
        annual = bool(ytd_end and ytd_end[5:] == "03-31")
        basis = "nse_consolidated" if getattr(filing, "is_consolidated", False) else "nse_standalone"

        q_income = _values(filing, "q_")
        row = _row(symbol, filing, "income", "quarterly", period_end, q_income, fetched_at)
        if row:
            output.append(row)

        if annual:
            annual_income = _values(filing, "ytd_")
            row = _row(symbol, filing, "income", "annual", ytd_end, annual_income, fetched_at)
            if row:
                output.append(row)

        bs_date = _iso_date(getattr(filing, "bs_date", None))
        bs_values = _values(filing, "bs_")
        if bs_date:
            row = _row(symbol, filing, "balance_sheet", "quarterly", bs_date, bs_values, fetched_at)
            if row:
                output.append(row)
            if bs_date[5:] == "03-31":
                row = _row(symbol, filing, "balance_sheet", "annual", bs_date, bs_values, fetched_at)
                if row:
                    output.append(row)

        cf_ytd = _values(filing, "cf_")
        if cf_ytd and ytd_end:
            fy_key = (basis, ytd_start or ytd_end[:4])
            prior = previous_cashflow.get(fy_key, {})
            q_cf = {
                key: value - prior[key] if key in prior else value
                for key, value in cf_ytd.items()
            }
            row = _row(symbol, filing, "cash_flow", "quarterly", period_end or ytd_end, q_cf, fetched_at)
            if row:
                output.append(row)
            previous_cashflow[fy_key] = cf_ytd
            if annual:
                row = _row(symbol, filing, "cash_flow", "annual", ytd_end, cf_ytd, fetched_at)
                if row:
                    output.append(row)

    return output


# Kept as a compatibility alias for existing callers/tests.
annual_rows_from_filings = filing_rows_from_filings


def fetch_nse_annual_statements(symbol, company_name, cookie):
    """Fetch recent NSE Integrated Filing XBRL documents with a seeded session.

    NSE's public listing endpoint is undocumented and Akamai-protected. Seed a
    session using the public site and the Integrated Filing page before calling
    the listing endpoint. Retry one transient listing failure, but keep every
    HTTP operation bounded so a company cannot stall a batch indefinitely.
    """
    if not cookie:
        return [], "NSE_COOKIE is not configured; NSE source skipped"

    try:
        import logging
        from nse_xbrl import NSEClient

        logger = logging.getLogger(__name__)
        client = NSEClient(cookie_string=cookie)
        original_get = client.session.get

        def bounded_get(url, *args, **kwargs):
            kwargs["timeout"] = REQUEST_TIMEOUT
            return original_get(url, *args, **kwargs)

        client.session.get = bounded_get
        client.session.headers.update({
            "accept": "application/json, text/javascript, */*; q=0.01",
            "origin": NSE_BASE,
            "referer": INTEGRATED_FILING_URL,
            "x-requested-with": "XMLHttpRequest",
        })

        # Seed non-Akamai cookies and establish the same page context used by
        # the NSE website before requesting its JSON endpoint.
        logger.info("NSE %s: seeding browser-like session (%d cookie names)", symbol, len(client.session.cookies))
        client._seed_session()
        client.session.headers["referer"] = f"{NSE_BASE}/"
        page_response = client.session.get(INTEGRATED_FILING_URL)
        page_response.raise_for_status()
        client.session.headers["referer"] = INTEGRATED_FILING_URL
        logger.info("NSE %s: Integrated Filing page session established (HTTP %s)", symbol, page_response.status_code)

        original_low_get = client._get

        def bounded_listing_get(endpoint, params=None, referer_path="/", retries=LISTING_RETRIES):
            return original_low_get(
                endpoint, params=params, referer_path=referer_path,
                retries=LISTING_RETRIES,
            )

        client._get = bounded_listing_get
        filings = client.fetch_financials(
            symbol, company_name, max_filings=MAX_FILINGS_PER_SYMBOL
        )
        rows = filing_rows_from_filings(symbol, filings)
        logger.info("NSE %s: parsed %d filings into %d statement-period rows", symbol, len(filings), len(rows))
        if not filings:
            return [], "NSE returned no parseable Integrated Filing XBRL documents; check session/API response logs"
        if not rows:
            return [], "NSE filings were retrieved but contained no mapped statement rows"
        return rows, None
    except Exception as exc:
        return [], f"NSE XBRL failed: {type(exc).__name__}: {str(exc)[:220]}"
