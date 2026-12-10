"""Collect experimental 15-minute Yahoo Finance candles into Supabase.

This is an unofficial yfinance integration. It records intraday bars for internal
research only; it does not publish Yahoo data to the public website or claim a
verified exchange-delay/licence.
"""
import json
import os
import sys
import time as _time
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from supabase import create_client

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mdlib  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
INTERVAL = "15m"
INTERVAL_SECONDS = 900
PROVIDER = "yahoo_finance_unofficial"
BATCH_SIZE = 500
MAX_WORKERS = 4


def now_utc():
    return datetime.now(timezone.utc)


def safe_float(value):
    try:
        if pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def market_session_open(now=None):
    now = (now or now_utc()).astimezone(IST)
    if now.weekday() >= 5:
        return False
    current = now.time().replace(tzinfo=None)
    # Runs until 16:00 IST so a late run can still backfill the closing bars.
    return time(9, 15) <= current <= time(16, 0)


def yahoo_symbol(symbol):
    return "^NSEI" if symbol == "NIFTY50" else f"{symbol}.NS"


def extract_ticker_frame(downloaded, ticker):
    if downloaded is None or downloaded.empty:
        return None
    if isinstance(downloaded.columns, pd.MultiIndex):
        level0 = downloaded.columns.get_level_values(0)
        level1 = downloaded.columns.get_level_values(1)
        if ticker in level0:
            frame = downloaded[ticker]
        elif ticker in level1:
            frame = downloaded.xs(ticker, axis=1, level=1)
        else:
            return None
    else:
        frame = downloaded
    return frame.dropna(how="all") if frame is not None else None


def download_batch(symbols):
    tickers = [yahoo_symbol(s) for s in symbols]
    data = None
    for attempt in (1, 2):
        try:
            data = yf.download(
                tickers=tickers, period="1d", interval=INTERVAL, group_by="ticker",
                auto_adjust=False, prepost=False, threads=True, progress=False, timeout=20,
            )
            if data is not None and not data.empty:
                break
            print(f"WARNING: Yahoo returned no data for this batch (attempt {attempt}).")
        except Exception as exc:
            print(f"WARNING: Yahoo batch download failed (attempt {attempt}): {exc}")
        if attempt == 1:
            _time.sleep(3)
    if data is None:
        return {}
    result = {}
    for symbol, ticker in zip(symbols, tickers):
        frame = extract_ticker_frame(data, ticker)
        if frame is not None and not frame.empty:
            result[symbol] = frame
    return result


def prepare_rows(symbol, frame, retrieved_at):
    rows = []
    if frame is None or frame.empty:
        return rows
    for index, bar in frame.iterrows():
        ts = pd.Timestamp(index)
        if ts.tzinfo is None:
            # Yahoo intraday timestamps should be timezone-aware. If not, treat
            # them as India exchange-local timestamps rather than UTC.
            ts = ts.tz_localize(IST)
        ts = ts.tz_convert(IST)
        bar_time = ts.time().replace(tzinfo=None)
        if not (time(9, 15) <= bar_time <= time(15, 30)):
            continue
        if ts.to_pydatetime() > retrieved_at.astimezone(IST):
            continue

        volume_value = safe_float(bar.get("Volume"))
        rows.append({
            "symbol": symbol,
            "bar_timestamp": ts.tz_convert("UTC").isoformat(),
            "interval_seconds": INTERVAL_SECONDS,
            "open": safe_float(bar.get("Open")),
            "high": safe_float(bar.get("High")),
            "low": safe_float(bar.get("Low")),
            "close": safe_float(bar.get("Close")),
            "volume": int(volume_value) if volume_value is not None else None,
            "provider": PROVIDER,
            # Yahoo does not provide a verified exchange-delay field here.
            # Zero means unknown/unverified, NOT real-time or zero-delay.
            "delay_minutes": 0,
            "source_published_at": ts.tz_convert("UTC").isoformat(),
            "retrieved_at": retrieved_at.isoformat(),
        })
    return rows


def intraday_universe(tracked, nifty500_path="nifty500.csv", mode=None):
    """Radar stocks plus Nifty 500 by default; tracked-only mode is configurable."""
    mode = (mode or os.environ.get("INTRADAY_UNIVERSE", "nifty500")).strip().lower()
    symbols = {str(s).strip().upper() for s in tracked if s}
    if mode == "nifty500":
        try:
            frame = pd.read_csv(nifty500_path)
            symbols |= {str(v).strip().upper() for v in frame["Symbol"] if str(v).strip()}
        except Exception as exc:
            print(f"WARNING: could not read {nifty500_path} ({exc}); collecting radar stocks only.")
    return sorted(symbols)


def purge_old_bars(client, days=None):
    """Delete old intraday bars; a cleanup failure must not fail collection."""
    days = int(os.environ.get("INTRADAY_RETENTION_DAYS", "30")) if days is None else days
    if days <= 0:
        return
    try:
        cutoff = (now_utc() - timedelta(days=days)).isoformat()
        client.table("intraday_price_bars").delete().lt("bar_timestamp", cutoff).execute()
    except Exception as exc:
        print(f"WARNING: intraday retention cleanup failed: {exc}")


def main():
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key:
        raise RuntimeError("Missing Supabase environment variables.")

    if not market_session_open():
        print("Outside NSE weekday market hours; no intraday request made.")
        return

    with open("data.json", encoding="utf-8") as handle:
        data = json.load(handle)
    records = (data.get("stocks") or []) + (data.get("silent_stocks") or [])
    tracked = {r.get("symbol") for r in records if r.get("symbol")}
    symbols = intraday_universe(tracked)
    if not symbols:
        raise RuntimeError("No symbols to collect (data.json had none and the Nifty 500 list was unavailable).")

    client = create_client(url, key)
    started = now_utc()
    run = client.table("ingestion_runs").insert({
        "job_name": "yahoo_intraday_15m",
        "started_at": started.isoformat(),
        "status": "running",
        "records_processed": 0,
    }).select("id").execute()
    run_id = run.data[0]["id"] if run.data else None

    try:
        stock_rows = [{
            "symbol": r["symbol"],
            "company_name": r.get("name") or r["symbol"],
            "exchange": "NSE",
            "sector": r.get("sector") or "Other",
            "active": True,
        } for r in records if r.get("symbol")]
        stock_rows = list({r["symbol"]: r for r in stock_rows}.values())
        client.table("stocks").upsert(stock_rows, on_conflict="symbol").execute()
        client.table("stocks").upsert([{
            "symbol": "NIFTY50",
            "company_name": "Nifty 50",
            "exchange": "INDEX",
            "sector": "Index",
            "active": True,
        }], on_conflict="symbol").execute()

        # Prices reference stocks(symbol); only collect symbols the security master already knows.
        known = set(mdlib.fetch_column(client, "stocks", "symbol"))
        unknown = [s for s in symbols if s not in known]
        if unknown:
            print(f"WARNING: {len(unknown)} symbols are not in the stocks table and are skipped (run the security master loader): {unknown[:5]}")
        symbols = [s for s in symbols if s in known]
        all_symbols = symbols + ["NIFTY50"]
        frames = {}
        # Keep request batches modest to reduce Yahoo throttling.
        for offset in range(0, len(all_symbols), 25):
            batch = all_symbols[offset:offset + 25]
            frames.update(download_batch(batch))

        retrieved = now_utc()
        rows = []
        for symbol, frame in frames.items():
            rows.extend(prepare_rows(symbol, frame, retrieved))

        written = 0
        for offset in range(0, len(rows), BATCH_SIZE):
            batch = rows[offset:offset + BATCH_SIZE]
            client.table("intraday_price_bars").upsert(
                batch,
                on_conflict="symbol,bar_timestamp,interval_seconds,provider",
            ).execute()
            written += len(batch)

        status = "success" if frames else "no_data"
        purge_old_bars(client)
        latest_bar = max((r["bar_timestamp"] for r in rows), default=None)
        mdlib.record_freshness(
            client, "intraday_15m", PROVIDER, "delayed", status="ok" if frames else "no_data",
            last_data_at=pd.Timestamp(latest_bar).to_pydatetime() if latest_bar else None,
            rows=written, symbols=len(frames), success=bool(frames),
            notes="Unofficial Yahoo Finance 15-minute bars. Typically about 15 minutes behind the exchange, but Yahoo gives no verified delay (delay_minutes 0 means unknown). Not real-time.")
        if run_id is not None:
            client.table("ingestion_runs").update({
                "finished_at": now_utc().isoformat(),
                "status": status,
                "records_processed": written,
                "error_message": None if frames else "Yahoo returned no intraday frames.",
            }).eq("id", run_id).execute()
        print(
            f"Yahoo intraday run: {len(symbols)} symbols in the universe ({len(tracked)} radar stocks), "
            f"{len(frames)} symbols returned, {written} bars upserted."
        )
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write(f"## Yahoo intraday: {len(frames)}/{len(all_symbols)} symbols, {written} bars, status {status}\n")
        if not frames:
            print("::warning::Yahoo returned no intraday data during market hours (market holiday or throttling). "
                  "Run recorded as no_data in ingestion_runs.")
    except Exception as exc:
        if run_id is not None:
            try:
                client.table("ingestion_runs").update({
                    "finished_at": now_utc().isoformat(),
                    "status": "failed",
                    "error_message": str(exc)[:1000],
                }).eq("id", run_id).execute()
            except Exception:
                pass
        raise


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Yahoo intraday collection failed: {exc}", file=sys.stderr)
        raise
