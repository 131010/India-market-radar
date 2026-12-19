"""Backfill canonical financial classifications without re-fetching providers."""
import argparse
import sys

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import mdlib
from financial_normalization import normalize_statement_row, SCHEMA_VERSION

PAGE_SIZE = 500

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0, help="Maximum rows; 0 means all")
    args = parser.parse_args()
    client = mdlib.supabase_client()
    offset = updated = 0
    while True:
        rows = client.table("company_financial_statements").select(
            "id,statement,period_type,basis,period_end,currency,unit,data"
        ).order("id").range(offset, offset + PAGE_SIZE - 1).execute().data or []
        if not rows:
            break
        for row in rows:
            payload = normalize_statement_row(row)
            client.table("company_financial_statements").update({
                "normalized_data": payload,
                "normalization_version": SCHEMA_VERSION,
            }).eq("id", row["id"]).execute()
            updated += 1
            if args.limit and updated >= args.limit:
                print(f"Backfilled {updated} financial statement rows.")
                return
        offset += len(rows)
        print(f"Backfilled {updated} rows so far.", flush=True)
        if len(rows) < PAGE_SIZE:
            break
    print(f"Completed: {updated} existing financial statement rows normalised.")

if __name__ == "__main__":
    main()
