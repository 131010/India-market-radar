"""Collect NSE end-of-day bhavcopy prices for every listed equity into public.price_bars."""
import argparse, io, os, sys, time, zipfile
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import pandas as pd
import requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mdlib  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
PROVIDER = "nse_bhavcopy"
SOURCES = [
    ("udiff", "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip"),
    ("legacy", "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{dmy}.csv"),
]
UA = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/csv,application/zip,application/octet-stream,*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
}
NSE_HOME = "https://www.nseindia.com/"
NSE_REPORTS = "https://www.nseindia.com/market-data/market-data-reports"
ARCHIVE_HEADERS = {**UA, "Origin": "https://www.nseindia.com", "Referer": NSE_REPORTS}
SESSION_HEADERS = {**UA, "Referer": NSE_HOME}
COLUMNS = {
    "symbol": ("TCKRSYMB", "SYMBOL"), "series": ("SCTYSRS", "SERIES"),
    "open": ("OPNPRIC", "OPEN_PRICE"), "high": ("HGHPRIC", "HIGH_PRICE"),
    "low": ("LWPRIC", "LOW_PRICE"), "close": ("CLSPRIC", "CLOSE_PRICE"),
    "volume": ("TTLTRADGVOL", "TTL_TRD_QNTY"), "date": ("TRADDT", "DATE1"),
    "previous_close": ("PRVSCLSGPRIC", "PREVCLOSE", "PREV_CLOSE"),
}
SERIES_RANK = {"EQ": 0, "BE": 1, "BZ": 2, "SM": 3, "ST": 4, "SZ": 5}
MIN_ROWS, MAX_BAD_SHARE, EPS = 1200, 0.05, 1e-6

class FormatError(Exception): pass
class ValidationError(Exception): pass
class FetchError(Exception): pass

def _parse_date(value):
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%B-%Y", "%d/%m/%Y"):
        try: return datetime.strptime(text, fmt).date()
        except ValueError: pass
    return None

def parse_bhavcopy(text, expected_day):
    frame = pd.read_csv(io.StringIO(text), dtype=str)
    frame.columns = [str(c).strip().upper() for c in frame.columns]
    pick, missing = {}, []
    for key, names in COLUMNS.items():
        column = next((n for n in names if n in frame.columns), None)
        if column: pick[key] = column
        elif key != "previous_close": missing.append(key)
    if missing: raise FormatError(f"unrecognised bhavcopy format; missing {missing}; headers: {list(frame.columns)[:25]}")
    data = pd.DataFrame({key: frame[col] for key, col in pick.items()})
    for col in ("symbol", "series"): data[col] = data[col].astype(str).str.strip().str.upper()
    for col in ("open", "high", "low", "close", "volume", "previous_close"):
        if col in data.columns:
            data[col] = pd.to_numeric(data[col].astype(str).str.strip().replace({"-": None, "": None, "nan": None}), errors="coerce")
    data["trade_date"] = data["date"].map(_parse_date)
    stats = {"raw_rows": len(data)}
    other_date = data["trade_date"].ne(expected_day)
    stats["wrong_date_rows"] = int(other_date.sum())
    if other_date.mean() > 0.5:
        raise FormatError(f"file is not for {expected_day}: dates found {sorted({str(d) for d in data['trade_date'].dropna().unique()})[:3]}")
    data = data[~other_date & data["series"].isin(SERIES_RANK)]
    data = data.assign(_rank=data["series"].map(SERIES_RANK)).sort_values(["_rank", "symbol"]).drop_duplicates("symbol")
    stats["kept_rows"] = len(data)
    ok = ((data["close"] > 0) & (data["high"] >= data["low"] - EPS)
          & (data["close"] >= data["low"] - EPS) & (data["close"] <= data["high"] + EPS)
          & (data["open"] >= data["low"] - EPS) & (data["open"] <= data["high"] + EPS)
          & (data["volume"] >= 0)).fillna(False)
    stats["invalid_rows"] = int((~ok).sum())
    if stats["kept_rows"] < MIN_ROWS: raise ValidationError(f"only {stats['kept_rows']} rows (minimum {MIN_ROWS}); partial file?")
    if stats["invalid_rows"] / stats["kept_rows"] > MAX_BAD_SHARE:
        raise ValidationError(f"{stats['invalid_rows']} of {stats['kept_rows']} rows fail price checks")
    return data[ok].drop(columns=["_rank", "date"]), stats

def prime_nse_session(session):
    """Establish NSE website cookies before requesting files from nsearchives."""
    headers = getattr(session, "headers", None)
    if headers is not None:
        headers.update(SESSION_HEADERS)
    established = False
    for url in (NSE_HOME, NSE_REPORTS):
        try:
            response = session.get(url, headers=SESSION_HEADERS, timeout=20)
            if response.status_code == 200:
                established = True
                break
        except requests.RequestException:
            continue
    return established


def fetch_bhavcopy(session, day):
    errors, saw_404 = [], 0
    for name, template in SOURCES:
        url = template.format(ymd=day.strftime("%Y%m%d"), dmy=day.strftime("%d%m%Y"))
        for attempt in (1, 2):
            try:
                response = session.get(url, headers=ARCHIVE_HEADERS, timeout=45)
            except requests.RequestException as exc:
                errors.append(f"{name}: {type(exc).__name__}"); time.sleep(1); continue
            if response.status_code == 403 and attempt == 1:
                # NSE's archive host may require a fresh website session/cookie.
                prime_nse_session(session)
                continue
            if response.status_code == 404: saw_404 += 1; break
            if response.status_code >= 500 and attempt == 1: time.sleep(1); continue
            if response.status_code != 200:
                suffix = " after NSE session refresh" if response.status_code == 403 else ""
                errors.append(f"{name}: HTTP {response.status_code}{suffix}"); break
            content = response.content
            if name == "udiff" or content[:2] == b"PK":
                try:
                    archive = zipfile.ZipFile(io.BytesIO(content))
                    member = next(n for n in archive.namelist() if n.lower().endswith(".csv"))
                    return name, archive.read(member).decode("utf-8-sig")
                except Exception: errors.append(f"{name}: not a valid zip"); break
            text = content.decode("utf-8-sig", errors="replace")
            if text.lstrip().startswith("<"): errors.append(f"{name}: HTML instead of CSV (blocked?)"); break
            return name, text
    if saw_404 == len(SOURCES): return None, None
    raise FetchError("; ".join(errors) or "no usable response")

def target_days(today, count):
    return [d for d in (today - timedelta(days=i) for i in range(count)) if d.weekday() < 5]

def to_rows(frame, day, known_symbols, retrieved_iso):
    rows, unknown = [], []
    for r in frame.itertuples(index=False):
        if known_symbols is not None and r.symbol not in known_symbols:
            unknown.append(r.symbol); continue
        rows.append({"symbol": r.symbol, "trading_date": day.isoformat(), "provider": PROVIDER,
                     "open": float(r.open), "high": float(r.high), "low": float(r.low), "close": float(r.close),
                     "adjusted_close": None, "volume": int(r.volume), "retrieved_at": retrieved_iso})
    return rows, unknown

def validate_universe(unknown, strict=False):
    if strict and unknown:
        raise ValidationError(f"{len(unknown)} symbols are missing from public.stocks; examples: {unknown[:20]}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--check-universe", action="store_true", help="read the stocks table during dry-run and report symbols missing from it")
    parser.add_argument("--check-universe-file", help="additional proposed symbol universe CSV for read-only matching")
    parser.add_argument("--strict-universe", action="store_true", help="fail a live collection day if any bhavcopy symbols are absent from stocks")
    args = parser.parse_args()
    if args.check_universe and not args.dry_run:
        parser.error("--check-universe is only valid together with --dry-run")
    today = datetime.now(IST).date()
    session = requests.Session()
    if not prime_nse_session(session):
        print("Warning: NSE landing page did not establish a session; archive requests will still be attempted.")
    client = mdlib.supabase_client() if (not args.dry_run or args.check_universe) else None
    run_id = None if args.dry_run else mdlib.start_run(client, "nse_bhavcopy_eod")
    known = set(mdlib.fetch_column(client, "stocks", "symbol")) if client else None
    if args.check_universe_file:
        proposed = pd.read_csv(args.check_universe_file, dtype=str)
        if "symbol" not in proposed.columns: parser.error("--check-universe-file must contain a symbol column")
        proposed_symbols = set(proposed["symbol"].dropna().astype(str).str.strip().str.upper())
        known = (known or set()) | proposed_symbols
        print(f"Read-only proposed master check: {len(proposed_symbols)} symbols; combined with existing stocks: {len(known)}.")
    if args.check_universe:
        print(f"Read-only universe check: {len(known)} symbols available for matching.")
    lines, failed, loaded_days, total_rows, last_day = [], [], 0, 0, None
    try:
        for day in target_days(today, args.days):
            label = day.isoformat()
            if client and not args.dry_run and not args.force:
                have = client.table("price_bars").select("id", count="exact").eq("provider", PROVIDER).eq("trading_date", label).limit(1).execute().count or 0
                if have >= MIN_ROWS:
                    lines.append(f"| {label} | already loaded | {have} | | |"); last_day = last_day or day; continue
            try:
                fmt, csv_text = fetch_bhavcopy(session, day)
                if csv_text is None:
                    lines.append(f"| {label} | no file (holiday or not yet published) | | | |"); continue
                frame, stats = parse_bhavcopy(csv_text, day)
                rows, unknown = to_rows(frame, day, known, mdlib.utc_now().isoformat())
                validate_universe(unknown, strict=args.strict_universe)
                if client and not args.dry_run: mdlib.upsert_in_chunks(client, "price_bars", rows, "symbol,trading_date,provider")
                lines.append(f"| {label} | {'checked (dry run)' if args.dry_run else 'loaded'} ({fmt}) | {len(rows) if client else len(frame)} | {stats['invalid_rows']} invalid | {len(unknown)} not in stocks |")
                if args.dry_run:
                    lines.append(f"|  | sample | {frame.head(3)[['symbol','open','high','low','close','volume']].to_dict('records')} | | |")
                    if unknown: lines.append(f"|  | unknown sample | {unknown[:30]} | | |")
                loaded_days += 1; total_rows += len(rows) if client else len(frame); last_day = last_day or day
            except (FetchError, FormatError, ValidationError) as exc:
                failed.append(label); lines.append(f"| {label} | **FAILED** {type(exc).__name__}: {str(exc)[:200]} | | | |")
            time.sleep(1)
        header = [f"## NSE end-of-day prices ({'dry run' if args.dry_run else 'live'}): {loaded_days} day(s) processed, {len(failed)} failed", "",
                  "| Date | Result | Rows | Invalid | Unknown symbols |", "|---|---|---|---|---|"]
        report = "\n".join(header + lines); print(report); mdlib.write_summary(report)
        if client and not args.dry_run:
            data_at = datetime.combine(last_day, datetime.min.time(), tzinfo=timezone.utc).replace(hour=10) if last_day else None
            mdlib.record_freshness(client, "eod_prices_nse", PROVIDER, "end_of_day", status="degraded" if failed else "ok",
                last_data_at=data_at, rows=total_rows, symbols=None,
                success=bool(loaded_days or last_day) and not failed,
                notes="NSE end-of-day prices for all listed equities. UNADJUSTED: not corrected for splits or bonus issues.")
            mdlib.finish_run(client, run_id, "failed" if failed else "success", total_rows, f"failed days: {failed}" if failed else None)
        if failed: print(f"::error::EOD price collection failed for: {', '.join(failed)}"); sys.exit(1)
    except SystemExit: raise
    except Exception as exc:
        if client: mdlib.finish_run(client, run_id, "failed", 0, exc)
        raise

if __name__ == "__main__": main()
