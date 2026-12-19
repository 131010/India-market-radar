"""Load the NSE security master into public.stocks; never overwrite radar-maintained sector."""
import argparse, io, os, sys, time
import pandas as pd
import requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mdlib  # noqa: E402

EQUITY_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
SME_EQUITY_URL = "https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"
ETF_URL = "https://nsearchives.nseindia.com/content/equities/eq_etfseclist.csv"
NSE_HOME = "https://www.nseindia.com/"
NSE_REPORTS = "https://www.nseindia.com/market-data/market-data-reports"
UA = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/csv,application/octet-stream,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
}
ARCHIVE_HEADERS = {**UA, "Origin": "https://www.nseindia.com", "Referer": NSE_REPORTS}

def prime_nse_session(session):
    """Establish NSE website cookies before requesting the security master."""
    session.headers.update({**UA, "Referer": NSE_HOME})
    for url in (NSE_HOME, NSE_REPORTS):
        try:
            response = session.get(url, headers={**UA, "Referer": NSE_HOME}, timeout=20)
            if response.status_code == 200:
                return True
        except requests.RequestException:
            continue
    return False
MIN_ROWS = 1500
MIN_MAIN_ROWS = 1500
MIN_SME_ROWS = 100
SERIES_RANK = {"EQ": 0, "BE": 1, "BZ": 2, "SM": 3, "ST": 4, "SZ": 5}
MASTER_SOURCES = ("nse_equity_l", "nse_sme_equity_l", "nse_etf", "repo_universe_csv")

def _download_master(session, url, source):
    last_error = None
    for attempt in range(1, 4):
        try:
            response = session.get(url, headers=ARCHIVE_HEADERS, timeout=60)
            if response.status_code == 403:
                last_error = RuntimeError(f"HTTP 403 on attempt {attempt}")
                print(f"{source} returned HTTP 403; refreshing NSE session.")
                prime_nse_session(session)
                time.sleep(attempt * 2)
                continue
            if response.status_code == 429 or response.status_code >= 500:
                last_error = RuntimeError(f"HTTP {response.status_code} on attempt {attempt}")
                time.sleep(attempt * 3)
                continue
            response.raise_for_status()
            frame = pd.read_csv(io.StringIO(response.text), dtype=str)
            frame.columns = [str(column).strip().replace("_", " ").upper() for column in frame.columns]
            frame = frame.loc[:, ~frame.columns.duplicated()]
            frame["_MASTER_SOURCE"] = source
            return frame
        except Exception as exc:
            last_error = exc
            if attempt < 3:
                print(f"{source} request failed on attempt {attempt}: {type(exc).__name__}; retrying.")
                if isinstance(exc, requests.RequestException):
                    prime_nse_session(session)
                time.sleep(attempt * 3)
    raise RuntimeError(f"{source} download failed after 3 attempts: {type(last_error).__name__}: {last_error}")


def validate_source(frame, source, minimum_rows):
    required = ("SYMBOL", "NAME OF COMPANY", "SERIES", "ISIN NUMBER")
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise ValueError(f"{source} missing required columns {missing}; found {list(frame.columns)}")
    symbols = frame["SYMBOL"].astype(str).str.strip().str.upper()
    symbols = symbols[~symbols.isin(("", "NAN", "NONE"))]
    unique_count = int(symbols.nunique())
    if unique_count < minimum_rows:
        raise ValueError(f"{source} has only {unique_count} unique symbols; minimum required is {minimum_rows}")
    return frame


def normalize_etf_master(frame):
    frame = frame.copy()
    frame.columns = [str(column).strip().replace("_", " ").upper() for column in frame.columns]
    required = ("SYMBOL", "UNDERLYING ASSET", "ISINNUMBER")
    missing = [column for column in required if column not in frame.columns]
    if missing:
        raise ValueError(f"ETF master missing columns {missing}; found {list(frame.columns)}")
    frame["NAME OF COMPANY"] = frame["UNDERLYING ASSET"].fillna(frame["SYMBOL"]).astype(str).str.strip() + " ETF"
    frame["ISIN NUMBER"] = frame["ISINNUMBER"]
    frame["SERIES"] = "EQ"
    if "DATEOFLISTING" in frame.columns:
        frame["DATE OF LISTING"] = frame["DATEOFLISTING"]
    if "MARKETLOT" in frame.columns:
        frame["MARKET LOT"] = frame["MARKETLOT"]
    if "FACEVALUE" in frame.columns:
        frame["FACE VALUE"] = frame["FACEVALUE"]
    frame["_MASTER_SOURCE"] = "nse_etf"
    return frame


def load_equity_list(fallback_path, allow_fallback=False):
    session = requests.Session()
    session.headers.update(UA)
    if not prime_nse_session(session):
        print("Warning: NSE landing page did not establish a session; security-master downloads will still be attempted.")

    try:
        # Main-board and SME are both mandatory. A partial download must never be
        # reported as the complete NSE company universe.
        main = validate_source(
            _download_master(session, EQUITY_URL, "nse_equity_l"),
            "nse_equity_l", MIN_MAIN_ROWS,
        )
        sme = validate_source(
            _download_master(session, SME_EQUITY_URL, "nse_sme_equity_l"),
            "nse_sme_equity_l", MIN_SME_ROWS,
        )
    except Exception as exc:
        if allow_fallback:
            print(f"Required NSE master download failed ({type(exc).__name__}: {exc}); explicit fallback enabled: {fallback_path}")
            frame = pd.read_csv(fallback_path, dtype=str)
            frame["_MASTER_SOURCE"] = "repo_universe_csv"
            return frame, "repo_universe_csv", False
        raise RuntimeError(
            "Refusing to use the legacy universe fallback: both official NSE main-board "
            f"and SME masters are required. Root cause: {type(exc).__name__}: {exc}"
        ) from exc

    frames = [main, sme]
    try:
        etf = normalize_etf_master(_download_master(session, ETF_URL, "nse_etf"))
        frames.append(etf)
        print(f"Optional ETF master downloaded: {len(etf)} rows.")
    except Exception as exc:
        print(f"Optional ETF master unavailable ({type(exc).__name__}: {exc}); main-board and SME coverage remains valid.")

    frame = pd.concat(frames, ignore_index=True, sort=False)
    source = "nse_equity_sme_etf" if len(frames) == 3 else "nse_equity_sme"
    print(f"Downloaded main-board rows: {len(main)}; SME rows: {len(sme)}.")
    frame.columns = [
        "_MASTER_SOURCE" if str(column).strip().upper() == "_MASTER_SOURCE"
        else str(column).strip().replace("_", " ").upper()
        for column in frame.columns
    ]
    frame = frame.loc[:, ~frame.columns.duplicated()]
    return frame, source, True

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
            "yahoo_symbol": symbol + ".NS", "master_source": _clean(record.get("_MASTER_SOURCE")) or source, "master_updated_at": now_iso,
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
    parser.add_argument("--export-universe", help="write parsed master to a local CSV (only with --dry-run)")
    parser.add_argument("--universe-file", default="universe.csv")
    parser.add_argument("--nifty500-file", default="nifty500.csv")
    parser.add_argument("--allow-fallback", action="store_true", help="explicitly allow the legacy repo universe if official NSE main-board or SME downloads fail")
    parser.add_argument("--no-deactivate", action="store_true", help="do not deactivate existing stock rows during an initial universe load")
    args = parser.parse_args()
    if args.export_universe and not args.dry_run: parser.error("--export-universe is only allowed with --dry-run")
    frame, source, live = load_equity_list(args.universe_file, allow_fallback=args.allow_fallback)
    rows = build_rows(frame, load_industries(args.nifty500_file), mdlib.utc_now().isoformat(), source)
    if "_MASTER_SOURCE" in frame.columns:
        print(f"Raw symbols by source: {frame.groupby('_MASTER_SOURCE')['SYMBOL'].nunique().to_dict()}")
        print(f"Loaded rows by source: {pd.DataFrame(rows).groupby('master_source').size().to_dict() if rows else {}}")
    with_isin = sum(1 for r in rows if r["isin"])
    report = [f"## Security master ({source}, {'live download' if live else 'repo fallback'})", "",
              f"- symbols: **{len(rows)}**, with ISIN: **{with_isin}**, with industry: **{sum(1 for r in rows if r['industry'])}**"]
    if len(rows) < MIN_ROWS: raise RuntimeError(f"Only {len(rows)} symbols parsed (minimum {MIN_ROWS}); refusing to load.")
    if args.dry_run:
        report.append("- dry run: nothing written")
        if args.export_universe:
            pd.DataFrame(rows).to_csv(args.export_universe, index=False)
            report.append(f"- exported read-only symbol universe: **{len(rows)}** rows")
            print(f"Exported read-only universe to {args.export_universe}: {len(rows)} symbols.")
        print("\n".join(report)); mdlib.write_summary("\n".join(report)); return
    client = mdlib.supabase_client()
    run_id = mdlib.start_run(client, "security_master")
    try:
        existing = mdlib.fetch_column(client, "stocks", "symbol")
        known_master = client.table("stocks").select("symbol").in_("master_source", list(MASTER_SOURCES)).limit(1).execute().data
        written = mdlib.upsert_in_chunks(client, "stocks", rows, "symbol")
        current = {r["symbol"] for r in rows}
        deactivated = 0
        loaded_sources = sorted(set(frame["_MASTER_SOURCE"].dropna().astype(str))) if "_MASTER_SOURCE" in frame.columns else []
        previous_master = [r["symbol"] for r in (
            client.table("stocks").select("symbol").in_("master_source", loaded_sources).eq("active", True).execute().data or []
        )] if known_master and loaded_sources else []
        gone = [symbol for symbol in previous_master if symbol not in current]
        if live and not args.no_deactivate and gone and len(rows) >= 0.9 * (len(previous_master) or len(rows)):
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
