"""One-off connectivity check for the Supabase project.

Run from the repository root:
    python scripts/test_supabase.py

Only uses GitHub Actions secrets; never print credentials.
"""
import os
from datetime import datetime, timezone

from supabase import create_client


def main():
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    if not url or not key:
        raise SystemExit(
            "Missing SUPABASE_URL or SUPABASE_SECRET_KEY environment variable."
        )

    client = create_client(url, key)
    started = datetime.now(timezone.utc)
    response = (
        client.table("ingestion_runs")
        .insert({
            "job_name": "supabase_connection_test",
            "started_at": started.isoformat(),
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "status": "success",
            "records_processed": 0,
            "error_message": None,
        })
        .execute()
    )

    if not response.data:
        raise SystemExit("Supabase did not confirm the test-row insert.")

    print("Supabase connection successful.")
    print("Test row inserted into ingestion_runs.")
    print("Returned row ID:", response.data[0].get("id", "(ID not returned)"))


if __name__ == "__main__":
    main()
