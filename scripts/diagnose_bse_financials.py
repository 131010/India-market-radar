"""Read-only probe of BSE result announcements and PDF financial-statement attachments."""
import argparse
from datetime import datetime, timedelta, timezone
from io import BytesIO
import sys
from urllib.parse import urlparse

import requests
from pypdf import PdfReader

API_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
ATTACHMENT_BASE = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"
TIMEOUT = (8, 25)
MAX_PDF_BYTES = 10 * 1024 * 1024
HEADERS = {
    "Host": "api.bseindia.com",
    "Origin": "https://www.bseindia.com",
    "Referer": "https://www.bseindia.com/",
    "User-Agent": "Mozilla/5.0 (Windows NT 11.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0.0.0 Safari/537.36",
    "Sec-CH-UA": '"Google Chrome";v="155", "Chromium";v="155", "Not?A_Brand";v="99"',
    "Sec-CH-UA-Mobile": "?0",
    "Sec-CH-UA-Platform": '"Windows"',
    "Accept": "application/json, text/plain, */*",
    "Accept-Encoding": "gzip, deflate, br",
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
}
ATTACHMENT_HEADERS = {k: v for k, v in HEADERS.items() if k != "Host"}
ATTACHMENT_HEADERS["Sec-Fetch-Site"] = "same-origin"


def _safe_attachment_url(filename):
    if not filename or "/" in filename or chr(92) in filename or ".." in filename:
        return None
    url = ATTACHMENT_BASE + filename
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "www.bseindia.com":
        return None
    return url


def inspect_announcements(session, scrip_code=None, limit=5, days=7, today=None):
    """Fetch a bounded recent window; never writes to any database."""
    end = today or datetime.now(timezone.utc).date()
    start = end - timedelta(days=max(1, min(int(days), 30)))
    params = {
        "pageno": 1,
        "strCat": "Result",
        "strPrevDate": start.strftime("%Y%m%d"),
        "strScrip": str(scrip_code or "").strip(),
        "strSearch": "P",
        "strToDate": end.strftime("%Y%m%d"),
        "strType": "C",
        "subcategory": "-1",
    }
    response = session.get(API_URL, params=params, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        preview = " ".join((response.text or "").split())[:240]
        raise RuntimeError(
            f"BSE API did not return JSON; http={response.status_code}, "
            f"content_type={response.headers.get('Content-Type', '')!r}, preview={preview!r}"
        ) from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("Table"), list):
        raise RuntimeError(
            f"Unexpected BSE JSON shape; keys={list(payload)[:20] if isinstance(payload, dict) else type(payload).__name__}"
        )
    rows = payload["Table"]
    table1 = payload.get("Table1") or []
    total = None
    if table1 and isinstance(table1[0], dict):
        total = table1[0].get("ROWCNT") or table1[0].get("rowcnt")

    samples = []
    for row in rows[:max(1, min(int(limit), 20))]:
        if not isinstance(row, dict):
            continue
        attachment = row.get("ATTACHMENTNAME") or row.get("attachmentName") or ""
        samples.append({
            "scrip_code": row.get("SCRIP_CD") or row.get("scrip_cd"),
            "company": row.get("SLONGNAME") or row.get("NEWSSUB") or row.get("HEADLINE"),
            "subject": row.get("HEADLINE") or row.get("NEWSSUB"),
            "date": row.get("DissemDT") or row.get("DT_TM"),
            "attachment_name": attachment or None,
            "attachment_url": _safe_attachment_url(attachment),
            "xml_name": row.get("XML_NAME"),
            "pdf_flag": row.get("PDFFLAG"),
            "attachment_size": row.get("Fld_Attachsize"),
            "row_keys": sorted(row.keys())[:30],
        })

    return {
        "endpoint": API_URL,
        "http_status": response.status_code,
        "content_type": response.headers.get("Content-Type", ""),
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "scrip_code_filter": str(scrip_code or "").strip() or None,
        "rows_returned_page_1": len(rows),
        "reported_total_rows": total,
        "sample_rows": samples,
    }


def probe_pdf_attachments(session, samples, limit=2):
    """Download at most two small public PDFs and extract a short text preview."""
    results = []
    for sample in samples[:max(0, min(int(limit), 2))]:
        url = sample.get("attachment_url")
        item = {"company": sample.get("company"), "xml_name": sample.get("xml_name"), "url": url}
        if not url:
            item["result"] = "no_safe_attachment_url"
            results.append(item)
            continue
        try:
            response = session.get(url, headers=ATTACHMENT_HEADERS, timeout=TIMEOUT)
            item.update(http_status=response.status_code, content_type=response.headers.get("Content-Type", ""),
                        bytes=len(response.content))
            if not response.ok:
                item["result"] = "download_failed"
            elif len(response.content) > MAX_PDF_BYTES:
                item["result"] = "skipped_over_10mb_limit"
            elif not response.content.startswith(b"%PDF-"):
                item["result"] = "not_pdf"
                item["preview"] = response.content[:120].decode("utf-8", errors="replace")
            else:
                reader = PdfReader(BytesIO(response.content))
                text = "\n".join((page.extract_text() or "") for page in reader.pages[:2])
                item.update(result="pdf_text_extracted", pages=len(reader.pages),
                            first_pages_text_preview=" ".join(text.split())[:1200])
        except Exception as exc:
            item.update(result="extraction_error", error_type=type(exc).__name__, error=str(exc)[:240])
        results.append(item)
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scrip-code", default="", help="Optional BSE numeric scrip code")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--pdf-probe-limit", type=int, default=2)
    args = parser.parse_args()
    with requests.Session() as session:
        try:
            result = inspect_announcements(session, args.scrip_code, args.limit, args.days)
            pdf_results = probe_pdf_attachments(session, result["sample_rows"], args.pdf_probe_limit)
        except Exception as exc:
            print(f"BSE diagnostic failed: {type(exc).__name__}: {str(exc)[:500]}", file=sys.stderr)
            raise SystemExit(1)
    print("BSE financial-results announcements API diagnostic")
    for key, value in result.items():
        print(f"{key}: {value}")
    print(f"pdf_attachment_probes: {pdf_results}")
    if result["rows_returned_page_1"] == 0:
        print("RESULT: API reachable, but no result announcements in this date window.")
        raise SystemExit(2)
    print("RESULT: BSE announcements reachable; attachment download and PDF text extraction probed. No database writes performed.")


if __name__ == "__main__":
    main()
