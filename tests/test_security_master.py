import io, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import load_security_master as m

class Response:
    def __init__(self, status_code, text=""):
        self.status_code, self.text = status_code, text
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

class Session:
    def __init__(self, equity_codes):
        self.headers = {}
        self.equity_codes = iter(equity_codes)
        self.calls = []
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs.get("headers", {})))
        if url in (m.NSE_HOME, m.NSE_REPORTS):
            return Response(200, "NSE")
        if url == m.EQUITY_URL:
            return next(self.equity_codes)
        if url == m.SME_EQUITY_URL:
            return Response(200, "SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER\\nSMECO,SME COMPANY,SM,INE000B01000\\n")
        return Response(404)

csv = "SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER\nABC,ABC LIMITED,EQ,INE000A01000\n"
original = m.requests.Session
try:
    session = Session([Response(403), Response(200, csv)])
    m.requests.Session = lambda: session
    frame, source, live = m.load_equity_list("universe.csv")
    assert source == "nse_equity_and_sme" and live and set(frame["SYMBOL"]) == {"ABC", "SMECO"}
    assert any(url == m.NSE_HOME for url, _ in session.calls)
    assert any(url == m.EQUITY_URL and headers.get("Referer") == m.NSE_REPORTS for url, headers in session.calls)
    assert any(url == m.SME_EQUITY_URL and headers.get("Referer") == m.NSE_REPORTS for url, headers in session.calls)
    rows = m.build_rows(frame, {}, "now", source)
    assert {row["master_source"] for row in rows} == {"nse_equity_l", "nse_sme_equity_l"}
    print("PASS main-board and SME masters are combined with source provenance")
    print("PASS security master refreshes NSE session after HTTP 403")
    print("PASS security master archive request sends NSE referer")
finally:
    m.requests.Session = original
print("ALL SECURITY MASTER TESTS PASSED")
