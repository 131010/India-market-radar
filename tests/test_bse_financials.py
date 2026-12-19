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
