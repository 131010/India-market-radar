import unittest

from scripts.bse_xbrl_mapping import parse_xbrl_rows


XML = b"""<xbrl xmlns="urn:bse" xmlns:xbrli="http://www.xbrl.org/2003/instance">
  <xbrli:context id="q"><xbrli:entity><xbrli:identifier>500325</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="ytd"><xbrli:entity><xbrli:identifier>500325</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2026-04-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="annual"><xbrli:entity><xbrli:identifier>500325</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>2026-03-31</xbrli:endDate></xbrli:period></xbrli:context>
  <xbrli:context id="instant"><xbrli:entity><xbrli:identifier>500325</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:context id="instant_annual"><xbrli:entity><xbrli:identifier>500325</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:instant>2026-03-31</xbrli:instant></xbrli:period></xbrli:context>
  <xbrli:unit id="INR"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit>
  <RevenueFromOperations contextRef="q" unitRef="INR" decimals="0">120</RevenueFromOperations>
  <RevenueFromOperations contextRef="ytd" unitRef="INR" decimals="0">220</RevenueFromOperations>
  <ProfitLoss contextRef="q" unitRef="INR" decimals="0">15</ProfitLoss>
  <CashFlowsFromUsedInOperatingActivities contextRef="q" unitRef="INR" decimals="0">30</CashFlowsFromUsedInOperatingActivities>
  <RevenueFromOperations contextRef="annual" unitRef="INR" decimals="0">800</RevenueFromOperations>
  <Assets contextRef="instant" unitRef="INR" decimals="0">1000</Assets>
  <Assets contextRef="instant_annual" unitRef="INR" decimals="0">900</Assets>
</xbrli:xbrl>"""


class BSEXBRLMappingTests(unittest.TestCase):
    def test_maps_quarterly_annual_and_instant_facts(self):
        result = parse_xbrl_rows(
            XML, "RELIANCE", "Unaudited | Standalone",
            "https://www.bseindia.com/XBRLFILES/example.xml",
            fetched_at="2026-12-19T00:00:00+00:00",
        )
        rows = result["rows"]
        income_q = next(r for r in rows if r["statement"] == "income" and r["period_type"] == "quarterly")
        income_a = next(r for r in rows if r["statement"] == "income" and r["period_type"] == "annual")
        balance_q = next(r for r in rows if r["statement"] == "balance_sheet" and r["period_end"] == "2026-09-30")
        balance_a = next(r for r in rows if r["statement"] == "balance_sheet" and r["period_type"] == "annual")
        cash_q = next(r for r in rows if r["statement"] == "cash_flow")
        self.assertEqual(income_q["data"], {"revenue": 120.0, "profit_after_tax": 15.0})
        self.assertEqual(income_a["data"], {"revenue": 800.0})
        self.assertEqual(balance_q["data"], {"total_assets": 1000.0})
        self.assertEqual(balance_a["data"], {"total_assets": 900.0})
        self.assertEqual(cash_q["data"], {"operating_cash_flow": 30.0})
        self.assertEqual(income_q["basis"], "bse_standalone")
        self.assertEqual(income_q["currency"], "INR")

    def test_does_not_mislabel_half_year_ytd_as_quarterly(self):
        result = parse_xbrl_rows(XML, "ABC", "Standalone", "https://example.test/a.xml")
        revenue_rows = [r for r in result["rows"] if r["statement"] == "income" and r["period_end"] == "2026-09-30"]
        self.assertEqual(len(revenue_rows), 1)
        self.assertEqual(revenue_rows[0]["data"]["revenue"], 120.0)

    def test_requires_explicit_basis(self):
        result = parse_xbrl_rows(XML, "ABC", "Financial Results", "https://example.test/a.xml")
        self.assertEqual(result["rows"], [])
        self.assertIn("basis", result["reason"])


if __name__ == "__main__":
    unittest.main()
