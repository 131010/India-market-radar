import unittest
from datetime import date
from unittest.mock import Mock

from scripts.diagnose_bse_financials import inspect_announcements, _safe_attachment_url, API_URL


class BSEAnnouncementsDiagnosticTests(unittest.TestCase):
    def test_parses_result_rows_and_attachment(self):
        payload = {
            "Table": [{
                "SCRIP_CD": "500325",
                "SLONGNAME": "RELIANCE INDUSTRIES LTD",
                "NEWSSUB": "Financial Results",
                "DissemDT": "2026-12-18 18:00:00",
                "ATTACHMENTNAME": "500325_20261218.pdf",
            }],
            "Table1": [{"ROWCNT": 1}],
        }
        response = Mock(status_code=200, headers={"Content-Type": "application/json"})
        response.json.return_value = payload
        session = Mock()
        session.get.return_value = response
        result = inspect_announcements(session, scrip_code="500325", today=date(2026, 12, 19))
        self.assertEqual(result["rows_returned_page_1"], 1)
        self.assertEqual(result["reported_total_rows"], 1)
        self.assertEqual(result["sample_rows"][0]["scrip_code"], "500325")
        self.assertTrue(result["sample_rows"][0]["attachment_url"].endswith(".pdf"))
        self.assertEqual(session.get.call_args.kwargs["params"]["strCat"], "Result")
        self.assertEqual(session.get.call_args.kwargs["params"]["strScrip"], "500325")

    def test_rejects_unexpected_json_shape(self):
        response = Mock(status_code=200, headers={"Content-Type": "application/json"})
        response.json.return_value = {"message": "challenge"}
        session = Mock()
        session.get.return_value = response
        with self.assertRaisesRegex(RuntimeError, "Unexpected BSE JSON shape"):
            inspect_announcements(session, today=date(2026, 12, 19))

    def test_reports_non_json_response(self):
        response = Mock(status_code=200, headers={"Content-Type": "text/html"}, text="<html>challenge</html>")
        response.json.side_effect = ValueError("not json")
        session = Mock()
        session.get.return_value = response
        with self.assertRaisesRegex(RuntimeError, "did not return JSON"):
            inspect_announcements(session, today=date(2026, 12, 19))

    def test_rejects_unsafe_attachment_names(self):
        self.assertIsNone(_safe_attachment_url("../secret.pdf"))
        self.assertIsNone(_safe_attachment_url("https://evil.example/evil.pdf"))
        self.assertTrue(_safe_attachment_url("result.pdf").startswith("https://www.bseindia.com/"))



from scripts.bse_financials import parse_feed, xbrl_instance_url, inspect_xbrl_instance


class BSEIntegratedFilingTests(unittest.TestCase):
    def test_empty_rss_is_a_valid_empty_snapshot(self):
        self.assertEqual(parse_feed(b"<rss><channel></channel></rss>"), [])

    def test_parse_rss_and_atom(self):
        rss = b"""<rss><channel><item><title>Issuer result</title><link>https://www.bseindia.com/XBRLFILES/IFIndasDuplicateUploadDocument/a.html</link><pubDate>2026-12-19</pubDate></item></channel></rss>"""
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Issuer result</title><link href="https://www.bseindia.com/XBRLFILES/IFIndasDuplicateUploadDocument/b.html"/><updated>2026-12-19</updated></entry></feed>"""
        self.assertEqual(parse_feed(rss)[0]["title"], "Issuer result")
        self.assertTrue(parse_feed(atom)[0]["link"].endswith("b.html"))

    def test_html_link_maps_to_sibling_xml(self):
        url = "https://www.bseindia.com/XBRLFILES/IFIndasDuplicateUploadDocument/a.html"
        self.assertEqual(xbrl_instance_url(url), "https://www.bseindia.com/XBRLFILES/IFIndasDuplicateUploadDocument/a.xml")

    def test_rejects_untrusted_or_unexpected_links(self):
        self.assertIsNone(xbrl_instance_url("https://evil.example/a.html"))
        self.assertIsNone(xbrl_instance_url("https://www.bseindia.com/other/a.html"))
        self.assertIsNone(xbrl_instance_url("http://www.bseindia.com/XBRLFILES/IFIndasDuplicateUploadDocument/a.html"))

    def test_inventory_counts_contexts_and_facts(self):
        xml = b"""<xbrl xmlns="urn:issuer" xmlns:xbrli="http://www.xbrl.org/2003/instance"><xbrli:context id="c1"><xbrli:entity><xbrli:identifier scheme="x">500325</xbrli:identifier></xbrli:entity><xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period></xbrli:context><xbrli:unit id="INR"><xbrli:measure>iso4217:INR</xbrli:measure></xbrli:unit><Revenue contextRef="c1" unitRef="INR" decimals="0">12345</Revenue></xbrl>"""
        result = inspect_xbrl_instance(xml)
        self.assertEqual(result["context_count"], 1)
        self.assertEqual(result["fact_count"], 1)
        self.assertEqual(result["fact_samples"][0]["name"], "Revenue")


if __name__ == "__main__":
    unittest.main()


from datetime import date
from unittest.mock import Mock, patch
from scripts.bse_financials import (
    discover_announcements, inspect_pdf_attachment, _safe_attachment_url,
)


class BSEAnnouncementFallbackTests(unittest.TestCase):
    def test_discovers_result_rows_with_pagination_metadata(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            "Table": [{
                "SCRIP_CD": 500325, "SLONGNAME": "RELIANCE INDUSTRIES LTD",
                "HEADLINE": "Unaudited financial results for quarter",
                "DissemDT": "2026-12-18", "NEWSID": 123,
                "ATTACHMENTNAME": "reliance-result.pdf",
            }],
            "Table1": [{"ROWCNT": 1}],
        }
        session = Mock()
        session.get.return_value = response
        result = discover_announcements(session, limit=5, days=7, today=date(2026, 12, 19))
        self.assertEqual(result["rows_checked"], 1)
        self.assertEqual(result["reported_total_rows"], 1)
        self.assertEqual(result["records"][0]["scrip_code"], "500325")
        self.assertTrue(result["records"][0]["attachment_url"].endswith("reliance-result.pdf"))
        self.assertEqual(session.get.call_args.kwargs["params"]["strCat"], "Result")
        self.assertEqual(session.get.call_args.kwargs["params"]["strToDate"], "20261219")

    def test_rejects_unsafe_pdf_names(self):
        self.assertIsNone(_safe_attachment_url("../secret.pdf"))
        self.assertIsNone(_safe_attachment_url("https://evil.example/file.pdf"))
        self.assertTrue(_safe_attachment_url("result.pdf").startswith("https://www.bseindia.com/"))

    def test_pdf_probe_extracts_and_classifies_financial_text(self):
        response = Mock(status_code=200, content=b"%PDF-test")
        session = Mock()
        session.get.return_value = response
        reader = Mock()
        reader.pages = [Mock(extract_text=Mock(return_value="Statement of Financial Results Revenue from Operations Net Profit"))]
        with patch("scripts.bse_financials.PdfReader", return_value=reader):
            result = inspect_pdf_attachment(session, {
                "company": "Example Ltd", "subject": "Financial Results",
                "attachment_url": "https://www.bseindia.com/xml-data/corpfiling/AttachLive/result.pdf",
            })
        self.assertEqual(result["result"], "pdf_text_extracted")
        self.assertTrue(result["likely_financial_results"])
        self.assertIn("revenue from operations", result["financial_result_indicators"])


from scripts.bse_pdf_statements import (
    parse_numeric_token, extract_statement_page,
)


class BSEPDFStatementExtractionTests(unittest.TestCase):
    def test_parses_indian_grouped_and_parenthesized_values(self):
        self.assertEqual(parse_numeric_token("1,23,456.78"), 123456.78)
        self.assertEqual(parse_numeric_token("(12,345.00)"), -12345.0)
        self.assertIsNone(parse_numeric_token("—"))

    def test_extracts_income_statement_line_items(self):
        text = """
        Unaudited Standalone Financial Results
        Revenue from operations 5,757.38 4,705.33
        Other income 24.27 23.97
        Total income 5,781.65 4,681.36
        Cost of materials consumed 4,113.38 2,951.61
        Employee benefits expense 449.08 647.18
        Finance costs 82.24 9.10
        Profit before tax 300.00 250.00
        Net profit 220.00 180.00
        Basic earnings per share 2.20 1.80
        """
        result = extract_statement_page(text, 4)
        self.assertIsNotNone(result)
        self.assertEqual(result["statement"], "income")
        self.assertEqual(result["basis"], "standalone")
        self.assertGreaterEqual(result["line_item_count"], 7)
        revenue = next(x for x in result["line_items"] if x["metric"] == "revenue_from_operations")
        self.assertEqual(revenue["values"], [5757.38, 4705.33])

    def test_extracts_balance_sheet_and_cash_flow_pages(self):
        balance = """
        Consolidated Balance Sheet
        Assets 1000 900
        Total assets 1000 900
        Total liabilities 600 550
        Share capital 100 100
        Other equity 300 250
        Borrowings 200 200
        """
        cash = """
        Standalone Cash Flow Statement
        Net cash from operating activities 100 80
        Net cash used in investing activities (40) (30)
        Net cash from financing activities (20) (10)
        Cash and cash equivalents 50 40
        Total cash flow 40 40
        """
        b = extract_statement_page(balance, 7)
        c = extract_statement_page(cash, 8)
        self.assertEqual(b["statement"], "balance_sheet")
        self.assertEqual(b["basis"], "consolidated")
        self.assertEqual(c["statement"], "cash_flow")
        self.assertEqual(c["basis"], "standalone")

    def test_rejects_cover_letter_and_weak_page(self):
        cover = "Dear Sir, Please find attached the unaudited financial results for your records."
        weak = "Revenue from operations 100 90"
        self.assertIsNone(extract_statement_page(cover, 1))
        self.assertIsNone(extract_statement_page(weak, 2))
