"""Persist Market Radar events, first signal snapshots and daily prices.

This runs after radar_data.py. Database failures are recorded where possible and
raised so the workflow can mark this step as failed without blocking Pages deploy.
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

import pandas as pd
import yfinance as yf
from supabase import create_client


SCORING_VERSION = "radar_v3_supabase_1"
BATCH_SIZE = 500


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def safe_float(value):
    try:
        if pd.isna(value):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def as_iso(value):
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts.isoformat()


def fetch_prices(symbol):
    ticker = symbol if symbol.startswith("^") else f"{symbol}.NS"
    try:
        frame = yf.Ticker(ticker).history(
            period="1y", interval="1d", auto_adjust=False
        )
        return frame if frame is not None and not frame.empty else None
    except Exception as exc:
        print(f"WARNING: price history unavailable for {symbol}: {exc}")
        return None


def fingerprint(symbol, headline):
    title = " ".join(str(headline.get("title", "")).lower().split())
    published = str(headline.get("published", ""))[:19]
    url = str(headline.get("link", "")).strip()
    raw = "|".join((symbol, url or title, published))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_event_id(client, payload):
    fp = payload["event_fingerprint"]
    try:
        result = client.table("news_events").insert(payload).select("id").execute()
        if result.data:
            return result.data[0]["id"]
    except Exception as exc:
        # A unique-fingerprint conflict means this event was already ingested.
        existing = (
            client.table("news_events")
            .select("id")
            .eq("event_fingerprint", fp)
            .limit(1)
            .execute()
        )
        if existing.data:
            return existing.data[0]["id"]
        raise exc
    existing = (
        client.table("news_events")
        .select("id")
        .eq("event_fingerprint", fp)
        .limit(1)
        .execute()
    )
    return existing.data[0]["id"] if existing.data else None


def upsert_price_bars(client, symbol, frame, provider="yahoo_finance"):
    if frame is None or frame.empty:
        return 0
    retrieved = utc_now()
    rows = []
    for index, row in frame.iterrows():
        date = pd.Timestamp(index).date().isoformat()
        rows.append({
            "symbol": symbol,
            "trading_date": date,
            "provider": provider,
            "open": safe_float(row.get("Open")),
            "high": safe_float(row.get("High")),
            "low": safe_float(row.get("Low")),
            "close": safe_float(row.get("Close")),
            "adjusted_close": safe_float(row.get("Adj Close")),
            "volume": int(row["Volume"]) if safe_float(row.get("Volume")) is not None else None,
            "retrieved_at": retrieved,
        })
    for start in range(0, len(rows), BATCH_SIZE):
        client.table("price_bars").upsert(
            rows[start:start + BATCH_SIZE],
            on_conflict="symbol,trading_date,provider",
        ).execute()
    return len(rows)


def persist_signal(client, record, retrieved_at):
    symbol = record.get("symbol")
    headlines = record.get("headlines") or []
    if not symbol or not headlines:
        return False

    headline = min(headlines, key=lambda h: str(h.get("published", "")))
    published = headline.get("published")
    if not published:
        return False

    fp = fingerprint(symbol, headline)
    event_payload = {
        "symbol": symbol,
        "title": headline.get("title") or record.get("event") or symbol,
        "source": headline.get("source") or "Unknown",
        "source_url": headline.get("link") or None,
        "published_at": as_iso(published),
        "first_seen_at": retrieved_at,
        "event_type": record.get("event") or "Other",
        "event_fingerprint": fp,
        "raw_metadata": {
            "headline": headline,
            "mode": record.get("mode"),
            "heat": record.get("heat"),
        },
    }
    event_id = get_event_id(client, event_payload)
    if not event_id:
        print(f"WARNING: could not resolve news event ID for {symbol}")
        return False

    already = (
        client.table("signal_snapshots")
        .select("id")
        .eq("news_event_id", event_id)
        .eq("scoring_version", SCORING_VERSION)
        .limit(1)
        .execute()
    )
    if already.data:
        return False

    # Wait for a daily close on/after signal generation; the prior close would
    # be a pre-signal baseline and would introduce look-ahead bias.
    snapshot = {
        "news_event_id": event_id,
        "symbol": symbol,
        "signal_at": retrieved_at,
        "entry_at": None,
        "entry_price": None,
        "benchmark_entry": None,
        "quality_score": record.get("quality_score"),
        "timing_score": record.get("timing_score"),
        "priced_in": record.get("priced_in"),
        "conviction": record.get("conviction_tag"),
        "leaky": bool(record.get("leaky")),
        "scoring_version": SCORING_VERSION,
        "input_snapshot": record,
    }
    client.table("signal_snapshots").insert(snapshot).execute()
    return True


def price_value(row):
    """Prefer adjusted close; fall back to close when adjustment is unavailable."""
    adjusted = safe_float(row.get("adjusted_close"))
    return adjusted if adjusted is not None else safe_float(row.get("close"))


def load_price_map(client, symbol):
    response = (
        client.table("price_bars")
        .select("trading_date,close,adjusted_close")
        .eq("symbol", symbol)
        .eq("provider", "yahoo_finance")
        .order("trading_date")
        .limit(1000)
        .execute()
    )
    return {
        row["trading_date"]: row
        for row in (response.data or [])
        if row.get("trading_date")
    }


def calculate_signal_outcomes(client):
    """Calculate 1/5/10/20-session outcomes from the first eligible signal close."""
    snapshots_response = (
        client.table("signal_snapshots")
        .select("id,symbol,signal_at")
        .order("signal_at")
        .limit(1000)
        .execute()
    )
    snapshots = snapshots_response.data or []
    symbols = sorted({row["symbol"] for row in snapshots if row.get("symbol")})
    if not snapshots:
        return 0

    benchmark = load_price_map(client, "NIFTY50")
    stock_maps = {symbol: load_price_map(client, symbol) for symbol in symbols}
    written = 0

    for snapshot in snapshots:
        symbol = snapshot.get("symbol")
        signal_at = snapshot.get("signal_at")
        prices = stock_maps.get(symbol, {})
        if not signal_at or not prices:
            continue

        signal_ts = pd.Timestamp(signal_at)
        if signal_ts.tzinfo is None:
            signal_ts = signal_ts.tz_localize("UTC")
        signal_ts = signal_ts.tz_convert("UTC")

        # A daily close is eligible only if its 15:30 IST timestamp is at or
        # after the signal timestamp. This prevents using a prior close, or
        # the same day's close when the signal arrived after market close.
        common_dates = sorted(set(prices).intersection(benchmark))
        sessions = []
        for day in common_dates:
            session_close = pd.Timestamp(f"{day} 15:30:00", tz="Asia/Kolkata")
            if session_close.tz_convert("UTC") >= signal_ts:
                sessions.append(day)

        if not sessions:
            # Clear stale entries left by older versions of the entry logic.
            client.table("signal_snapshots").update({
                "entry_at": None,
                "entry_price": None,
                "benchmark_entry": None,
            }).eq("id", snapshot["id"]).execute()
            continue

        entry_date = sessions[0]

        entry_stock = price_value(prices[entry_date])
        entry_benchmark = price_value(benchmark[entry_date])
        if entry_stock is None or entry_stock <= 0 or entry_benchmark is None or entry_benchmark <= 0:
            continue

        client.table("signal_snapshots").update({
            "entry_at": f"{entry_date}T15:30:00+05:30",
            "entry_price": entry_stock,
            "benchmark_entry": entry_benchmark,
        }).eq("id", snapshot["id"]).execute()

        for horizon in (1, 5, 10, 20):
            exit_index = sessions.index(entry_date) + horizon
            if exit_index >= len(sessions):
                continue
            exit_date = sessions[exit_index]
            if exit_date not in benchmark:
                continue
            exit_stock = price_value(prices[exit_date])
            exit_benchmark = price_value(benchmark[exit_date])
            if exit_stock is None or exit_stock <= 0 or exit_benchmark is None or exit_benchmark <= 0:
                continue

            stock_return = (exit_stock / entry_stock - 1) * 100
            nifty_return = (exit_benchmark / entry_benchmark - 1) * 100
            outcome = {
                "signal_id": snapshot["id"],
                "horizon_days": horizon,
                "entry_date": entry_date,
                "exit_date": exit_date,
                "stock_return": round(stock_return, 4),
                "nifty_return": round(nifty_return, 4),
                "excess_return": round(stock_return - nifty_return, 4),
                "stock_provider": "yahoo_finance",
                "benchmark_provider": "yahoo_finance",
                "status": "completed",
                "calculated_at": utc_now(),
            }
            client.table("signal_outcomes").upsert(
                outcome, on_conflict="signal_id,horizon_days"
            ).execute()
            written += 1

    return written


def main():
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key:
        raise RuntimeError("Missing Supabase environment variables.")

    with open("data.json", encoding="utf-8") as file:
        data = json.load(file)

    client = create_client(url, key)
    started = utc_now()
    run_response = client.table("ingestion_runs").insert({
        "job_name": "market_radar_sync",
        "started_at": started,
        "status": "running",
        "records_processed": 0,
    }).select("id").execute()
    run_id = run_response.data[0]["id"] if run_response.data else None

    try:
        records = (data.get("stocks") or []) + (data.get("silent_stocks") or [])
        symbols = sorted({r["symbol"] for r in records if r.get("symbol")})
        stock_rows = [{
            "symbol": r["symbol"],
            "company_name": r.get("name") or r["symbol"],
            "exchange": "NSE",
            "sector": r.get("sector") or "Other",
            "active": True,
        } for r in records if r.get("symbol")]
        if stock_rows:
            # De-duplicate the current run before upserting by primary key.
            stock_rows = list({r["symbol"]: r for r in stock_rows}.values())
            client.table("stocks").upsert(stock_rows, on_conflict="symbol").execute()

        # Create the benchmark stock row before inserting its bars (price_bars
        # has a foreign key to stocks.symbol).
        client.table("stocks").upsert([{
            "symbol": "NIFTY50",
            "company_name": "Nifty 50",
            "exchange": "INDEX",
            "sector": "Index",
            "active": True,
        }], on_conflict="symbol").execute()

        nifty = fetch_prices("^NSEI")
        benchmark_by_date = {}
        if nifty is not None:
            for idx, row in nifty.iterrows():
                benchmark_by_date[pd.Timestamp(idx).date().isoformat()] = safe_float(row.get("Close"))

        price_frames = {}
        for symbol in symbols:
            frame = fetch_prices(symbol)
            if frame is not None:
                price_frames[symbol] = frame

        price_count = upsert_price_bars(client, "NIFTY50", nifty)
        for symbol, frame in price_frames.items():
            price_count += upsert_price_bars(client, symbol, frame)

        new_signals = 0
        for record in records:
            if persist_signal(client, record, started):
                new_signals += 1

        outcomes_written = calculate_signal_outcomes(client)
        processed = len(records) + price_count + outcomes_written
        if run_id is not None:
            client.table("ingestion_runs").update({
                "finished_at": utc_now(),
                "status": "success",
                "records_processed": processed,
                "error_message": None,
            }).eq("id", run_id).execute()

        print(
            f"Supabase sync successful: {len(symbols)} stocks, "
            f"{new_signals} new signal snapshots, {price_count} price bars, "
            f"{outcomes_written} outcome rows."
        )
    except Exception as exc:
        if run_id is not None:
            try:
                client.table("ingestion_runs").update({
                    "finished_at": utc_now(),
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
        print(f"Supabase sync failed: {exc}", file=sys.stderr)
        raise
