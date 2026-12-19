"""Refresh statements for every active NSE issuer using complementary sources.

NSE XBRL is preferred. Yahoo fills statement/period categories absent from NSE;
a partial NSE response must not suppress otherwise available Yahoo statements.
Empty responses never become zeroes.
"""
import argparse
import os
import signal
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mdlib  # noqa: E402
from nse_financials import fetch_nse_annual_statements  # noqa: E402
from financial_normalization import normalize_statement_row, SCHEMA_VERSION  # noqa: E402

STATEMENTS = (
    ("income", "annual", "income_stmt"),
    ("income", "quarterly", "quarterly_income_stmt"),
    ("balance_sheet", "annual", "balance_sheet"),
    ("balance_sheet", "quarterly", "quarterly_balance_sheet"),
    ("cash_flow", "annual", "cashflow"),
    ("cash_flow", "quarterly", "quarterly_cashflow"),
)
PROVIDER = "Yahoo Finance via yfinance"
PAGE_SIZE = 500
YAHOO_REQUEST_TIMEOUT_SECONDS = 25
NSE_REQUEST_TIMEOUT_SECONDS = 150


@contextmanager
def request_deadline(seconds):
    """Interrupt a blocked provider request on the GitHub Actions Linux runner."""
    previous = signal.getsignal(signal.SIGALRM)
    def timeout_handler(_signum, _frame):
        raise TimeoutError(f"provider request exceeded {seconds}s timeout")
    signal.signal(signal.SIGALRM, timeout_handler)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def clean_value(value):
    try:
        if pd.isna(value):
            return None
        number = float(value)
        if not pd.notna(number):
            return None
        return number
    except (TypeError, ValueError):
        return None


def statement_rows(symbol, frame, statement, period_type, fetched_at):
    if frame is None or getattr(frame, "empty", True):
        return []
    rows = []
    for period in frame.columns:
        stamp = pd.to_datetime(period, errors="coerce")
        if pd.isna(stamp):
            continue
        values = {}
        for metric, value in frame[period].items():
            cleaned = clean_value(value)
            if cleaned is not None:
                values[str(metric)] = cleaned
        if not values:
            continue
        rows.append({
            "symbol": symbol,
            "statement": statement,
            "period_type": period_type,
            "basis": "provider_default",
            "period_end": stamp.date().isoformat(),
            "currency": "INR",
            "unit": "provider_native",
            "data": values,
            "provider": PROVIDER,
            "source_url": f"https://finance.yahoo.com/quote/{symbol}.NS/financials/",
            "fetched_at": fetched_at,
        })
    return rows


def missing_statement_fallback(primary_rows, fallback_rows):
    """Keep NSE rows authoritative and add Yahoo rows only for missing categories.

    Coverage is assessed independently for income, balance sheet and cash flow,
    each at annual and quarterly frequency. This avoids the old all-or-nothing
    fallback, where one NSE row prevented every other statement from being tried.
    """
    covered = {(row["statement"], row["period_type"]) for row in primary_rows}
    return list(primary_rows) + [
        row for row in fallback_rows
        if (row["statement"], row["period_type"]) not in covered
    ]


def fetch_symbol(symbol):
    ticker = yf.Ticker(symbol + ".NS")
    fetched_at = datetime.now(timezone.utc).isoformat()
    output = []
    errors = []
    for statement, period_type, attribute in STATEMENTS:
        print(f"  {symbol}: fetching {attribute} (timeout {YAHOO_REQUEST_TIMEOUT_SECONDS}s)", flush=True)
        try:
            with request_deadline(YAHOO_REQUEST_TIMEOUT_SECONDS):
                frame = getattr(ticker, attribute)
            rows = statement_rows(symbol, frame, statement, period_type, fetched_at)
            output.extend(rows)
            print(f"  {symbol}: {attribute} returned {len(rows)} periods", flush=True)
        except Exception as exc:  # provider failures/timeouts are isolated per statement
            errors.append(f"{attribute}: {type(exc).__name__}: {str(exc)[:180]}")
            print(f"  {symbol}: {attribute} skipped: {type(exc).__name__}: {str(exc)[:120]}", flush=True)
    return output, errors


def main():
    import logging
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="maximum active NSE symbols; 0 means all")
    parser.add_argument("--refresh-hours", type=float, default=20, help="skip symbols successfully refreshed more recently")
    parser.add_argument("--force", action="store_true", help="ignore refresh age and refetch selected symbols")
    parser.add_argument("--symbols", help="comma-separated NSE symbols for a targeted test")
    parser.add_argument("--sleep", type=float, default=0.2)
    args = parser.parse_args()

    client = mdlib.supabase_client()
    if args.symbols:
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        stocks = client.table("stocks").select("symbol,company_name").in_("symbol", symbols).execute().data or []
    else:
        stocks = []
        start = 0
        while True:
            page = client.table("stocks").select("symbol,company_name").eq("exchange", "NSE").eq("active", True).order("symbol").range(start, start + PAGE_SIZE - 1).execute().data or []
            stocks.extend(page)
            if len(page) < PAGE_SIZE:
                break
            start += PAGE_SIZE

    state_rows = []
    state_start = 0
    while True:
        page = client.table("company_financial_refresh_state").select("symbol,last_success_at,last_attempt_at").range(state_start, state_start + PAGE_SIZE - 1).execute().data or []
        state_rows.extend(page)
        if len(page) < PAGE_SIZE:
            break
        state_start += PAGE_SIZE
    state_by_symbol = {r["symbol"]: r for r in state_rows}
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max(0, args.refresh_hours))
    selected = []
    for stock in stocks:
        state = state_by_symbol.get(stock["symbol"], {})
        stamp = state.get("last_attempt_at")
        fresh = False
        if stamp and not args.force:
            try:
                fresh = datetime.fromisoformat(stamp.replace("Z", "+00:00")) > cutoff
            except ValueError:
                pass
        if not fresh:
            selected.append(stock)
    # Process the entire active NSE universe fairly: never-attempted issuers
    # first, then the oldest attempts. No company-specific allowlist or priority.
    selected.sort(key=lambda stock: (
        state_by_symbol.get(stock["symbol"], {}).get("last_attempt_at") is not None,
        state_by_symbol.get(stock["symbol"], {}).get("last_attempt_at") or "",
        stock["symbol"],
    ))
    if args.limit > 0:
        selected = selected[:args.limit]

    print(f"Active NSE symbols: {len(stocks)}; selected for refresh: {len(selected)}")
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output_file:
            output_file.write(f"batch_selected={len(selected)}\n")
    run_id = mdlib.start_run(client, "company_financials")
    total_written = 0
    successes = 0
    failures = 0
    try:
        for index, stock in enumerate(selected, 1):
            symbol = stock["symbol"]
            attempted = datetime.now(timezone.utc).isoformat()
            try:
                print(f"[{index}/{len(selected)}] Starting {symbol}", flush=True)
                rows = []
                errors = []
                print(f"  {symbol}: fetching NSE Integrated Filing XBRL first (up to {NSE_REQUEST_TIMEOUT_SECONDS}s)", flush=True)
                try:
                    with request_deadline(NSE_REQUEST_TIMEOUT_SECONDS):
                        nse_rows, nse_error = fetch_nse_annual_statements(
                            symbol, stock.get("company_name") or symbol, os.environ.get("NSE_COOKIE", "")
                        )
                    rows.extend(nse_rows)
                    if nse_error:
                        errors.append(nse_error)
                    print(f"  {symbol}: NSE XBRL returned {len(nse_rows)} statement-period rows", flush=True)
                except Exception as exc:
                    errors.append(f"NSE XBRL: {type(exc).__name__}: {str(exc)[:180]}")
                    print(f"  {symbol}: NSE XBRL skipped: {type(exc).__name__}: {str(exc)[:120]}", flush=True)

                # Fill each missing statement/frequency category independently.
                # An NSE income row must not prevent Yahoo from supplying an
                # absent balance sheet, cash flow, or annual/quarterly category.
                covered = {(row["statement"], row["period_type"]) for row in rows}
                missing = {(statement, period_type) for statement, period_type, _ in STATEMENTS} - covered
                if missing:
                    print(f"  {symbol}: NSE coverage {len(covered)}/6 categories; Yahoo checking missing categories", flush=True)
                    yahoo_rows, yahoo_errors = fetch_symbol(symbol)
                    fallback_rows = [
                        row for row in yahoo_rows
                        if (row["statement"], row["period_type"]) in missing
                    ]
                    rows = missing_statement_fallback(rows, fallback_rows)
                    errors.extend(yahoo_errors)
                    print(f"  {symbol}: Yahoo supplied {len(fallback_rows)} rows for missing categories", flush=True)
                else:
                    print(f"  {symbol}: NSE supplied all six statement/frequency categories; Yahoo not needed", flush=True)
                # Add canonical classifications without modifying raw provider values.
                for row in rows:
                    row['normalized_data'] = normalize_statement_row(row)
                    row['normalization_version'] = SCHEMA_VERSION
                written = 0
                for offset in range(0, len(rows), 100):
                    batch = rows[offset:offset + 100]
                    result = client.table("company_financial_statements").upsert(
                        batch, on_conflict="symbol,statement,period_type,basis,period_end"
                    ).execute()
                    written += len(result.data or batch)
                status = (
                    "success" if written and not errors else
                    "partial" if written else
                    "error" if errors else
                    "no_data"
                )
                error_text = "; ".join(errors)[:1000] if errors else None
                state_update = {
                    "symbol": symbol,
                    "last_attempt_at": attempted,
                    "provider": ", ".join(sorted({row.get("provider", PROVIDER) for row in rows})) or PROVIDER,
                    "status": status,
                    "statements_written": written,
                    "error": error_text,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                # Keep the last known successful timestamp when a later retry
                # returns no data; an unsuccessful attempt must not erase it.
                if written:
                    state_update["last_success_at"] = datetime.now(timezone.utc).isoformat()
                client.table("company_financial_refresh_state").upsert(
                    state_update, on_conflict="symbol"
                ).execute()
                total_written += written
                successes += 1 if written else 0
                failures += 1 if status in ("partial", "error") else 0
                print(f"[{index}/{len(selected)}] {symbol}: {written} periods; {status}", flush=True)
            except Exception as exc:
                failures += 1
                client.table("company_financial_refresh_state").upsert({
                    "symbol": symbol, "last_attempt_at": attempted, "provider": PROVIDER,
                    "status": "error", "error": f"{type(exc).__name__}: {str(exc)[:900]}",
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }, on_conflict="symbol").execute()
                print(f"[{index}/{len(selected)}] {symbol}: ERROR {type(exc).__name__}: {exc}", flush=True)
            if args.sleep > 0:
                time.sleep(args.sleep)

        mdlib.record_freshness(
            client, "company_financial_statements", PROVIDER, "delayed",
            rows=total_written, symbols=successes,
            notes=f"Attempted {len(selected)} active NSE symbols; failures/no-data are tracked separately. NSE Integrated Filing XBRL primary; Yahoo Finance fallback."
        )
        mdlib.finish_run(client, run_id, "success", total_written)
    except Exception as exc:
        mdlib.finish_run(client, run_id, "failed", total_written, exc)
        raise
    print(f"Completed: {successes} symbols with data, {failures} failed, {total_written} statement-period rows written.")


if __name__ == "__main__":
    main()
