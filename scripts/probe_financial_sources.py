"""Probe which free sources return company financials from GitHub's servers.
Run via the 'Probe financial sources' workflow (manual). Writes a report to the Actions summary; changes nothing."""
import os, time, requests

SYMS = ["TCS", "RELIANCE", "HDFCBANK", "TATASTEEL", "KELLTONTEC"]
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"}
rows = []
def add(src, what, ok, detail):
    rows.append((src, what, "OK" if ok else "FAIL", str(detail)[:140]))

try:
    import yfinance as yf
    for s in SYMS:
        try:
            t = yf.Ticker(s + ".NS")
            for label, df in (("income annual", t.income_stmt), ("balance annual", t.balance_sheet), ("cashflow annual", t.cashflow), ("income quarterly", t.quarterly_income_stmt)):
                n = 0 if df is None else df.shape[1]
                add("Yahoo", f"{s} {label}", n > 0, f"{n} periods" + (f", {df.columns.min().date()} to {df.columns.max().date()}" if n else ""))
        except Exception as e:
            add("Yahoo", s, False, e)
        time.sleep(1)
except Exception as e:
    add("Yahoo", "import yfinance", False, e)

try:
    se = requests.Session()
    se.headers.update(UA)
    r = se.get("https://www.nseindia.com", timeout=20)
    add("NSE", "homepage", r.ok, r.status_code)
    for s in SYMS[:3]:
        r = se.get("https://www.nseindia.com/api/corporates-financial-results",
                   params={"index": "equities", "symbol": s, "period": "Quarterly"},
                   headers={"Referer": "https://www.nseindia.com/companies-listing/corporate-filings-financial-results"}, timeout=25)
        n = len(r.json()) if r.ok and r.text.strip().startswith("[") else "-"
        add("NSE", f"{s} financial results", r.ok and n != "-", f"HTTP {r.status_code}, {n} filings")
except Exception as e:
    add("NSE", "request", False, e)

for name, url in (("homepage", "https://www.bseindia.com/"), ("api host", "https://api.bseindia.com/BseIndiaAPI/api/")):
    try:
        r = requests.get(url, headers=UA, timeout=20)
        add("BSE", name, r.status_code < 400, f"HTTP {r.status_code}")
    except Exception as e:
        add("BSE", name, False, e)

md = "## Financial source probe\\n\\n| Source | Check | Result | Detail |\\n|---|---|---|---|\\n" + "\\n".join("| " + " | ".join(x) + " |" for x in rows)
print(md)
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        f.write(md + "\\n")
