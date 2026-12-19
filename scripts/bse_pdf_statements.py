"""Conservative, read-only extraction of financial statement tables from BSE PDFs.

This module does not write to Supabase. It preserves source labels and column
values, adds conservative canonical metric mappings, and reports page-level
period/basis evidence for human review before any ingestion is enabled.
"""
import re

NUMBER_RE = re.compile(
    r"(?<![A-Za-z])(?:\(?\s*-?\s*(?:₹|Rs\.?\s*)?"
    r"(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?\s*\)?|[-–—])"
)
DATE_RE = re.compile(
    r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|"
    r"\d{4}-\d{2}-\d{2}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4})\b",
    re.I,
)
PERIOD_RE = re.compile(
    r"(quarter|half\s*year|year)\s+(?:and\s+)?(?:ended|ending)\s+"
    r"([A-Za-z0-9 ,./-]{4,30})",
    re.I,
)
STATEMENT_PATTERNS = {
    "income": (
        r"statement\s+of\s+(?:unaudited\s+)?(?:standalone\s+|consolidated\s+)?"
        r"(?:financial\s+)?results",
        r"statement\s+of\s+profit\s+and\s+loss",
        r"profit\s+and\s+loss",
        r"revenue\s+from\s+operations",
        r"(?:unaudited\s+)?(?:standalone\s+|consolidated\s+)?financial\s+results",
    ),
    "balance_sheet": (
        r"balance\s+sheet",
        r"total\s+assets",
        r"equity\s+and\s+liabilities",
    ),
    "cash_flow": (
        r"cash\s+flow\s+statement",
        r"net\s+cash\s+(?:from|used\s+in)",
        r"cash\s+flows?\s+from\s+operating",
    ),
}
METRIC_PATTERNS = [
    ("revenue_from_operations", r"revenue\s+from\s+operations"),
    ("other_income", r"other\s+income"),
    ("total_income", r"total\s+income|total\s+revenue"),
    ("cost_of_materials_consumed", r"cost\s+of\s+materials\s+consumed"),
    ("employee_benefits_expense", r"employee\s+benefits?\s+expense"),
    ("finance_costs", r"finance\s+costs?"),
    ("depreciation_amortisation", r"depreciation\s+(?:and\s+)?amortisation"),
    ("total_expenses", r"total\s+expenses?"),
    ("profit_before_tax", r"profit\s+before\s+tax"),
    ("tax_expense", r"tax\s+expense|current\s+tax"),
    ("profit_after_tax", r"profit\s+after\s+tax|net\s+profit"),
    ("basic_eps", r"basic\s+earnings\s+per\s+share|basic\s+eps"),
    ("diluted_eps", r"diluted\s+earnings\s+per\s+share|diluted\s+eps"),
    ("share_capital", r"paid[- ]up\s+equity\s+share\s+capital|share\s+capital"),
    ("other_equity", r"other\s+equity"),
    ("total_equity", r"total\s+equity"),
    ("total_assets", r"total\s+assets"),
    ("total_liabilities", r"total\s+liabilities"),
    ("borrowings", r"borrowings|loans"),
    ("cash_and_cash_equivalents", r"cash\s+and\s+cash\s+equivalents"),
    ("net_cash_operating", r"net\s+cash\s+(?:from|used\s+in)\s+operating"),
    ("net_cash_investing", r"net\s+cash\s+(?:from|used\s+in)\s+investing"),
    ("net_cash_financing", r"net\s+cash\s+(?:from|used\s+in)\s+financing"),
]


def parse_numeric_token(token):
    """Parse Indian-grouped numeric tokens; preserve dash as an explicit null."""
    value = token.strip().replace("₹", "").replace("Rs.", "").replace("Rs", "").replace(",", "").strip()
    if not value or value in ("-", "–", "—"):
        return None
    negative = value.startswith("(") and value.endswith(")")
    value = value.strip("()").replace(" ", "")
    try:
        number = float(value)
    except ValueError:
        return None
    return -number if negative else number


def _statement_scores(text):
    lower = text.lower()
    scores = {}
    for kind, patterns in STATEMENT_PATTERNS.items():
        scores[kind] = sum(bool(re.search(pattern, lower, re.I)) for pattern in patterns)
    return scores


def _basis(text):
    lower = text.lower()
    if re.search(r"\bconsolidated\b", lower):
        return "consolidated"
    if re.search(r"\bstandalone\b", lower):
        return "standalone"
    return "unspecified"


def _period_evidence(text):
    periods = []
    for match in PERIOD_RE.finditer(text):
        periods.append({"kind": match.group(1).lower().replace(" ", "_"), "ending_text": match.group(2).strip()})
    dates = list(dict.fromkeys(DATE_RE.findall(text)))
    return {"period_phrases": periods[:6], "dates": dates[:8]}


def _canonical_metric(label):
    normalized = re.sub(r"\s+", " ", label.lower()).strip(" .:-")
    for key, pattern in METRIC_PATTERNS:
        if re.search(pattern, normalized, re.I):
            return key
    return None


def extract_statement_page(text, page_number):
    """Classify one page and extract line-item observations without guessing periods."""
    scores = _statement_scores(text)
    kind, score = max(scores.items(), key=lambda item: item[1])
    if score < 2:
        return None
    observations = []
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if len(line) < 4:
            continue
        matches = list(NUMBER_RE.finditer(line))
        if not matches:
            continue
        label = line[:matches[0].start()].strip(" .:-")
        if len(label) < 3 or not re.search(r"[A-Za-z]", label):
            continue
        # Keep up to six columns. Exclude years/dates embedded in label text.
        tokens = [m.group(0).strip() for m in matches[:6]]
        values = [parse_numeric_token(token) for token in tokens]
        if not any(value is not None for value in values):
            continue
        observations.append({
            "label": label[:160],
            "metric": _canonical_metric(label),
            "raw_values": tokens,
            "values": values,
        })
    if len(observations) < 3:
        return None
    return {
        "page": page_number,
        "statement": kind,
        "basis": _basis(text),
        "period_evidence": _period_evidence(text),
        "line_item_count": len(observations),
        "line_items": observations[:100],
        "mapping_coverage": round(
            sum(item["metric"] is not None for item in observations) / len(observations), 3
        ),
    }


def extract_statement_pages(reader):
    """Inspect every PDF page and return only pages with credible statement-table evidence."""
    candidates = []
    for index, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        candidate = extract_statement_page(text, index + 1)
        if candidate:
            candidates.append(candidate)
    return candidates
