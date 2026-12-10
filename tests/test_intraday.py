import os, sys, types, tempfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
for name in ("yfinance","supabase"): sys.modules[name]=types.ModuleType(name)
sys.modules["yfinance"].download=lambda **k:None
sys.modules["supabase"].create_client=lambda *a,**k:None
import pandas as pd
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),"..","scripts"))
import yahoo_intraday as y
ok=[]
def check(name,cond): ok.append(bool(cond)); print(("PASS " if cond else "FAIL "),name)
tmp=tempfile.mkdtemp(); os.chdir(tmp)
open("nifty500.csv","w").write("Company Name,Industry,Symbol\nTCS,IT,TCS\nInfosys,IT,INFY\nUnknown Co,X,ZZZNOTKNOWN\n")
check("radar plus Nifty 500 universe",y.intraday_universe({"TCS"})==["INFY","TCS","ZZZNOTKNOWN"])
check("tracked-only mode",y.intraday_universe({"TCS"},mode="tracked")==["TCS"])
check("missing Nifty file falls back to tracked",y.intraday_universe({"TCS"},nifty500_path="missing.csv")==["TCS"])
IST=ZoneInfo("Asia/Kolkata")
day=(datetime.now(IST)-timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
idx=pd.DatetimeIndex([day.replace(hour=h,minute=m) for h,m in ((9,0),(9,15),(9,30),(15,30),(15,45))])
frame=pd.DataFrame({"Open":100.,"High":101.,"Low":99.,"Close":100.5,"Volume":1000.},index=idx)
rows=y.prepare_rows("TCS",frame,datetime.now().astimezone())
check("bar filtering keeps 09:15 through 15:30 only",len(rows)==3)
check("provider and delay are explicitly unverified",all(r["provider"]=="yahoo_finance_unofficial" and r["delay_minutes"]==0 for r in rows))
class Q:
    def __init__(self,db): self.db=db
    def delete(self): return self
    def lt(self,k,v): self.db.deleted=(k,v); return self
    def execute(self):
        if self.db.fail: raise RuntimeError("blocked")
class DB:
    def __init__(self,fail=False): self.fail=fail; self.deleted=None
    def table(self,n): return Q(self)
os.environ.pop("INTRADAY_RETENTION_DAYS",None)
db=DB(); y.purge_old_bars(db)
cut=datetime.fromisoformat(db.deleted[1])
check("default retention is 30 days",abs((datetime.now().astimezone()-cut).days-30)<=1)
db=DB(); y.purge_old_bars(db,days=0); check("retention zero disables deletion",db.deleted is None)
db=DB(fail=True); y.purge_old_bars(db); check("cleanup failure is non-fatal",True)
print("ALL INTRADAY TESTS PASSED" if all(ok) else f"FAILED: {ok.count(False)} checks")
