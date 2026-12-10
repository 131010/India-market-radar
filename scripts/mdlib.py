"""Shared helpers for the Phase 2 market-data scripts (security master, end-of-day prices, intraday)."""
import os
import time
from datetime import datetime, timezone

def utc_now():
    return datetime.now(timezone.utc)

def supabase_client():
    from supabase import create_client
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key:
        raise RuntimeError("Missing SUPABASE_URL or SUPABASE_SECRET_KEY")
    return create_client(url, key)

def chunked(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]

def upsert_in_chunks(client, table, rows, on_conflict, size=1000, retries=2, ignore_duplicates=False):
    done = 0
    for batch in chunked(rows, size):
        for attempt in range(retries + 1):
            try:
                client.table(table).upsert(batch, on_conflict=on_conflict, ignore_duplicates=ignore_duplicates).execute()
                break
            except Exception:
                if attempt == retries:
                    raise
                time.sleep(2 * (attempt + 1))
        done += len(batch)
    return done

def fetch_column(client, table, column, page=1000):
    values, start = [], 0
    while True:
        data = client.table(table).select(column).order(column).range(start, start + page - 1).execute().data or []
        values.extend(r[column] for r in data)
        if len(data) < page:
            return values
        start += page

def start_run(client, job_name):
    res = client.table("ingestion_runs").insert({
        "job_name": job_name, "started_at": utc_now().isoformat(), "status": "running", "records_processed": 0,
    }).select("id").execute()
    return res.data[0]["id"] if res.data else None

def finish_run(client, run_id, status, records=0, error=None):
    if run_id is None:
        return
    client.table("ingestion_runs").update({
        "finished_at": utc_now().isoformat(), "status": status, "records_processed": records,
        "error_message": (str(error)[:1000] if error else None),
    }).eq("id", run_id).execute()

def record_freshness(client, dataset, provider, delay_class, *, status="ok", last_data_at=None,
                     rows=None, symbols=None, notes=None, success=True):
    row = {"dataset": dataset, "provider": provider, "delay_class": delay_class, "status": status,
           "rows_last_run": rows, "symbols_last_run": symbols, "notes": notes, "updated_at": utc_now().isoformat()}
    if last_data_at is not None:
        row["last_data_at"] = last_data_at.isoformat()
    if success:
        row["last_success_at"] = utc_now().isoformat()
    client.table("data_freshness").upsert(row, on_conflict="dataset").execute()

def write_summary(markdown):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")
