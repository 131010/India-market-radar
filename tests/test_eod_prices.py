import io, sys, zipfile, types, os, re
from datetime import date
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'scripts'))
import pandas as pd, requests
import collect_eod_prices as c, mdlib

D = date(2026, 12, 8)
def syn(n=1500, fmt="udiff", day=D, bad=0, series="EQ", extra=None):
    rows = []
    for i in range(n):
        o=100+i; h=o+5; l=o-5; cl=o+1; v=1000+i
        if i < bad: h,l=l,h
        rows.append((f"S{i:04d}",series,o,h,l,cl,v))
    rows += (extra or [])
    if fmt == "udiff":
        return "TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,TtlTradgVol\n" + "\n".join(
            f"{day.isoformat()},{day.isoformat()},CM,NSE,STK,1,INE000A00000,{s},{se},{o},{h},{l},{cl},{cl},{o},{v}" for s,se,o,h,l,cl,v in rows)
    d=day.strftime("%d-%b-%Y")
    return "SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n" + "\n".join(
        f"{s}, {se}, {d}, {o}, {o}, {h}, {l}, {cl}, {cl}, {cl}, {v}, 10, 5, -, -" for s,se,o,h,l,cl,v in rows)

ok=[]
def check(name,cond): ok.append(bool(cond)); print(("PASS " if cond else "FAIL "),name)
for fmt in ("udiff","legacy"):
    f,st=c.parse_bhavcopy(syn(fmt=fmt),D); check(f"{fmt}: 1500 rows parsed",len(f)==1500 and st["invalid_rows"]==0)
f,st=c.parse_bhavcopy(syn(series="SZ"),D); check("SME SZ series retained",len(f)==1500 and set(f["series"])=={"SZ"})
f,st=c.parse_bhavcopy(syn(bad=30),D); check("2% invalid rows dropped",len(f)==1470 and st["invalid_rows"]==30)
try: c.parse_bhavcopy(syn(bad=200),D); check("13% invalid rows rejected",False)
except c.ValidationError: check("13% invalid rows rejected",True)
try: c.parse_bhavcopy(syn(n=300),D); check("short file rejected",False)
except c.ValidationError: check("short file rejected",True)
try: c.parse_bhavcopy(syn(day=date(2026,12,7)),D); check("wrong date rejected",False)
except c.FormatError: check("wrong date rejected",True)
try: c.parse_bhavcopy("A,B,C\n1,2,3",D); check("unknown format rejected",False)
except c.FormatError as e: check("unknown format reports headers","headers" in str(e))
mixed=syn(extra=[("S0001","BE",1,2,.5,1,5),("GSEC","GS",100,101,99,100,10),("BOND","N1",100,101,99,100,10)])
f,st=c.parse_bhavcopy(mixed,D); row=f[f.symbol=="S0001"].iloc[0]
check("EQ duplicate retained, non-equity series excluded",row["series"]=="EQ" and "GSEC" not in set(f.symbol) and "BOND" not in set(f.symbol))
rows,unk=c.to_rows(f.head(3),D,{"S0000","S0001"},"t")
check("unknown symbols skipped; adjusted_close null",len(rows)==2 and len(unk)==1 and isinstance(rows[0]["volume"],int) and rows[0]["adjusted_close"] is None)
try: c.validate_universe(["UNKNOWN"],strict=True); check("strict universe rejects unknown symbols",False)
except c.ValidationError: check("strict universe rejects unknown symbols",True)
c.validate_universe(["UNKNOWN"],strict=False); check("non-strict universe keeps backward compatibility",True)
check("target_days skips weekends",[d.isoformat() for d in c.target_days(date(2026,12,9),7)]==["2026-12-09","2026-12-08","2026-12-07","2026-12-04","2026-12-03"])
class R:
    def __init__(s,code=200,content=b"",text=""): s.status_code,s.content=code,content or text.encode()
class S:
    def __init__(s,script): s.script,s.calls=script,[]
    def get(s,url,**k):
        s.calls.append(url); v=s.script(url,len(s.calls))
        if isinstance(v,Exception): raise v
        return v
def zipped(text):
    b=io.BytesIO(); z=zipfile.ZipFile(b,"w"); z.writestr("BhavCopy.csv",text); z.close(); return b.getvalue()
fmt,text=c.fetch_bhavcopy(S(lambda u,n:R(404) if "cm/Bhav" in u else R(200,text=syn(fmt="legacy"))),D)
check("UDiFF 404 falls back to legacy",fmt=="legacy" and "SYMBOL" in text)
fmt,text=c.fetch_bhavcopy(S(lambda u,n:R(200,content=zipped(syn()))),D)
check("UDiFF zip unpacked",fmt=="udiff" and "TckrSymb" in text)
check("both 404 means no file",c.fetch_bhavcopy(S(lambda u,n:R(404)),D)==(None,None))
for label,resp in (("403",R(403)),("HTML",R(200,text="<html>Access Denied</html>")),("connection",requests.ConnectionError())):
    try: c.fetch_bhavcopy(S(lambda u,n,r=resp:r),D); check(label+" raises",False)
    except c.FetchError: check(label+" raises",True)
c.time.sleep=lambda s:None
s5=S(lambda u,n:R(500) if n==1 else R(200,content=zipped(syn())))
fmt,_=c.fetch_bhavcopy(s5,D); check("500 retried",fmt=="udiff" and len(s5.calls)==2)

class CookieS:
    def __init__(self): self.headers={}; self.warmed=False; self.calls=[]
    def get(self,url,**kwargs):
        self.calls.append((url,kwargs.get("headers",{})))
        if url == c.NSE_HOME:
            self.warmed=True
            return R(200,text="NSE home")
        if "nsearchives.nseindia.com" in url and self.warmed:
            return R(200,content=zipped(syn()))
        if "nsearchives.nseindia.com" in url:
            return R(403)
        return R(404)
cs=CookieS()
fmt,_=c.fetch_bhavcopy(cs,D)
check("403 triggers NSE session refresh and retry",fmt=="udiff" and any(url==c.NSE_HOME for url,_ in cs.calls))
check("archive request uses NSE referer",any("nsearchives.nseindia.com" in url and headers.get("Referer")==c.NSE_REPORTS for url,headers in cs.calls))

print("ALL EOD PARSER TESTS PASSED" if all(ok) else f"FAILED: {ok.count(False)} checks")
