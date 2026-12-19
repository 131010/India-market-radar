"""Conservative mapping of BSE Integrated Filing XBRL facts to the radar schema.

This module is diagnostic only. It creates candidate statement rows but does not
write to Supabase. Facts are grouped by their XBRL contexts; unsupported periods,
dimensions and missing facts are not fabricated.
"""
from datetime import date, datetime, timezone
import re
import xml.etree.ElementTree as ET

PROVIDER = "BSE Integrated Filing XBRL"

# BSE's Ind AS taxonomy uses standard concept local names. Keep this mapping
# explicit and conservative; unknown facts remain available in the source XML.
INCOME = {
    "RevenueFromOperations": "revenue",
    "OtherIncome": "other_income",
    "TotalIncome": "total_income",
    "CostOfMaterialsConsumed": "cost_of_materials_consumed",
    "PurchasesOfStockInTrade": "purchases_of_stock_in_trade",
    "ChangesInInventoriesOfFinishedGoodsWorkInProgressAndStockInTrade": "change_in_inventories",
    "EmployeeBenefitsExpense": "employee_benefits_expense",
    "FinanceCosts": "finance_costs",
    "DepreciationDepletionAndAmortisationExpense": "depreciation_amortisation",
    "OtherExpenses": "other_expenses",
    "TotalExpenses": "total_expenses",
    "ProfitBeforeExceptionalItemsAndTax": "profit_before_exceptional_items_and_tax",
    "ExceptionalItems": "exceptional_items",
    "ProfitBeforeTax": "profit_before_tax",
    "CurrentTax": "current_tax",
    "DeferredTax": "deferred_tax",
    "TaxExpense": "tax_expense",
    "ProfitLoss": "profit_after_tax",
    "ProfitLossForThePeriod": "profit_after_tax",
    "OtherComprehensiveIncome": "other_comprehensive_income",
    "TotalComprehensiveIncome": "total_comprehensive_income",
    "BasicEarningsLossPerShareFromContinuingOperations": "basic_eps",
    "DilutedEarningsLossPerShareFromContinuingOperations": "diluted_eps",
}
BALANCE = {
    "Assets": "total_assets",
    "NoncurrentAssets": "non_current_assets",
    "CurrentAssets": "current_assets",
    "Equity": "total_equity",
    "EquityShareCapital": "share_capital",
    "OtherEquity": "other_equity",
    "NoncurrentLiabilities": "non_current_liabilities",
    "CurrentLiabilities": "current_liabilities",
    "Liabilities": "total_liabilities",
    "BorrowingsCurrent": "current_borrowings",
    "BorrowingsNoncurrent": "non_current_borrowings",
    "CashAndCashEquivalents": "cash_and_cash_equivalents",
    "TradeReceivablesCurrent": "trade_receivables",
    "Inventories": "inventories",
    "TradePayablesCurrent": "trade_payables",
    "OtherCurrentAssets": "other_current_assets",
    "OtherCurrentLiabilities": "other_current_liabilities",
    "DeferredTaxLiabilitiesNet": "deferred_tax_liabilities",
}
CASH_FLOW = {
    "CashFlowsFromUsedInOperatingActivities": "operating_cash_flow",
    "CashFlowsFromUsedInInvestingActivities": "investing_cash_flow",
    "CashFlowsFromUsedInFinancingActivities": "financing_cash_flow",
    "CashAndCashEquivalentsCashFlowStatement": "cash_and_cash_equivalents",
}
MAPS = {"income": INCOME, "balance_sheet": BALANCE, "cash_flow": CASH_FLOW}


def _local(tag):
    return tag.rsplit("}", 1)[-1].split(":")[-1]


def _number(text):
    if text is None:
        return None
    value = str(text).strip().replace(",", "")
    if not value:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _context_map(root):
    contexts = {}
    for node in root.iter():
        if _local(node.tag) != "context":
            continue
        period = {}
        dimensions = 0
        for child in node.iter():
            name = _local(child.tag)
            if name in ("instant", "startDate", "endDate") and child.text:
                period[name] = child.text.strip()
            elif name in ("explicitMember", "typedMember"):
                dimensions += 1
        contexts[node.attrib.get("id")] = {
            "period": period,
            "dimension_count": dimensions,
        }
    return contexts


def _basis(value):
    value = (value or "").lower()
    if "consolidated" in value:
        return "bse_consolidated"
    if "standalone" in value:
        return "bse_standalone"
    return None


def _period_type(period):
    start, end = period.get("startDate"), period.get("endDate")
    if not start or not end:
        return None
    try:
        days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    except ValueError:
        return None
    if 75 <= days <= 110:
        return "quarterly"
    if 330 <= days <= 400 and end[5:] == "03-31":
        return "annual"
    # Half-year/YTD values are intentionally not mislabeled as quarterly.
    return None


def _units(root):
    result = {}
    for node in root.iter():
        if _local(node.tag) != "unit":
            continue
        measures = [((child.text or "").strip()) for child in node.iter()
                    if _local(child.tag) == "measure"]
        result[node.attrib.get("id")] = measures
    return result


def parse_xbrl_rows(content, symbol, basis_text, source_url, fetched_at=None):
    """Return candidate rows plus diagnostics; never infer missing values as zero."""
    root = ET.fromstring(content)
    basis = _basis(basis_text)
    if not basis:
        return {"rows": [], "reason": "filing basis not identified as standalone/consolidated"}
    contexts = _context_map(root)
    units = _units(root)
    fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    grouped = {}

    for fact in root.iter():
        name = _local(fact.tag)
        if name not in {key for mapping in MAPS.values() for key in mapping}:
            continue
        context_ref = fact.attrib.get("contextRef")
        context = contexts.get(context_ref)
        if not context:
            continue
        value = _number(fact.text)
        if value is None:
            continue
        period = context["period"]
        if "instant" in period:
            period_end = period["instant"]
            period_types = ["quarterly"]
            if period_end.endswith("-03-31"):
                period_types.append("annual")
            statement = "balance_sheet"
        else:
            period_end = period.get("endDate")
            period_type = _period_type(period)
            if not period_end or not period_type:
                continue
            period_types = [period_type]
            statement = next((kind for kind, mapping in MAPS.items() if name in mapping), None)
            if statement is None:
                continue

        metric = MAPS[statement].get(name)
        if not metric:
            continue
        # Prefer the least-dimensional context when the taxonomy reports the
        # same concept in both primary and dimensional contexts.
        for period_type in period_types:
            key = (statement, period_type, period_end)
            slot = grouped.setdefault(key, {})
            previous = slot.get(metric)
            candidate = {
                "value": value,
                "dimension_count": context["dimension_count"],
                "fact_name": name,
                "unit_ref": fact.attrib.get("unitRef"),
            }
            if previous is None or candidate["dimension_count"] < previous["dimension_count"]:
                slot[metric] = candidate

    rows = []
    diagnostics = []
    for (statement, period_type, period_end), metrics in sorted(grouped.items()):
        if not metrics:
            continue
        currency = "INR" if any(
            "INR" in measure for item in metrics.values()
            for measure in units.get(item["unit_ref"], [])
        ) else None
        rows.append({
            "symbol": symbol.upper(),
            "statement": statement,
            "period_type": period_type,
            "basis": basis,
            "period_end": period_end,
            "currency": currency,
            "unit": "BSE-reported presentation units; inspect LevelOfRounding before scaling",
            "data": {key: item["value"] for key, item in metrics.items()},
            "provider": PROVIDER,
            "source_url": source_url,
            "fetched_at": fetched_at,
        })
        diagnostics.append({
            "statement": statement, "period_type": period_type,
            "period_end": period_end, "mapped_fact_count": len(metrics),
            "fact_names": {key: item["fact_name"] for key, item in metrics.items()},
        })
    return {
        "rows": rows,
        "mapping_diagnostics": diagnostics,
        "fact_count": sum(len(row["data"]) for row in rows),
        "periods": sorted({row["period_end"] for row in rows}),
        "unit_ids": sorted(units),
    }
