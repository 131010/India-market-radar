"""Read-only BSE Integrated Filing RSS/XBRL pilot.

Discovers official Integrated Filing instances, downloads the plain XML instance,
and inventories contexts/facts. It deliberately does not normalize or write data:
taxonomy mapping must be validated before any production ingestion.
"""
import argparse
from datetime import datetime, timezone
from urllib.parse import urlparse, urlunparse
import xml.etree.ElementTree as ET

import requests

RSS_URL = "https://www.bseindia.com/Data/XML/FinancialResultsFeed.aspx"
TIMEOUT = (8, 30)
MAX_INSTANCE_BYTES = 15 * 1024 * 1024
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
}


def _local(tag):
    return tag.rsplit("}", 1)[-1].split(":")[-1]


def _text(parent, name):
    for child in list(parent):
        if _local(child.tag).lower() == name.lower():
            return (child.text or "").strip()
    return ""


def parse_feed(content, limit=5):
    """Parse RSS or Atom without assuming one fixed namespace."""
    root = ET.fromstring(content)
    records = []
    for node in root.iter():
        if _local(node.tag).lower() not in ("item", "entry"):
            continue
        title = _text(node, "title")
        link = _text(node, "link")
        if not link:
            for child in list(node):
                if _local(child.tag).lower() == "link":
                    link = child.attrib.get("href", "")
                    if link:
                        break
        records.append({
            "title": title,
            "link": link.strip(),
            "published": _text(node, "pubDate") or _text(node, "published") or _text(node, "updated"),
            "guid": _text(node, "guid") or _text(node, "id"),
            "description": _text(node, "description") or _text(node, "summary"),
        })
        if len(records) >= max(1, min(int(limit), 20)):
            break
    return records


def xbrl_instance_url(human_url):
    """Resolve BSE's RSS HTML/iXBRL item to its sibling plain XML instance."""
    parsed = urlparse(human_url or "")
    if parsed.scheme != "https" or parsed.hostname != "www.bseindia.com":
        return None
    if not parsed.path.startswith("/XBRLFILES/IFIndasDuplicateUploadDocument/"):
        return None
    if not parsed.path.lower().endswith((".html", ".htm", ".xml")):
        return None
    path = parsed.path.rsplit(".", 1)[0] + ".xml"
    return urlunparse(("https", "www.bseindia.com", path, "", parsed.query, ""))


def inspect_xbrl_instance(content):
    """Return a transparent inventory; no taxonomy-dependent financial mapping."""
    root = ET.fromstring(content)
    contexts = []
    units = []
    facts = []
    for element in root.iter():
        name = _local(element.tag)
        if name == "context":
            period = {}
            for child in element.iter():
                child_name = _local(child.tag)
                if child_name in ("instant", "startDate", "endDate") and child.text:
                    period[child_name] = child.text.strip()
            contexts.append({"id": element.attrib.get("id"), "period": period})
        elif name == "unit":
            units.append(element.attrib.get("id"))
        elif "}" in element.tag and name not in ("schemaRef", "context", "unit"):
            value = (element.text or "").strip()
            if value and element.attrib.get("contextRef"):
                facts.append({
                    "name": name,
                    "value": value[:100],
                    "context_ref": element.attrib.get("contextRef"),
                    "unit_ref": element.attrib.get("unitRef"),
                    "decimals": element.attrib.get("decimals"),
                })
    return {
        "root": _local(root.tag),
        "contexts": contexts,
        "context_count": len(contexts),
        "unit_count": len(units),
        "fact_count": len(facts),
        "fact_samples": facts[:35],
        "fact_names_sample": sorted({fact["name"] for fact in facts})[:80],
    }


def run(session, limit=5):
    response = session.get(RSS_URL, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    records = parse_feed(response.content, limit=limit)
    results = []
    for record in records:
        instance_url = xbrl_instance_url(record["link"])
        item = {**record, "instance_url": instance_url}
        if not instance_url:
            item["result"] = "no_supported_xbrl_link"
            results.append(item)
            continue
        try:
            document = session.get(instance_url, headers=HEADERS, timeout=TIMEOUT)
            item["http_status"] = document.status_code
            document.raise_for_status()
            if len(document.content) > MAX_INSTANCE_BYTES:
                item["result"] = "instance_over_size_limit"
            else:
                inventory = inspect_xbrl_instance(document.content)
                item["result"] = "xbrl_xml_parsed"
                item["inventory"] = inventory
        except Exception as exc:
            item["result"] = "download_or_parse_error"
            item["error_type"] = type(exc).__name__
            item["error"] = str(exc)[:200]
        results.append(item)
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "feed_http_status": response.status_code,
        "feed_records_checked": len(records),
        "xbrl_instances_parsed": sum(r.get("result") == "xbrl_xml_parsed" for r in results),
        "records": results,
        "database_writes": 0,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    with requests.Session() as session:
        result = run(session, args.limit)
    print("BSE Integrated Filing XBRL pilot (read-only)")
    for key, value in result.items():
        print(f"{key}: {value}")
    if result["feed_records_checked"] == 0:
        print("outcome: empty_feed (valid HTTP response; no filings currently exposed by the RSS snapshot)")
        return
    if result["xbrl_instances_parsed"] == 0:
        raise SystemExit("Feed contained records, but no BSE Integrated Filing XBRL instances could be parsed")
    print("outcome: xbrl_instances_parsed")


if __name__ == "__main__":
    main()
