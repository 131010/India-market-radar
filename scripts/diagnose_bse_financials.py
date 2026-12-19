"""Read-only probe of BSE's public Integrated Financial Results RSS feed."""
import argparse, sys, xml.etree.ElementTree as ET
from urllib.parse import urlparse
import requests

FEED_URL="https://www.bseindia.com/Data/XML/FinancialResultsFeed.aspx"
TIMEOUT=(8,25)
HEADERS={"User-Agent":"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36","Accept":"application/rss+xml, application/xml, text/xml, */*","Accept-Language":"en-US,en;q=0.9","Origin":"https://www.bseindia.com","Referer":"https://www.bseindia.com/"}

def _safe_bse_url(url):
    p=urlparse(url); host=(p.hostname or "").lower()
    return p.scheme=="https" and (host=="bseindia.com" or host.endswith(".bseindia.com"))

def _local_name(tag):
    return tag.rsplit("}",1)[-1].split(":")[-1].lower()

def inspect_feed(session,symbol=None,limit=5):
    response=session.get(FEED_URL,headers=HEADERS,timeout=TIMEOUT); response.raise_for_status()
    ctype=response.headers.get("Content-Type","")
    try: root=ET.fromstring(response.content)
    except ET.ParseError as exc: raise RuntimeError(f"BSE response is not XML; http={response.status_code}, content_type={ctype!r}") from exc
    items=[n for n in root.iter() if _local_name(n.tag) in {"item","entry"}]
    if not items:
        children=[_local_name(n.tag) for n in list(root)[:12]]
        preview=" ".join("".join(root.itertext()).split())[:240]
        raise RuntimeError(f"Valid XML but no RSS item/Atom entry; http={response.status_code}, content_type={ctype!r}, root={_local_name(root.tag)!r}, children={children!r}, preview={preview!r}")
    query=(symbol or "").strip().upper(); candidates=[]
    for item in items:
        fields={}
        for child in list(item):
            name=_local_name(child.tag); value=(child.text or "").strip()
            if name=="link" and not value: value=child.attrib.get("href","").strip()
            fields[name]=value
        if query and query not in " ".join(fields.values()).upper(): continue
        link=fields.get("link","")
        if link and _safe_bse_url(link): candidates.append((fields,link))
    if not candidates: return {"feed_items":len(items),"matched_items":0,"symbol_filter":query or None,"samples":[],"xbrl_probe":"No matching item with trusted BSE link."}
    samples=[{"title":f.get("title","")[:220],"pubDate":f.get("pubdate",f.get("published","")),"link":u} for f,u in candidates[:max(1,limit)]]
    link=candidates[0][1]; xml_url=link[:-5]+".xml" if link.lower().endswith(".html") else link
    probe={"url":xml_url,"status":None,"content_type":None,"bytes":0,"looks_like_xml":False}
    try:
        doc=session.get(xml_url,headers=HEADERS,timeout=TIMEOUT); probe.update(status=doc.status_code,content_type=doc.headers.get("Content-Type",""),bytes=len(doc.content))
        prefix=doc.content[:2048].lstrip().lower()
        probe["looks_like_xml"]=doc.ok and (prefix.startswith(b"<?xml") or b":xbrl" in prefix or b"<xbrl" in prefix)
    except requests.RequestException as exc: probe["error_type"]=type(exc).__name__
    return {"feed_items":len(items),"matched_items":len(candidates),"symbol_filter":query or None,"samples":samples,"xbrl_probe":probe}

def main():
    p=argparse.ArgumentParser(); p.add_argument("--symbol",default=""); p.add_argument("--limit",type=int,default=5); a=p.parse_args()
    with requests.Session() as s:
        try: result=inspect_feed(s,a.symbol,a.limit)
        except Exception as exc: print(f"BSE diagnostic failed: {type(exc).__name__}: {str(exc)[:700]}",file=sys.stderr); raise SystemExit(1)
    print("BSE public financial-results feed diagnostic")
    for k,v in result.items(): print(f"{k}: {v}")
    probe=result.get("xbrl_probe",{})
    if isinstance(probe,dict) and probe.get("looks_like_xml"): print("RESULT: Feed and XBRL reachable; parser/mapping validation remains.")
    elif result.get("matched_items")==0: print("RESULT: Feed reachable but no matching entry.")
    else: print("RESULT: Feed reachable but XBRL XML not confirmed."); raise SystemExit(2)

if __name__=="__main__": main()
