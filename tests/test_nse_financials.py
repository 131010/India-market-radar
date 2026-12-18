from datetime import date
from types import SimpleNamespace
import unittest

from scripts.nse_financials import filing_rows_from_filings


def filing(**kwargs):
    base = {
        "period_start": date(2026, 10, 1),
        "period_end": date(2026, 12, 31),
        "ytd_start": date(2026, 4, 1),
        "ytd_end": date(2026, 12, 31),
        "bs_date": date(2026, 12, 31),
        "is_consolidated": False,
        "xbrl_url": "https://nsearchives.nseindia.com/test.xml",
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


class NSEFinancialMappingTests(unittest.TestCase):
    def test_maps_quarterly_income_and_balance_sheet(self):
        result = filing(q_revenue=1200.0, q_pat=100.0, bs_total_assets=9000.0)
        rows = filing_rows_from_filings("TESTCO", [result])
        income = next(r for r in rows if r["statement"] == "income")
        balance = next(r for r in rows if r["statement"] == "balance_sheet")
        self.assertEqual(income["period_type"], "quarterly")
        self.assertEqual(income["data"]["revenue"], 1200.0)
        self.assertEqual(balance["period_end"], "2026-12-31")
        self.assertEqual(balance["data"]["total_assets"], 9000.0)

    def test_derives_quarterly_cashflow_from_ytd(self):
        q1 = filing(
            period_start=date(2026, 4, 1), period_end=date(2026, 6, 30),
            ytd_start=date(2026, 4, 1), ytd_end=date(2026, 6, 30),
            bs_date=date(2026, 6, 30), cf_capex=100.0,
        )
        q2 = filing(
            period_start=date(2026, 7, 1), period_end=date(2026, 9, 30),
            ytd_start=date(2026, 4, 1), ytd_end=date(2026, 9, 30),
            bs_date=date(2026, 9, 30), cf_capex=260.0,
        )
        rows = filing_rows_from_filings("TESTCO", [q2, q1])
        cashflows = [r for r in rows if r["statement"] == "cash_flow"]
        self.assertEqual([r["data"]["capex"] for r in cashflows], [100.0, 160.0])

    def test_maps_march_year_end_annual_income_and_cashflow(self):
        annual = filing(
            period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
            ytd_start=date(2025, 4, 1), ytd_end=date(2026, 3, 31),
            bs_date=date(2026, 3, 31),
            ytd_revenue=5000.0, ytd_pat=450.0, cf_capex=300.0,
            bs_total_assets=12000.0,
        )
        rows = filing_rows_from_filings("TESTCO", [annual])
        annual_income = next(r for r in rows if r["statement"] == "income" and r["period_type"] == "annual")
        annual_cash = next(r for r in rows if r["statement"] == "cash_flow" and r["period_type"] == "annual")
        annual_balance = next(r for r in rows if r["statement"] == "balance_sheet" and r["period_type"] == "annual")
        self.assertEqual(annual_income["data"]["revenue"], 5000.0)
        self.assertEqual(annual_cash["data"]["capex"], 300.0)
        self.assertEqual(annual_balance["data"]["total_assets"], 12000.0)

    def test_missing_values_are_not_zero_filled(self):
        rows = filing_rows_from_filings("TESTCO", [filing(q_revenue=100.0)])
        self.assertNotIn("pat", next(r for r in rows if r["statement"] == "income")["data"])


if __name__ == "__main__":
    unittest.main()
