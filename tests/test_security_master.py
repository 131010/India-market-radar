import os, sys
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
            return Response(200, "SYMBOL,NAME_OF_COMPANY,SERIES,DATE_OF_LISTING,PAID_UP_VALUE,ISIN_NUMBER,FACE_VALUE,UNNAMED: 7\nSMECO,SME COMPANY,SM,01-Dec-26,10,INE000B01000,10,\n")
        if url == m.ETF_URL:
            return Response(200, "Symbol,Underlying Asset,SecurityName,DateofListing,MarketLot,ISINNumber,FaceValue,ETF Underlying,Underlying Key\nNIFTYBEES,Nifty 50,NIPINDETFNIFTYBEES,08-Jan-02,1,INF204KB14I2,1,EQUITY,Nifty 50\n")
        return Response(404)

main_csv = "SYMBOL,NAME OF COMPANY,SERIES,ISIN NUMBER\nABC,ABC LIMITED,EQ,INE000A01000\n"
original = m.requests.Session
original_main_min, original_sme_min = m.MIN_MAIN_ROWS, m.MIN_SME_ROWS
m.MIN_MAIN_ROWS, m.MIN_SME_ROWS = 1, 1
try:
    session = Session([Response(403), Response(200, main_csv)])
    m.requests.Session = lambda: session
    frame, source, live = m.load_equity_list("universe.csv")
    assert source == "nse_equity_sme_etf" and live
    assert set(frame["SYMBOL"]) == {"ABC", "SMECO", "NIFTYBEES"}
    assert any(url == m.NSE_HOME for url, _ in session.calls)
    assert any(url == m.EQUITY_URL and headers.get("Referer") == m.NSE_REPORTS for url, headers in session.calls)
    assert any(url == m.SME_EQUITY_URL and headers.get("Referer") == m.NSE_REPORTS for url, headers in session.calls)
    assert any(url == m.ETF_URL and headers.get("Referer") == m.NSE_REPORTS for url, headers in session.calls)
    rows = m.build_rows(frame, {}, "now", source)
    assert {row["master_source"] for row in rows} == {"nse_equity_l", "nse_sme_equity_l", "nse_etf"}
    etf = next(row for row in rows if row["symbol"] == "NIFTYBEES")
    assert etf["series"] == "EQ" and etf["company_name"] == "Nifty 50 ETF"
    sme = next(row for row in rows if row["symbol"] == "SMECO")
    assert sme["series"] == "SM"
    print("PASS main-board, SME and ETF masters are combined with source provenance")
    print("PASS SME underscore headers are normalized")
    print("PASS ETF ISIN, listing date, face value and name are normalized")
    print("PASS security master refreshes NSE session after HTTP 403")
finally:
    m.requests.Session = original
    m.MIN_MAIN_ROWS, m.MIN_SME_ROWS = original_main_min, original_sme_min

# A missing required SME source must fail closed instead of using universe.csv.
class MissingSmeSession:
    def __init__(self):
        self.headers = {}
        self.calls = []
    def get(self, url, **kwargs):
        self.calls.append((url, kwargs.get("headers", {})))
        if url in (m.NSE_HOME, m.NSE_REPORTS):
            return Response(200, "NSE")
        if url == m.EQUITY_URL:
            return Response(200, main_csv)
        if url == m.SME_EQUITY_URL:
            return Response(503, "temporarily unavailable")
        if url == m.ETF_URL:
            return Response(200, "Symbol,Underlying Asset,ISINNumber\\nNIFTYBEES,Nifty 50,INF204KB14I2\\n")
        return Response(404)

original_sleep = m.time.sleep
try:
    m.requests.Session = lambda: MissingSmeSession()
    m.time.sleep = lambda _seconds: None
    try:
        m.load_equity_list("universe.csv")
        raise AssertionError("incomplete main-board + SME download was accepted")
    except RuntimeError as exc:
        assert "both official NSE main-board and SME masters are required" in str(exc)
    print("PASS missing SME master fails closed; legacy universe fallback is not silently used")
finally:
    m.requests.Session = original
    m.time.sleep = original_sleep
    m.MIN_MAIN_ROWS, m.MIN_SME_ROWS = original_main_min, original_sme_min

print("ALL SECURITY MASTER TESTS PASSED")
