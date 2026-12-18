"""NSE Integrated Filing XBRL ingestion.

The NSE listing endpoint is undocumented and browser-cookie protected. This
module establishes a browser-like session, bounds/retries HTTP requests,
parses official exchange XBRL attachments, and maps reported values into the
existing Supabase statement schema.
"""
from datetime import date, datetime, timezone


PROVIDER = "NSE Integrated Filing XBRL"
MAX_FILINGS_PER_SYMBOL = 4
# NSE's listing endpoint can be slower than the 12s limit previously used.
# Keep the connect timeout bounded while allowing a realistic response window.
REQUEST_TIMEOUT = (8, 18)
LISTING_RETRIES = 1
NSE_BASE = "https://www.nseindia.in"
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
    """Fetch NSE Integrated Filing XBRL through the current nseindia.in host.

    The pinned nse-xbrl 0.1.1 client hardcodes the legacy nseindia.com host.
    Use its stable FilingResult parser, but own the HTTP transport and current
    Integrated Filing endpoint here so host, headers, timeouts and diagnostics
    are explicit and testable.
    """
    import json
    import logging
    from urllib.parse import urljoin, urlparse

    import requests
    from nse_xbrl import FilingResult

    if not cookie:
        return [], "NSE_COOKIE is not configured; NSE source skipped"

    logger = logging.getLogger(__name__)
    # GitHub secrets can contain copied header line breaks. HTTP header values
    # cannot; normalize whitespace before constructing the request. Never log
    # the raw cookie or exception text because requests may echo header values.
    cookie = str(cookie).replace("\\r", "").replace("\\n", "").strip()
    if cookie.lower().startswith("cookie:"):
        cookie = cookie.split(":", 1)[1].strip()
    if not cookie or any(ch in cookie for ch in ("\\r", "\\n")):
        return [], "NSE_COOKIE is empty or contains invalid header characters"
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": NSE_BASE,
        "Referer": INTEGRATED_FILING_URL,
        "X-Requested-With": "XMLHttpRequest",
        "Cookie": cookie,
    })

    def request(method, url, *, params=None, timeout=(8, 18)):
        last_error = None
        for attempt in range(1, 3):
            try:
                response = session.request(
                    method, url, params=params, timeout=timeout, allow_redirects=True
                )
                logger.info(
                    "NSE %s: %s %s -> HTTP %s (%s)",
                    symbol, method, response.url.split("?")[0],
                    response.status_code, response.headers.get("Content-Type", "unknown")
                )
                response.raise_for_status()
                return response
            except requests.RequestException as exc:
                response = getattr(exc, "response", None)
                status = getattr(response, "status_code", None)
                if status in (401, 403):
                    raise RuntimeError(
                        f"NSE .in rejected the session with HTTP {status}; "
                        "refresh the NSE_COOKIE secret from a browser session on www.nseindia.in"
                    ) from exc
                last_error = exc
                # Do not include str(exc): InvalidHeader exceptions can embed
                # the complete Cookie header and leak the secret into Actions logs.
                logger.warning(
                    "NSE %s: request attempt %d/2 failed (%s; HTTP %s)",
                    symbol, attempt, type(exc).__name__, status or "no response"
                )
                if attempt < 2:
                    import time
                    time.sleep(1)
        raise last_error

    try:
        logger.info("NSE %s: starting .in session bootstrap", symbol)
        home = request("GET", f"{NSE_BASE}/", timeout=(8, 15))
        logger.info("NSE %s: NSE .in homepage established (HTTP %s)", symbol, home.status_code)

        page = request("GET", INTEGRATED_FILING_URL, timeout=(8, 18))
        logger.info("NSE %s: Integrated Filing page established (HTTP %s)", symbol, page.status_code)

        params = {
            "type": "Integrated Filing- Financials",
            "symbol": symbol,
            "index": "equities",
            "period_ended": "all",
            "page": 1,
            "size": 20,
        }
        listing_url = f"{NSE_BASE}/api/integrated-filing-results"
        listing_response = request("GET", listing_url, params=params, timeout=(8, 20))
        try:
            payload = listing_response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            preview = listing_response.text[:120].replace("\\n", " ")
            return [], f"NSE listing was not JSON (HTTP {listing_response.status_code}): {preview}"

        filings_meta = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(filings_meta, list):
            keys = sorted(payload.keys()) if isinstance(payload, dict) else [type(payload).__name__]
            return [], f"NSE listing response has no data array; response keys/types: {keys[:12]}"
        logger.info("NSE %s: listing returned %d filing records", symbol, len(filings_meta))

        parsed = []
        for number, item in enumerate(filings_meta[:MAX_FILINGS_PER_SYMBOL], 1):
            xbrl_url = item.get("xbrl") or item.get("xbrlFile") or item.get("attachmentFile")
            if not xbrl_url:
                logger.warning("NSE %s: filing %d has no XBRL URL; skipping", symbol, number)
                continue
            xbrl_url = urljoin(f"{NSE_BASE}/", xbrl_url)
            host = (urlparse(xbrl_url).hostname or "").lower()
            parsed_url = urlparse(xbrl_url)
            trusted_host = (
                host == "nseindia.com" or host.endswith(".nseindia.com")
                or host == "nseindia.in" or host.endswith(".nseindia.in")
            )
            if parsed_url.scheme != "https" or not trusted_host:
                logger.warning("NSE %s: rejected unexpected XBRL host %s", symbol, host)
                continue

            logger.info("NSE %s: downloading XBRL filing %d/%d from %s",
                        symbol, number, min(len(filings_meta), MAX_FILINGS_PER_SYMBOL), host)
            try:
                document = request("GET", xbrl_url, timeout=(8, 22))
                content_type = document.headers.get("Content-Type", "").lower()
                if "html" in content_type and "<html" in document.text[:500].lower():
                    logger.warning("NSE %s: filing %d returned an HTML challenge, not XBRL", symbol, number)
                    continue
                result = FilingResult.from_xbrl(
                    document.content.decode("utf-8-sig", errors="replace"),
                    symbol=symbol,
                    company_name=item.get("companyName") or company_name,
                    seq_id=str(item.get("seq_Id") or ""),
                    is_audited=str(item.get("audited") or "").lower() == "audited",
                    is_consolidated=str(item.get("consolidated") or "").lower() == "consolidated",
                    xbrl_url=xbrl_url,
                )
                parsed.append(result)
                logger.info(
                    "NSE %s: parsed filing %d; period_end=%s; consolidated=%s",
                    symbol, number, _iso_date(result.period_end), result.is_consolidated
                )
            except Exception as exc:
                logger.warning(
                    "NSE %s: filing %d download/parse failed: %s: %s",
                    symbol, number, type(exc).__name__, str(exc)[:180]
                )

        rows = filing_rows_from_filings(symbol, parsed)
        logger.info("NSE %s: parsed %d/%d filings into %d statement-period rows",
                    symbol, len(parsed), min(len(filings_meta), MAX_FILINGS_PER_SYMBOL), len(rows))
        if not filings_meta:
            return [], "NSE .in Integrated Filing API returned no financial filings for this symbol"
        if not parsed:
            return [], "NSE .in listing succeeded but no XBRL attachments could be downloaded and parsed"
        if not rows:
            return [], "NSE .in XBRL documents parsed but contained no mapped statement rows"
        return rows, None
    except Exception as exc:
        # Exception messages from requests can contain request headers.
        return [], f"NSE .in Integrated Filing failed: {type(exc).__name__} (details suppressed to protect credentials)"
    finally:
        session.close()
