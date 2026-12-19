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


if __name__ == "__main__":
    unittest.main()
