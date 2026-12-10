"""Load the NSE security master into public.stocks; never overwrite radar-maintained sector."""
import argparse, io, os, sys
import pandas as pd
import requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mdlib  # noqa: E402

EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
MIN_ROWS = 1500
SERIES_RANK = {"EQ": 0, "BE": 1, "BZ": 2, "SM": 3, "ST": 4}
MASTER_SOURCES = ("nse_equity_l", "repo_universe_csv")

def load_equity_list(fallback_path):
    try:
        response = requests.get(EQUITY_URL, headers=UA, timeout=30)
        response.raise_for_status()
        frame, source, live = pd.read_csv(io.StringIO(response.text)), "nse_equity_l", True
    except Exception as exc:
        print(f"Could not download NSE equity list ({exc}); using {fallback_path}")
        frame, source, live = pd.read_csv(fallback_path), "repo_universe_csv", False
    frame.columns = [str(c).strip().upper() for c in frame.columns]
    return frame, source, live

def _clean(value):
    if value is None or (isinstance(value, float) and pd.isna(value)): return None
    text = str(value).strip()
    return text or None

def _number(value):
    try:
        number = float(str(value).strip())
        return number if number == number else None
    except (TypeError, ValueError): return None

def _listing_date(value):
    parsed = pd.to_datetime(_clean(value), format="%d-%b-%Y", errors="coerce")
    return None if pd.isna(parsed) else parsed.date().isoformat()

def build_rows(frame, industries, now_iso, source):
    missing = [c for c in ("SYMBOL", "NAME OF COMPANY", "SERIES", "ISIN NUMBER") if c not in frame.columns]
    if missing: raise ValueError(f"Equity list is missing columns {missing}; headers: {list(frame.columns)}")
    frame = frame.copy()
    frame["SYMBOL"] = frame["SYMBOL"].astype(str).str.strip().str.upper()
    frame["SERIES"] = frame["SERIES"].astype(str).str.strip().str.upper()
    frame = frame[frame["SYMBOL"].ne("") & frame["SYMBOL"].ne("NAN")]
    frame["_rank"] = frame["SERIES"].map(SERIES_RANK).fillna(9)
    frame = frame.sort_values(["_rank", "SYMBOL"]).drop_duplicates("SYMBOL")
    rows = []
    for record in frame.to_dict("records"):
        symbol, name = record["SYMBOL"], _clean(record.get("NAME OF COMPANY"))
        if not name: continue
        lot = _number(record.get("MARKET LOT"))
        rows.append({
            "symbol": symbol, "company_name": name, "exchange": "NSE", "active": True,
            "isin": _clean(record.get("ISIN NUMBER")), "series": record["SERIES"],
            "industry": industries.get(symbol), "listing_date": _listing_date(record.get("DATE OF LISTING")),
            "face_value": _number(record.get("FACE VALUE")), "market_lot": int(lot) if lot is not None else None,
            "yahoo_symbol": symbol + ".NS", "master_source": source, "master_updated_at": now_iso,
        })
    return rows

def load_industries(path):
    try:
        frame = pd.read_csv(path)
        return {str(s).strip().upper(): str(i).strip() for s, i in zip(frame["Symbol"], frame["Industry"])}
    except Exception as exc:
        print(f"Industry file unavailable ({exc}); industry left empty.")
        return {}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--universe-file", default="universe.csv")
    parser.add_argument("--nifty500-file", default="nifty500.csv")
    args = parser.parse_args()
    frame, source, live = load_equity_list(args.universe_file)
    rows = build_rows(frame, load_industries(args.nifty500_file), mdlib.utc_now().isoformat(), source)
    with_isin = sum(1 for r in rows if r["isin"])
    report = [f"## Security master ({source}, {'live download' if live else 'repo fallback'})", "",
              f"- symbols: **{len(rows)}**, with ISIN: **{with_isin}**, with industry: **{sum(1 for r in rows if r['industry'])}**"]
    if len(rows) < MIN_ROWS: raise RuntimeError(f"Only {len(rows)} symbols parsed (minimum {MIN_ROWS}); refusing to load.")
    if args.dry_run:
        report.append("- dry run: nothing written")
        print("\n".join(report)); mdlib.write_summary("\n".join(report)); return
    client = mdlib.supabase_client()
    run_id = mdlib.start_run(client, "security_master")
    try:
        existing = mdlib.fetch_column(client, "stocks", "symbol")
        known_master = client.table("stocks").select("symbol").in_("master_source", list(MASTER_SOURCES)).limit(1).execute().data
        written = mdlib.upsert_in_chunks(client, "stocks", rows, "symbol")
        current = {r["symbol"] for r in rows}
        deactivated = 0
        previous_master = [r["symbol"] for r in (client.table("stocks").select("symbol").in_("master_source", list(MASTER_SOURCES)).eq("active", True).execute().data or [])] if known_master else []
        gone = [symbol for symbol in previous_master if symbol not in current]
        if live and gone and len(rows) >= 0.9 * (len(previous_master) or len(rows)):
            for batch in mdlib.chunked(gone, 100):
                client.table("stocks").update({"active": False}).in_("symbol", batch).execute()
            deactivated = len(gone)
        new_symbols = len(current - set(existing))
        report += [f"- upserted: **{written}** (new symbols: **{new_symbols}**), deactivated (no longer listed): **{deactivated}**"]
        mdlib.record_freshness(client, "security_master", source, "reference", rows=written, symbols=len(rows),
                               notes="NSE equity master. ISIN, series, listing date, face value and lot size. BSE scrip codes not populated yet.")
        mdlib.finish_run(client, run_id, "success", written)
    except Exception as exc:
        mdlib.finish_run(client, run_id, "failed", 0, exc); raise
    print("\n".join(report)); mdlib.write_summary("\n".join(report))

if __name__ == "__main__": main()
