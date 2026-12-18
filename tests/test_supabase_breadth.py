"""Unit tests for Supabase-backed market breadth (no network/database required)."""
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from supabase_breadth import build_market_breadth, BreadthUnavailable

class Response:
    def __init__(self, data): self.data = data

class Query:
    def __init__(self, client, table):
        self.client, self.table_name, self.filters = client, table, {}
        self.sort, self.limit_n, self.range_n = None, None, None
    def select(self, *_a, **_k): return self
    def eq(self, key, value): self.filters[key] = value; return self
    def lt(self, key, value): self.filters[key] = ("lt", value); return self
    def order(self, key, desc=False): self.sort = (key, desc); return self
    def limit(self, value): self.limit_n = value; return self
    def range(self, start, end): self.range_n = (start, end); return self
    def execute(self):
        rows = list(self.client.tables.get(self.table_name, []))
        for key, value in self.filters.items():
            if isinstance(value, tuple): rows = [r for r in rows if str(r.get(key)) < str(value[1])]
            else: rows = [r for r in rows if r.get(key) == value]
        if self.sort:
            key, desc = self.sort
            rows.sort(key=lambda r: str(r.get(key) or ""), reverse=desc)
        if self.limit_n is not None: rows = rows[:self.limit_n]
        if self.range_n is not None:
            start, end = self.range_n
            rows = rows[start:end + 1]
        return Response(rows)

class FakeClient:
    def __init__(self, rows): self.tables = {"price_bars": rows}
    def table(self, name): return Query(self, name)

def make_universe(n=10):
    return pd.DataFrame({"SYMBOL":[f"S{i}" for i in range(n)],"NAME OF COMPANY":[f"Company {i}" for i in range(n)]})

def make_bars(n=10, latest=None, previous=None):
    latest = latest or date.today().isoformat()
    previous = previous or (date.today() - timedelta(days=1)).isoformat()
    rows=[]
    for i in range(n):
        rows += [
            {"symbol":f"S{i}","trading_date":latest,"provider":"nse_bhavcopy","close":110+i},
            {"symbol":f"S{i}","trading_date":previous,"provider":"nse_bhavcopy","close":100+i},
        ]
    return rows

class SupabaseBreadthTests(unittest.TestCase):
    def test_builds_same_session_breadth(self):
        result=build_market_breadth(make_universe(),None,FakeClient(make_bars()))
        self.assertEqual(result["as_of"],date.today().isoformat())
        self.assertEqual(result["previous_as_of"],(date.today() - timedelta(days=1)).isoformat())
        self.assertEqual(result["price_source"],"NSE official bhavcopy")
        self.assertEqual(result["data_status"],"current")
        self.assertEqual(result["valid_count"],10)
        self.assertEqual(result["advances"]+result["declines"]+result["unchanged"],10)
    def test_skips_incomplete_latest_session(self):
        today = date.today()
        latest, previous, prior = today.isoformat(), (today - timedelta(days=1)).isoformat(), (today - timedelta(days=2)).isoformat()
        rows=[r for r in make_bars() if r["trading_date"]!=latest or r["symbol"] in {"S0","S1"}]
        rows += make_bars(latest=previous,previous=prior)
        result=build_market_breadth(make_universe(),None,FakeClient(rows))
        self.assertEqual(result["as_of"],previous)
        self.assertEqual(result["valid_count"],10)
    def test_rejects_stale_database_sessions(self):
        rows=make_bars(latest="2026-11-20",previous="2026-11-19")
        with self.assertRaises(BreadthUnavailable):
            build_market_breadth(make_universe(),None,FakeClient(rows))
    def test_fails_closed_without_two_sessions(self):
        rows=[{"symbol":"S0","trading_date":date.today().isoformat(),"provider":"nse_bhavcopy","close":100}]
        with self.assertRaises(BreadthUnavailable):
            build_market_breadth(make_universe(),None,FakeClient(rows))

if __name__ == "__main__": unittest.main()
