"""NSE Integrated Filing XBRL fallback for annual company statements.

NSE's public filing endpoint is undocumented and protected by Akamai. A
short-lived browser cookie must be supplied as the NSE_COOKIE GitHub secret.
No figures are inferred: only reported XBRL facts are stored.
"""
from datetime import date, datetime, timezone


PROVIDER = "NSE Integrated Filing XBRL"


def _iso_date(value):
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except (TypeError, ValueError):
        return None


def annual_rows_from_filings(symbol, filings, fetched_at=None):
    """Convert March year-end XBRL filings into the existing statement schema."""
    fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    output = []
    mappings = (
        ("income", "ytd_", "ytd_end"),
        ("balance_sheet", "bs_", "bs_date"),
        ("cash_flow", "cf_", "ytd_end"),
    )
    for filing in filings:
        period_end = _iso_date(
            getattr(filing, "ytd_end", None) or getattr(filing, "period_end", None)
        )
        if not period_end or period_end[5:] != "03-31":
            continue
        source_url = getattr(filing, "xbrl_url", None) or None
        basis = "nse_consolidated" if getattr(filing, "is_consolidated", False) else "nse_standalone"
        for statement, prefix, date_field in mappings:
            if date_field == "bs_date":
                statement_end = _iso_date(getattr(filing, date_field, None))
                if statement_end != period_end:
                    continue
            values = {}
            for name in dir(filing):
                if name.startswith(prefix) and not name.startswith("__"):
                    value = getattr(filing, name, None)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        values[name[len(prefix):]] = float(value)
            if not values:
                continue
            output.append({
                "symbol": symbol,
                "statement": statement,
                "period_type": "annual",
                "basis": basis,
                "period_end": period_end,
                "currency": "INR",
                "unit": "absolute INR from NSE XBRL; EPS in INR/share",
                "data": values,
                "provider": PROVIDER,
                "source_url": source_url,
                "fetched_at": fetched_at,
            })
    return output


def fetch_nse_annual_statements(symbol, company_name, cookie):
    """Fetch up to 50 latest filings; returns (rows, error)."""
    if not cookie:
        return [], "NSE_COOKIE is not configured; NSE fallback skipped"
    try:
        from nse_xbrl import NSEClient
        client = NSEClient(cookie_string=cookie)
        filings = client.fetch_financials(symbol, company_name, max_filings=50)
        return annual_rows_from_filings(symbol, filings), None
    except Exception as exc:
        return [], f"NSE XBRL fallback failed: {type(exc).__name__}: {str(exc)[:220]}"
