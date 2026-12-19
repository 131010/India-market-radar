"""Read-only BSE financial filing discovery and PDF/XBRL probe.

Uses the Integrated Filing RSS for direct XBRL instances and the paginated
financial-results announcements API as a fallback discovery path. Announcement
PDFs are downloaded and text-inspected only; no database writes are performed.
"""
import argparse
from datetime import datetime, timedelta, timezone
from io import BytesIO
import re
from urllib.parse import urlparse, urlunparse
import xml.etree.ElementTree as ET

import requests
from pypdf import PdfReader
try:
    from scripts.bse_xbrl_mapping import parse_xbrl_rows
except ModuleNotFoundError:
    from bse_xbrl_mapping import parse_xbrl_rows

try:
    # Package import when loaded by tests or as a module.
    from scripts.bse_pdf_statements import extract_statement_pages
except ModuleNotFoundError:
    # Direct script execution sets scripts/ (not the repository root) on sys.path.
    from bse_pdf_statements import extract_statement_pages

RSS_URL = "https://www.bseindia.com/Data/XML/FinancialResultsFeed.aspx"
ANNOUNCEMENTS_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
ATTACHMENT_BASE = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"
TIMEOUT = (8, 30)
MAX_INSTANCE_BYTES = 15 * 1024 * 1024
MAX_PDF_BYTES = 10 * 1024 * 1024
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
}
API_HEADERS = {
    **HEADERS, "Host": "api.bseindia.com", "Origin": "https://www.bseindia.com",
    "Accept": "application/json, text/plain, */*", "Accept-Encoding": "gzip, deflate, br",
    "Sec-CH-UA": '"Google Chrome";v="155", "Chromium";v="155", "Not?A_Brand";v="99"',
    "Sec-CH-UA-Mobile": "?0", "Sec-CH-UA-Platform": '"Windows"',
    "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "same-site",
    "Cache-Control": "no-cache",
}
PDF_HEADERS = {k: v for k, v in API_HEADERS.items() if k != "Host"}
PDF_HEADERS["Sec-Fetch-Site"] = "same-origin"
RESULT_TERMS = re.compile(
    r"(financial results|revenue from operations|profit before tax|total income|"
    r"net profit|statement of profit and loss)", re.I
)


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
        title, link = _text(node, "title"), _text(node, "link")
        if not link:
            for child in list(node):
                if _local(child.tag).lower() == "link":
                    link = child.attrib.get("href", "")
                    if link:
                        break
        records.append({
            "title": title, "link": link.strip(),
            "published": _text(node, "pubDate") or _text(node, "published") or _text(node, "updated"),
            "guid": _text(node, "guid") or _text(node, "id"),
            "description": _text(node, "description") or _text(node, "summary"),
        })
        if len(records) >= max(1, min(int(limit), 20)):
            break
    return records


def xbrl_instance_url(human_url):
    """Resolve BSE RSS HTML/iXBRL item to its sibling plain XML instance."""
    parsed = urlparse(human_url or "")
    if parsed.scheme != "https" or parsed.hostname != "www.bseindia.com":
        return None
    if not parsed.path.startswith("/XBRLFILES/IFIndasDuplicateUploadDocument/"):
        return None
    if not parsed.path.lower().endswith((".html", ".htm", ".xml")):
        return None
    path = parsed.path.rsplit(".", 1)[0] + ".xml"
    return urlunparse(("https", "www.bseindia.com", path, "", parsed.query, ""))


def _safe_attachment_url(filename):
    if not filename or "/" in filename or chr(92) in filename or ".." in filename:
        return None
    parsed = urlparse(ATTACHMENT_BASE + filename)
    if parsed.scheme != "https" or parsed.hostname != "www.bseindia.com":
        return None
    return parsed.geturl()


def inspect_xbrl_instance(content):
    """Return a transparent XBRL inventory without taxonomy-dependent mapping."""
    root = ET.fromstring(content)
    contexts, units, facts = [], [], []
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
                    "name": name, "value": value[:100],
                    "context_ref": element.attrib.get("contextRef"),
                    "unit_ref": element.attrib.get("unitRef"),
                    "decimals": element.attrib.get("decimals"),
                })
    return {
        "root": _local(root.tag), "contexts": contexts, "context_count": len(contexts),
        "unit_count": len(units), "fact_count": len(facts),
        "fact_samples": facts[:35],
        "fact_names_sample": sorted({fact["name"] for fact in facts})[:80],
    }


def discover_announcements(session, limit=5, days=7, today=None):
    """Read a bounded recent result-announcement window with API pagination."""
    end = today or datetime.now(timezone.utc).date()
    start = end - timedelta(days=max(1, min(int(days), 30)))
    cap, rows, page, total = max(1, min(int(limit), 20)), [], 1, None
    while len(rows) < cap:
        params = {
            "pageno": page, "strCat": "Result",
            "strPrevDate": start.strftime("%Y%m%d"), "strScrip": "",
            "strSearch": "P", "strToDate": end.strftime("%Y%m%d"),
            "strType": "C", "subcategory": "-1",
        }
        response = session.get(ANNOUNCEMENTS_URL, params=params, headers=API_HEADERS, timeout=TIMEOUT)
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError("BSE announcements API did not return JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("Table"), list):
            raise RuntimeError("Unexpected BSE announcements API response shape")
        batch = [row for row in payload["Table"] if isinstance(row, dict)]
        if page == 1:
            table1 = payload.get("Table1") or []
            if table1 and isinstance(table1[0], dict):
                try:
                    total = int(table1[0].get("ROWCNT") or table1[0].get("rowcnt"))
                except (TypeError, ValueError):
                    total = None
        rows.extend(batch[:cap - len(rows)])
        if not batch or (total is not None and page * 50 >= total):
            break
        page += 1
    records = []
    for row in rows:
        filename = str(row.get("ATTACHMENTNAME") or "").strip()
        subject = str(row.get("HEADLINE") or row.get("NEWSSUB") or "")
        records.append({
            "scrip_code": str(row.get("SCRIP_CD") or ""),
            "company": str(row.get("SLONGNAME") or ""),
            "subject": subject[:300],
            "date": str(row.get("DissemDT") or row.get("NEWS_DT") or ""),
            "news_id": str(row.get("NEWSID") or ""),
            "attachment_name": filename or None,
            "attachment_url": _safe_attachment_url(filename),
        })
    return {
        "date_from": start.isoformat(), "date_to": end.isoformat(),
        "rows_checked": len(records), "reported_total_rows": total,
        "pages_requested": page, "records": records,
    }


def inspect_pdf_attachment(session, record):
    """Download one bounded PDF and inspect text from its first three pages."""
    url = record.get("attachment_url")
    result = {"company": record.get("company"), "subject": record.get("subject"), "url": url}
    if not url:
        result["result"] = "no_safe_attachment"
        return result
    response = session.get(url, headers=PDF_HEADERS, timeout=TIMEOUT)
    result["http_status"] = response.status_code
    response.raise_for_status()
    if len(response.content) > MAX_PDF_BYTES:
        result["result"] = "over_size_limit"
        return result
    if not response.content.startswith(b"%PDF-"):
        result["result"] = "not_pdf"
        return result
    reader = PdfReader(BytesIO(response.content))
    statement_pages = extract_statement_pages(reader)
    extracted = " ".join((page.extract_text() or "") for page in reader.pages[:3])
    normalized = " ".join(extracted.split())
    terms = ("financial results", "revenue from operations", "profit before tax",
             "total income", "net profit", "statement of profit and loss")
    result.update({
        "result": "pdf_text_extracted", "pages": len(reader.pages),
        "financial_result_indicators": [term for term in terms if term in normalized.lower()],
        "likely_financial_results": bool(RESULT_TERMS.search(normalized)),
        "text_preview": normalized[:1800],
        "statement_pages": statement_pages,
        "statement_page_count": len(statement_pages),
        "extracted_line_item_count": sum(page["line_item_count"] for page in statement_pages),
    })
    return result


def run(session, limit=5, days=7):
    """Probe both independent discovery routes; never writes to a database."""
    rss_response = session.get(RSS_URL, headers=HEADERS, timeout=TIMEOUT)
    rss_response.raise_for_status()
    rss_records = parse_feed(rss_response.content, limit=limit)
    xbrl_results = []
    xbrl_candidate_rows = []
    instance_cache = {}
    for record in rss_records:
        instance_url = xbrl_instance_url(record["link"])
        item = {**record, "instance_url": instance_url}
        if not instance_url:
            item["result"] = "no_supported_xbrl_link"
        else:
            if instance_url not in instance_cache:
                document = session.get(instance_url, headers=HEADERS, timeout=TIMEOUT)
                document.raise_for_status()
                instance_cache[instance_url] = {
                    "status": document.status_code,
                    "content": document.content,
                }
            cached = instance_cache[instance_url]
            item["http_status"] = cached["status"]
            if len(cached["content"]) > MAX_INSTANCE_BYTES:
                item["result"] = "instance_over_size_limit"
            else:
                item["inventory"] = inspect_xbrl_instance(cached["content"])
                code_match = re.search(r"\((\d{6})\)", record.get("title", ""))
                symbol = code_match.group(1) if code_match else "UNKNOWN"
                mapped = parse_xbrl_rows(
                    cached["content"], symbol=symbol,
                    basis_text=(record.get("description", "") + " " + record.get("title", "")),
                    source_url=instance_url,
                )
                item["mapped_row_count"] = len(mapped.get("rows", []))
                item["mapping_diagnostics"] = mapped.get("mapping_diagnostics", [])
                item["mapping_reason"] = mapped.get("reason")
                xbrl_candidate_rows.extend(mapped.get("rows", []))
                item["result"] = "xbrl_xml_parsed"
        xbrl_results.append(item)
    announcements = discover_announcements(session, limit=limit, days=days)
    pdf_results = []
    for record in announcements["records"]:
        try:
            pdf_results.append(inspect_pdf_attachment(session, record))
        except Exception as exc:
            pdf_results.append({
                "company": record.get("company"), "subject": record.get("subject"),
                "result": "download_or_extract_error",
                "error_type": type(exc).__name__, "error": str(exc)[:240],
            })
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "rss_http_status": rss_response.status_code,
        "rss_records_checked": len(rss_records),
        "xbrl_instances_parsed": sum(r.get("result") == "xbrl_xml_parsed" for r in xbrl_results),
        "xbrl_records": xbrl_results,
        "xbrl_candidate_row_count": len(xbrl_candidate_rows),
        "xbrl_candidate_rows": xbrl_candidate_rows[:30],
        "announcements": {k: v for k, v in announcements.items() if k != "records"},
        "announcement_records": announcements["records"],
        "pdf_probes": pdf_results,
        "pdfs_with_financial_result_indicators": sum(r.get("likely_financial_results", False) for r in pdf_results),
        "database_writes": 0,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    with requests.Session() as session:
        result = run(session, args.limit, args.days)
    print("BSE financial filings discovery pilot (read-only)")
    for key, value in result.items():
        print(f"{key}: {value}")
    if result["xbrl_instances_parsed"] or result["pdfs_with_financial_result_indicators"]:
        print("outcome: filing_content_retrieved")
    elif result["rss_records_checked"] == 0 and result["announcements"]["rows_checked"] == 0:
        print("outcome: no_filings_in_probe_window")
    else:
        print("outcome: announcements_found_but_content_not_validated")


if __name__ == "__main__":
    main()
