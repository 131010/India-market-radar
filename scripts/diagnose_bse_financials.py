"""Read-only probe of BSE's public Integrated Financial Results RSS feed.

This deliberately does not write to Supabase or alter the existing Yahoo/NSE
refresh pipeline. It checks whether BSE currently exposes a recent XBRL
instance that a future, separately tested ingestion adapter could parse.
"""
import argparse
import sys
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import requests

FEED_URL = "https://www.bseindia.com/Data/XML/FinancialResultsFeed.aspx"
TIMEOUT = (8, 25)
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Origin": "https://www.bseindia.com",
    "Referer": "https://www.bseindia.com/",
    "sec-ch-ua": '"Chromium";v="131", "Google Chrome";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Linux"',
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}


def _safe_bse_url(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "bseindia.com" or host.endswith(".bseindia.com")
    )


def inspect_feed(session, symbol=None, limit=5):
    response = session.get(FEED_URL, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    content_type = response.headers.get("Content-Type", "")
    if "html" in content_type.lower() and "<html" in response.text[:500].lower():
        raise RuntimeError("BSE RSS endpoint returned HTML, not an RSS/XML feed")

    try:
        root = ET.fromstring(response.content)
    except ET.ParseError as exc:
        raise RuntimeError("BSE RSS response was not valid XML") from exc

    items = root.findall(".//item")
    if not items:
        items = [node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "item"]
    if not items:
        raise RuntimeError("BSE RSS feed contained no items")

    query = (symbol or "").strip().upper()
    candidates = []
    for item in items:
        fields = {
            child.tag.rsplit("}", 1)[-1]: (child.text or "").strip()
            for child in list(item)
        }
        haystack = " ".join(fields.values()).upper()
        if query and query not in haystack:
            continue
        link = fields.get("link", "")
        if link and _safe_bse_url(link):
            candidates.append((fields, link))

    if not candidates:
        return {
            "feed_items": len(items),
            "matched_items": 0,
            "symbol_filter": query or None,
            "samples": [],
            "xbrl_probe": "No matching item with a trusted BSE link in the current RSS snapshot.",
        }

    samples = []
    for fields, link in candidates[:max(1, limit)]:
        samples.append({
            "title": fields.get("title", "")[:220],
            "pubDate": fields.get("pubDate", ""),
            "link": link,
        })

    # The BSE Integrated Filing RSS uses an HTML link for the human-readable
    # view and an XML sibling for the plain XBRL instance.
    first_link = candidates[0][1]
    xml_url = first_link[:-5] + ".xml" if first_link.lower().endswith(".html") else first_link
    probe = {"url": xml_url, "status": None, "content_type": None, "bytes": 0, "looks_like_xml": False}
    if _safe_bse_url(xml_url):
        try:
            document = session.get(xml_url, headers=HEADERS, timeout=TIMEOUT)
            probe["status"] = document.status_code
            probe["content_type"] = document.headers.get("Content-Type", "")
            probe["bytes"] = len(document.content)
            prefix = document.content[:2048].lstrip().lower()
            probe["looks_like_xml"] = (
                document.ok and (prefix.startswith(b"<?xml") or b":xbrl" in prefix or b"<xbrl" in prefix)
            )
        except requests.RequestException as exc:
            probe["error_type"] = type(exc).__name__

    return {
        "feed_items": len(items),
        "matched_items": len(candidates),
        "symbol_filter": query or None,
        "samples": samples,
        "xbrl_probe": probe,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="", help="Optional company name or BSE scrip code to match in current RSS items")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    with requests.Session() as session:
        try:
            result = inspect_feed(session, args.symbol, args.limit)
        except Exception as exc:
            print(f"BSE diagnostic failed: {type(exc).__name__}: {str(exc)[:200]}", file=sys.stderr)
            raise SystemExit(1)
    print("BSE public financial-results feed diagnostic")
    for key, value in result.items():
        print(f"{key}: {value}")
    probe = result.get("xbrl_probe", {})
    if isinstance(probe, dict) and probe.get("looks_like_xml"):
        print("RESULT: BSE feed and XBRL instance download are reachable; parser/mapping validation is still required.")
    elif result.get("matched_items") == 0:
        print("RESULT: Feed reachable, but no current item matched. Retry without a symbol filter.")
    else:
        print("RESULT: Feed reachable, but a usable XBRL XML instance was not confirmed.")
        raise SystemExit(2)


if __name__ == "__main__":
    main()
