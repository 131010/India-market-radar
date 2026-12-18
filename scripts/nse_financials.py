"""NSE Integrated Filing XBRL ingestion.

The NSE listing endpoint is undocumented and browser-cookie protected. This
module bounds requests, parses the official exchange XBRL attachments through
nse-xbrl, and maps reported values into the existing Supabase statement schema.
"""
from datetime import date, datetime, timezone


PROVIDER = "NSE Integrated Filing XBRL"
MAX_FILINGS_PER_SYMBOL = 8
REQUEST_TIMEOUT = (6, 12)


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

        # Quarter-only income statement facts.
        q_income = _values(filing, "q_")
        row = _row(symbol, filing, "income", "quarterly", period_end, q_income, fetched_at)
        if row:
            output.append(row)

        # Full-year income statement is the YTD context at 31 March.
        if annual:
            annual_income = _values(filing, "ytd_")
            row = _row(symbol, filing, "income", "annual", ytd_end, annual_income, fetched_at)
            if row:
                output.append(row)

        # Balance sheet facts are point-in-time; retain quarterly and annual dates.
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

        # Cash-flow facts are cumulative YTD. Difference successive filings
        # within the same fiscal year to obtain the quarter's movement.
        cf_ytd = _values(filing, "cf_")
        if cf_ytd and ytd_end:
            fy_key = (basis, ytd_start or ytd_end[:4])
            prior = previous_cashflow.get(fy_key, {})
            q_cf = {}
            for key, value in cf_ytd.items():
                q_cf[key] = value - prior[key] if key in prior else value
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
    """Fetch a bounded set of recent NSE Integrated Filing XBRL documents.

    The third-party client defaults to 25s listing retries and 60s archive
    downloads. Clamp all HTTP calls and disable its multi-retry listing loop so
    a single company cannot stall a batch for several minutes.
    """
    if not cookie:
        return [], "NSE_COOKIE is not configured; NSE source skipped"

    try:
        from nse_xbrl import NSEClient

        client = NSEClient(cookie_string=cookie)
        original_get = client.session.get

        def bounded_get(url, *args, **kwargs):
            kwargs["timeout"] = REQUEST_TIMEOUT
            return original_get(url, *args, **kwargs)

        client.session.get = bounded_get
        original_low_get = client._get

        def one_attempt(endpoint, params=None, referer_path="/", retries=0):
            return original_low_get(endpoint, params=params, referer_path=referer_path, retries=0)

        client._get = one_attempt
        filings = client.fetch_financials(
            symbol, company_name, max_filings=MAX_FILINGS_PER_SYMBOL
        )
        return filing_rows_from_filings(symbol, filings), None if filings else "NSE returned no parseable Integrated Filing XBRL documents"
    except Exception as exc:
        return [], f"NSE XBRL failed: {type(exc).__name__}: {str(exc)[:220]}"
