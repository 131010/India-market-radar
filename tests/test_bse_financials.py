import unittest
from unittest.mock import Mock

from scripts.diagnose_bse_financials import inspect_feed


class BSEFinancialDiagnosticTests(unittest.TestCase):
    def test_discovers_item_and_probes_xml_sibling(self):
        feed = b"""<?xml version="1.0"?><rss><channel><item><title>RELIANCE Integrated Filing</title><link>https://www.bseindia.com/XBRLFILES/IFIndasDuplicateUploadDocument/test.html</link><pubDate>Fri, 18 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"""
        xml = b'<?xml version="1.0"?><xbrl xmlns="urn:test"></xbrl>'
        session = Mock()
        session.get.side_effect = [
            Mock(content=feed, text=feed.decode(), headers={"Content-Type": "application/rss+xml"}, raise_for_status=Mock()),
            Mock(content=xml, status_code=200, ok=True, headers={"Content-Type": "application/xml"}),
        ]
        result = inspect_feed(session, "RELIANCE")
        self.assertEqual(result["feed_items"], 1)
        self.assertEqual(result["matched_items"], 1)
        self.assertTrue(result["xbrl_probe"]["looks_like_xml"])
        self.assertTrue(session.get.call_args_list[1].args[0].endswith(".xml"))

    def test_rejects_untrusted_attachment_host(self):
        self.assertFalse(__import__("scripts.diagnose_bse_financials", fromlist=["_safe_bse_url"])._safe_bse_url(
            "https://example.com/evil.xml"
        ))


if __name__ == "__main__":
    unittest.main()
