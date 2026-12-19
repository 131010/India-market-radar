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


    def test_fetch_uses_current_in_host_and_parses_official_xbrl(self):
        from datetime import date
        from unittest.mock import patch
        import requests
        import scripts.nse_financials as nse_module
        import nse_xbrl

        class Response:
            def __init__(self, url, payload=None, content=b"", content_type="application/json"):
                self.url = url
                self.status_code = 200
                self.headers = {"Content-Type": content_type}
                self._payload = payload
                self.content = content
                self.text = content.decode("utf-8", errors="replace") if content else ""

            def raise_for_status(self):
                return None

            def json(self):
                return self._payload

        class Session:
            def __init__(self):
                self.headers = {}
                self.calls = []

            def request(self, method, url, params=None, timeout=None, allow_redirects=True):
                self.calls.append((method, url, params, timeout))
                if url.endswith("/api/integrated-filing-results"):
                    return Response(url, {"data": [{
                        "xbrl": "https://nsearchives.nseindia.com/test.xml",
                        "companyName": "Test Company Limited",
                        "seq_Id": "123",
                        "audited": "Audited",
                        "consolidated": "Consolidated",
                    }]})
                if url.endswith("test.xml"):
                    return Response(url, content=b"<xbrl/>", content_type="application/xml")
                return Response(url, content=b"<html/>", content_type="text/html")

            def close(self):
                pass

        session = Session()
        fake_filing = filing(
            period_start=date(2026, 10, 1),
            period_end=date(2026, 12, 31),
            ytd_start=date(2026, 4, 1),
            ytd_end=date(2026, 12, 31),
            bs_date=date(2026, 12, 31),
            is_consolidated=True,
            q_revenue=1234.0,
        )
        with patch.object(requests, "Session", return_value=session):
            with patch.object(nse_xbrl.FilingResult, "from_xbrl", return_value=fake_filing):
                rows, error = nse_module.fetch_nse_annual_statements(
                    "TESTCO", "Test Company Limited", "session-cookie=secret"
                )

        self.assertIsNone(error)
        self.assertTrue(rows)
        self.assertEqual(session.headers["Cookie"], "session-cookie=secret")
        page_calls = [call for call in session.calls if "corporate-integrated-filing" in call[1]]
        self.assertEqual(len(page_calls), 1)
        self.assertEqual(page_calls[0][1], "https://www.nseindia.in/companies-listing/corporate-integrated-filing")
        api_calls = [call for call in session.calls if call[1].endswith("/api/integrated-filing-results")]
        self.assertEqual(len(api_calls), 1)
        self.assertEqual(api_calls[0][1], "https://www.nseindia.in/api/integrated-filing-results")
        self.assertEqual(api_calls[0][2]["type"], "Integrated Filing- Financials")
        self.assertEqual(api_calls[0][2]["symbol"], "TESTCO")
        self.assertEqual(api_calls[0][2]["index"], "equities")
        self.assertEqual(api_calls[0][2]["period_ended"], "all")
        self.assertEqual(next(r for r in rows if r["statement"] == "income")["data"]["revenue"], 1234.0)

    def test_partial_nse_coverage_does_not_suppress_yahoo_fallback(self):
        from scripts.refresh_company_financials import missing_statement_fallback

        nse_rows = [
            {"statement": "income", "period_type": "quarterly", "provider": "NSE"},
            {"statement": "balance_sheet", "period_type": "quarterly", "provider": "NSE"},
        ]
        yahoo_rows = [
            {"statement": "income", "period_type": "quarterly", "provider": "Yahoo"},
            {"statement": "income", "period_type": "annual", "provider": "Yahoo"},
            {"statement": "balance_sheet", "period_type": "annual", "provider": "Yahoo"},
            {"statement": "cash_flow", "period_type": "quarterly", "provider": "Yahoo"},
        ]
        merged = missing_statement_fallback(nse_rows, yahoo_rows)
        self.assertEqual(len(merged), 5)
        self.assertEqual(
            [(r["statement"], r["period_type"]) for r in merged if r["provider"] == "Yahoo"],
            [("income", "annual"), ("balance_sheet", "annual"), ("cash_flow", "quarterly")],
        )

    def test_nse_missing_cookie_is_reported_without_network(self):
        import scripts.nse_financials as nse_module
        rows, error = nse_module.fetch_nse_annual_statements("TESTCO", "Test Company", "")
        self.assertEqual(rows, [])
        self.assertIn("NSE_COOKIE is not configured", error)


if __name__ == "__main__":
    unittest.main()
