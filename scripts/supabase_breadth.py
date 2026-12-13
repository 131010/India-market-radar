"""Build full-universe breadth from NSE bhavcopy rows already persisted in Supabase."""
import math
import os
import sys
from datetime import date
import pandas as pd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mdlib  # noqa: E402

PROVIDER = "nse_bhavcopy"
MIN_COVERAGE = 0.80
PAGE_SIZE = 1000
MAX_CANDIDATE_SESSIONS = 12
MAX_EOD_AGE_DAYS = 7

class BreadthUnavailable(RuntimeError):
    """Raised when Supabase does not contain two sufficiently complete sessions."""

def _rows_for_date(client, trading_date):
    rows, offset = [], 0
    while True:
        response = (client.table("price_bars").select("symbol,trading_date,close")
                    .eq("provider", PROVIDER).eq("trading_date", trading_date)
                    .order("symbol").range(offset, offset + PAGE_SIZE - 1).execute())
        batch = response.data or []
        rows.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
        offset += PAGE_SIZE
    result = {}
    for row in rows:
        symbol = str(row.get("symbol") or "").strip().upper()
        try:
            close = float(row.get("close"))
        except (TypeError, ValueError):
            continue
        if symbol and math.isfinite(close) and close > 0:
            result[symbol] = close
    return result

def _latest_date(client, before=None):
    query = client.table("price_bars").select("trading_date").eq("provider", PROVIDER)
    if before:
        query = query.lt("trading_date", before)
    response = query.order("trading_date", desc=True).limit(1).execute()
    data = response.data or []
    return str(data[0]["trading_date"]) if data and data[0].get("trading_date") else None

def build_market_breadth(universe, peer_table, client=None):
    """Return validated same-session breadth, sourced only from Supabase EOD rows."""
    if client is None:
        client = mdlib.supabase_client()
    symbols = {str(v).strip().upper() for v in universe["SYMBOL"].dropna().tolist() if str(v).strip()}
    if not symbols:
        raise BreadthUnavailable("The configured NSE equity universe is empty.")
    names = {str(s).strip().upper(): str(n) for s, n in zip(universe["SYMBOL"], universe["NAME OF COMPANY"])}
    sectors = {}
    if peer_table is not None and "Symbol" in peer_table.columns and "Industry" in peer_table.columns:
        sectors = {str(s).strip().upper(): str(i) for s, i in zip(peer_table["Symbol"], peer_table["Industry"])}
    candidate = _latest_date(client)
    if not candidate:
        raise BreadthUnavailable("Supabase has no NSE bhavcopy EOD dates.")
    min_rows = math.ceil(len(symbols) * MIN_COVERAGE)
    checked = []
    for _ in range(MAX_CANDIDATE_SESSIONS):
        if not candidate or candidate in checked:
            break
        checked.append(candidate)
        current = _rows_for_date(client, candidate)
        previous_date = _latest_date(client, before=candidate)
        if not previous_date:
            raise BreadthUnavailable(f"Only one NSE bhavcopy session is stored; cannot calculate daily breadth ({candidate}).")
        previous = _rows_for_date(client, previous_date)
        common = sorted(symbols.intersection(current).intersection(previous))
        if len(common) >= min_rows:
            age_days = (date.today() - date.fromisoformat(candidate)).days
            if age_days > MAX_EOD_AGE_DAYS:
                raise BreadthUnavailable(
                    f"Latest complete NSE bhavcopy session is stale: {candidate} ({age_days} calendar days old)."
                )
            rows = []
            for symbol in common:
                price, previous_close = current[symbol], previous[symbol]
                change = (price / previous_close - 1.0) * 100.0
                if math.isfinite(change):
                    rows.append({
                        "symbol": symbol, "name": names.get(symbol, symbol),
                        "sector": sectors.get(symbol, "Other / unclassified"),
                        "price": round(price, 2), "previous_close": round(previous_close, 2),
                        "change_pct": round(change, 2), "as_of": candidate,
                        "previous_as_of": previous_date,
                    })
            rows.sort(key=lambda item: item["change_pct"], reverse=True)
            advances = sum(1 for item in rows if item["change_pct"] > 0.05)
            declines = sum(1 for item in rows if item["change_pct"] < -0.05)
            unchanged = len(rows) - advances - declines
            if len(rows) >= min_rows and advances + declines + unchanged == len(rows):
                return {
                    "as_of": candidate, "previous_as_of": previous_date,
                    "price_source": "NSE official bhavcopy",
                    "provider_detail": "Supabase public.price_bars (provider=nse_bhavcopy)",
                    "data_status": "current",
                    "change_method": "NSE official close versus previous NSE bhavcopy close; common trading sessions",
                    "universe_count": len(symbols), "valid_count": len(rows),
                    "coverage_pct": round(len(rows) / len(symbols) * 100.0, 1),
                    "advances": advances, "declines": declines, "unchanged": unchanged,
                    "stocks": rows,
                }
        print(f"  Supabase breadth candidate {candidate}: {len(current)} latest / {len(previous)} prior / {len(common)} common; need {min_rows}; trying prior session.")
        candidate = previous_date
    raise BreadthUnavailable(
        f"No pair of stored NSE bhavcopy sessions met the {MIN_COVERAGE:.0%} coverage threshold "
        f"for {len(symbols)} symbols. Checked: {', '.join(checked)}"
    )
