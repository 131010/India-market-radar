import unittest
from unittest.mock import Mock
from scripts.diagnose_bse_financials import inspect_feed, _safe_bse_url

class BSEFinancialDiagnosticTests(unittest.TestCase):
    def test_rss_item_and_xml_attachment(self):
        feed=b'<?xml version="1.0"?><rss><channel><item><title>RELIANCE Integrated Filing</title><link>https://www.bseindia.com/XBRLFILES/test.html</link></item></channel></rss>'
        xml=b'<?xml version="1.0"?><xbrl xmlns="urn:test"></xbrl>'
        s=Mock(); s.get.side_effect=[Mock(content=feed,headers={"Content-Type":"application/rss+xml"},raise_for_status=Mock()),Mock(content=xml,status_code=200,ok=True,headers={"Content-Type":"application/xml"})]
        r=inspect_feed(s,"RELIANCE"); self.assertEqual(r["feed_items"],1); self.assertTrue(r["xbrl_probe"]["looks_like_xml"])
    def test_atom_entry_link_href(self):
        feed=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>ABC Ltd result</title><link href="https://www.bseindia.com/result.html"/></entry></feed>'
        s=Mock(); s.get.return_value=Mock(content=feed,headers={"Content-Type":"application/atom+xml"},raise_for_status=Mock())
        r=inspect_feed(s,"ABC"); self.assertEqual(r["matched_items"],1)
    def test_reports_unexpected_xml_shape(self):
        s=Mock(); s.get.return_value=Mock(content=b"<response><status>blocked</status></response>",status_code=200,headers={"Content-Type":"application/xml"},raise_for_status=Mock())
        with self.assertRaisesRegex(RuntimeError,"children"): inspect_feed(s)
    def test_rejects_untrusted_host(self): self.assertFalse(_safe_bse_url("https://example.com/evil.xml"))

if __name__=="__main__": unittest.main()
