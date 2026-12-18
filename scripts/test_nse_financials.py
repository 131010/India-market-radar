import unittest
from datetime import date
from types import SimpleNamespace

from scripts.nse_financials import annual_rows_from_filings


class AnnualRowsTests(unittest.TestCase):
    def test_maps_full_year_income_and_balance_sheet_without_zero_filling(self):
        filing = SimpleNamespace(
            period_end=date(2026, 3, 31),
            ytd_end=date(2026, 3, 31),
            bs_date=date(2026, 3, 31),
            is_consolidated=True,
            xbrl_url="https://nsearchives.nseindia.com/example.xml",
            ytd_revenue=123.0,
            ytd_pat=9.0,
            ytd_depreciation=None,
            bs_total_assets=500.0,
            bs_equity=250.0,
            cf_capex=22.0,
        )
        rows = annual_rows_from_filings("RELIANCE", [filing], "2026-12-18T00:00:00+00:00")
        by_statement = {row["statement"]: row for row in rows}
        self.assertEqual(set(by_statement), {"income", "balance_sheet", "cash_flow"})
        self.assertEqual(by_statement["income"]["data"], {"revenue": 123.0, "pat": 9.0})
        self.assertEqual(by_statement["income"]["basis"], "nse_consolidated")
        self.assertEqual(by_statement["balance_sheet"]["data"]["total_assets"], 500.0)
        self.assertEqual(by_statement["cash_flow"]["data"]["capex"], 22.0)

    def test_ignores_non_march_filings_for_annual_period(self):
        filing = SimpleNamespace(
            period_end=date(2025, 12, 31), ytd_end=date(2025, 12, 31),
            bs_date=date(2025, 12, 31), is_consolidated=False,
        )
        self.assertEqual(annual_rows_from_filings("RELIANCE", [filing]), [])

    def test_does_not_convert_missing_facts_to_zero(self):
        filing = SimpleNamespace(
            period_end=date(2025, 3, 31), ytd_end=date(2025, 3, 31),
            bs_date=date(2025, 3, 31), is_consolidated=False,
            ytd_revenue=None, ytd_pat=0.0,
        )
        rows = annual_rows_from_filings("RELIANCE", [filing])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["data"], {"pat": 0.0})


if __name__ == "__main__":
    unittest.main()
