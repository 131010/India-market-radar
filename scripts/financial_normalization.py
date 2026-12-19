"""Canonical, lossless classification of provider financial statement fields."""
import re
from collections import defaultdict

SCHEMA_VERSION = "1.0"

# metric: (statement, section, display label, value kind)
METRICS = {
"share_capital":("balance_sheet","equity","Equity Capital","currency"),
"reserves":("balance_sheet","equity","Reserves","currency"),
"other_equity":("balance_sheet","equity","Other Equity","currency"),
"total_equity":("balance_sheet","equity","Total Equity","currency"),
"current_borrowings":("balance_sheet","borrowings","Current Borrowings","currency"),
"non_current_borrowings":("balance_sheet","borrowings","Non-current Borrowings","currency"),
"short_term_debt":("balance_sheet","borrowings","Short-term Debt","currency"),
"long_term_debt":("balance_sheet","borrowings","Long-term Debt","currency"),
"lease_liabilities":("balance_sheet","borrowings","Lease Liabilities","currency"),
"total_debt":("balance_sheet","borrowings","Total Borrowings","currency"),
"trade_payables":("balance_sheet","other_liabilities","Trade Payables","currency"),
"accounts_payable":("balance_sheet","other_liabilities","Accounts Payable","currency"),
"other_current_liabilities":("balance_sheet","other_liabilities","Other Current Liabilities","currency"),
"current_liabilities":("balance_sheet","other_liabilities","Current Liabilities","currency"),
"non_current_liabilities":("balance_sheet","other_liabilities","Non-current Liabilities","currency"),
"total_liabilities":("balance_sheet","other_liabilities","Total Liabilities","currency"),
"cash_and_cash_equivalents":("balance_sheet","cash_and_bank","Cash and Cash Equivalents","currency"),
"cash_equivalents":("balance_sheet","cash_and_bank","Cash Equivalents","currency"),
"cash_financial":("balance_sheet","cash_and_bank","Cash Financial","currency"),
"cash_and_short_term_investments":("balance_sheet","cash_and_bank","Cash, Cash Equivalents and Short-term Investments","currency"),
"investments":("balance_sheet","investments","Investments","currency"),
"other_short_term_investments":("balance_sheet","investments","Short-term Investments","currency"),
"long_term_investments":("balance_sheet","investments","Long-term Investments","currency"),
"accounts_receivable":("balance_sheet","other_assets","Accounts Receivable","currency"),
"trade_receivables":("balance_sheet","other_assets","Trade Receivables","currency"),
"inventories":("balance_sheet","other_assets","Inventories","currency"),
"other_current_assets":("balance_sheet","other_assets","Other Current Assets","currency"),
"fixed_assets":("balance_sheet","fixed_assets","Fixed Assets","currency"),
"property_plant_equipment":("balance_sheet","fixed_assets","Property, Plant and Equipment","currency"),
"capital_work_in_progress":("balance_sheet","fixed_assets","Capital Work in Progress","currency"),
"intangible_assets":("balance_sheet","fixed_assets","Intangible Assets","currency"),
"goodwill":("balance_sheet","fixed_assets","Goodwill","currency"),
"other_assets":("balance_sheet","other_assets","Other Assets","currency"),
"current_assets":("balance_sheet","other_assets","Current Assets","currency"),
"non_current_assets":("balance_sheet","other_assets","Non-current Assets","currency"),
"total_assets":("balance_sheet","other_assets","Total Assets","currency"),
"revenue":("income","revenue","Revenue from Operations","currency"),
"other_income":("income","revenue","Other Income","currency"),
"total_income":("income","revenue","Total Income","currency"),
"cost_of_materials_consumed":("income","expenses","Cost of Materials Consumed","currency"),
"purchases_of_stock_in_trade":("income","expenses","Purchases of Stock-in-Trade","currency"),
"change_in_inventories":("income","expenses","Change in Inventories","currency"),
"employee_benefits_expense":("income","expenses","Employee Benefits Expense","currency"),
"finance_costs":("income","expenses","Finance Costs","currency"),
"depreciation_amortisation":("income","expenses","Depreciation and Amortisation","currency"),
"other_expenses":("income","expenses","Other Expenses","currency"),
"total_expenses":("income","expenses","Total Expenses","currency"),
"operating_profit":("income","profitability","Operating Profit","currency"),
"ebitda":("income","profitability","EBITDA","currency"),
"ebit":("income","profitability","EBIT","currency"),
"profit_before_tax":("income","profitability","Profit Before Tax","currency"),
"exceptional_items":("income","profitability","Exceptional Items","currency"),
"profit_after_tax":("income","profitability","Profit After Tax","currency"),
"net_income":("income","profitability","Net Income","currency"),
"current_tax":("income","tax","Current Tax","currency"),
"deferred_tax":("income","tax","Deferred Tax","currency"),
"tax_expense":("income","tax","Tax Expense","currency"),
"other_comprehensive_income":("income","comprehensive_income","Other Comprehensive Income","currency"),
"total_comprehensive_income":("income","comprehensive_income","Total Comprehensive Income","currency"),
"basic_eps":("income","per_share","Basic EPS","per_share"),
"diluted_eps":("income","per_share","Diluted EPS","per_share"),
"operating_cash_flow":("cash_flow","operating","Cash Flow from Operating Activities","currency"),
"free_cash_flow":("cash_flow","operating","Free Cash Flow","currency"),
"investing_cash_flow":("cash_flow","investing","Cash Flow from Investing Activities","currency"),
"capital_expenditure":("cash_flow","investing","Capital Expenditure","currency"),
"financing_cash_flow":("cash_flow","financing","Cash Flow from Financing Activities","currency"),
"cash_at_beginning":("cash_flow","cash_reconciliation","Cash at Beginning of Period","currency"),
"cash_at_end":("cash_flow","cash_reconciliation","Cash at End of Period","currency"),
"net_change_in_cash":("cash_flow","cash_reconciliation","Net Change in Cash","currency"),
"interest_income":("income","revenue","Interest Income","currency"),
"net_interest_income":("income","profitability","Net Interest Income","currency"),
"deposits":("balance_sheet","other_liabilities","Deposits","currency"),
"advances":("balance_sheet","other_assets","Advances","currency"),
"provisions":("income","expenses","Provisions and Contingencies","currency"),
}

# Exact aliases; no fuzzy matching and no arithmetic between overlapping lines.
ALIASES = {
"share_capital":["share capital","equity share capital","equity capital","capital stock","common stock"],
"reserves":["reserves","reserves and surplus"],
"other_equity":["other equity"],
"total_equity":["total equity","total stockholder equity","stockholders equity","common stock equity"],
"current_borrowings":["borrowings current","current borrowings","short term borrowings"],
"non_current_borrowings":["borrowings noncurrent","noncurrent borrowings","long term borrowings"],
"short_term_debt":["short term debt","shortterm debt"],
"long_term_debt":["long term debt"],
"lease_liabilities":["capital lease obligations","lease liabilities"],
"total_debt":["total debt","total borrowings"],
"trade_payables":["trade payables","trade payables current"],
"accounts_payable":["accounts payable"],
"other_current_liabilities":["other current liabilities"],
"current_liabilities":["current liabilities"],
"non_current_liabilities":["noncurrent liabilities","non current liabilities"],
"total_liabilities":["total liabilities","liabilities"],
"cash_and_cash_equivalents":["cash and cash equivalents","cash cash equivalents","cashandcashequivalents"],
"cash_equivalents":["cash equivalents"],"cash_financial":["cash financial"],
"cash_and_short_term_investments":["cash cash equivalents and short term investments","cash and cash equivalents and short term investments","cash and short term investments"],
"investments":["investments","available for sale securities","investment securities"],
"other_short_term_investments":["other short term investments","short term investments"],
"long_term_investments":["long term investments"],
"accounts_receivable":["accounts receivable"],
"trade_receivables":["trade receivables","trade receivables current"],
"inventories":["inventories","inventory"],
"other_current_assets":["other current assets"],
"fixed_assets":["fixed assets","net fixed assets"],
"property_plant_equipment":["property plant equipment","property plant and equipment","buildings and improvements","gross property plant equipment"],
"capital_work_in_progress":["capital work in progress","construction in progress","cwip"],
"intangible_assets":["intangible assets"],"goodwill":["goodwill"],
"other_assets":["other assets"],"current_assets":["current assets"],
"non_current_assets":["noncurrent assets","non current assets"],"total_assets":["total assets","assets"],
"revenue":["revenue","total revenue","revenue from operations","operating revenue","revenuefromoperations"],
"other_income":["other income"],"total_income":["total income","income"],
"cost_of_materials_consumed":["cost of materials consumed"],
"purchases_of_stock_in_trade":["purchases of stock in trade"],
"change_in_inventories":["change in inventories","changes in inventories of finished goods work in progress and stock in trade"],
"employee_benefits_expense":["employee benefits expense","employee benefit expense"],
"finance_costs":["finance costs","interest expense","interest expense non operating"],
"depreciation_amortisation":["depreciation amortisation","depreciation and amortisation","depreciation depletion and amortisation expense","depreciation"],
"other_expenses":["other expenses"],"total_expenses":["total expenses","total operating expenses"],
"operating_profit":["operating profit","operating income"],"ebitda":["ebitda","normalized ebitda"],"ebit":["ebit"],
"profit_before_tax":["profit before tax","pretax income"],"exceptional_items":["exceptional items"],
"profit_after_tax":["profit loss","profitloss","profit loss for the period","profit after tax","profit for the period","net profit","net profit after tax"],
"net_income":["net income","net income common stockholders"],"current_tax":["current tax"],
"deferred_tax":["deferred tax"],"tax_expense":["tax expense","income tax expense"],
"other_comprehensive_income":["other comprehensive income"],"total_comprehensive_income":["total comprehensive income"],
"basic_eps":["basic eps","basic earnings loss per share from continuing operations","basic earnings per share"],
"diluted_eps":["diluted eps","diluted earnings loss per share from continuing operations","diluted earnings per share"],
"operating_cash_flow":["operating cash flow","cash flow from operating activities","cash flows from used in operating activities","cashflowsfromusedinoperatingactivities","total cash from operating activities"],
"investing_cash_flow":["investing cash flow","cash flow from investing activities","cash flows from used in investing activities","total cash from investing activities"],
"financing_cash_flow":["financing cash flow","cash flow from financing activities","cash flows from used in financing activities","total cash from financing activities"],
"capital_expenditure":["capital expenditure","capital expenditures","capex","purchase of property plant equipment"],
"free_cash_flow":["free cash flow"],"cash_at_beginning":["cash at beginning of period"],
"cash_at_end":["cash at end of period"],"net_change_in_cash":["net change in cash","change in cash and cash equivalents"],
"interest_income":["interest income"],"net_interest_income":["net interest income"],
"deposits":["deposits"],"advances":["advances","loans and advances"],
"provisions":["provisions and contingencies","provisions"],
}

def _key(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value).strip().lower()).strip()

ALIAS_TO_METRIC = {_key(metric): metric for metric in METRICS}
for metric, aliases in ALIASES.items():
    for alias in aliases:
        ALIAS_TO_METRIC.setdefault(_key(alias), metric)


def normalize_statement_row(row):
    """Return canonical metrics, section groupings, unknown fields and warnings."""
    statement = row.get("statement")
    raw = row.get("data") if isinstance(row.get("data"), dict) else {}
    candidates, unmapped, warnings = defaultdict(list), {}, []
    for name, value in raw.items():
        metric = ALIAS_TO_METRIC.get(_key(name))
        if metric is None or METRICS[metric][0] != statement:
            unmapped[str(name)] = value
        else:
            candidates[metric].append((str(name), value))
    metrics = {}
    for metric, choices in candidates.items():
        choices.sort(key=lambda pair: (0 if pair[0] == metric else 1, _key(pair[0])))
        metrics[metric] = choices[0][1]
        if len(choices) > 1:
            warnings.append({"type":"duplicate_alias","metric":metric,
                "source_fields":[x[0] for x in choices],"selected_field":choices[0][0],
                "ignored_fields":[x[0] for x in choices[1:]]})
    sections = {}
    for metric, value in metrics.items():
        _, section, label, kind = METRICS[metric]
        sections.setdefault(section, []).append({"metric":metric,"label":label,
            "value":value,"value_type":kind,
            "unit":(str(row.get("currency") or "unknown")+"_per_share" if kind == "per_share" else (row.get("currency") or "provider_native"))})
    for items in sections.values():
        items.sort(key=lambda item:item["label"].lower())
    source_unit = row.get("unit") or "provider_native"
    return {"schema_version":SCHEMA_VERSION,"statement":statement,
        "currency":row.get("currency"),"source_unit":source_unit,
        "value_unit":("INR" if row.get("currency")=="INR" and "absolute inr" in source_unit.lower() else "provider_native"),
        "period_end":row.get("period_end"),"basis":row.get("basis"),
        "metrics":metrics,"sections":sections,"unmapped":unmapped,"warnings":warnings}
