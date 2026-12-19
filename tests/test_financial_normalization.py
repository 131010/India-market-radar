import unittest
from scripts.financial_normalization import normalize_statement_row, ALIAS_TO_METRIC

class FinancialNormalisationTests(unittest.TestCase):
    def test_balance_sheet_mapping_preserves_raw_values_and_units(self):
        raw = {"Accounts Payable":2686700000000,"Accounts Receivable":595640000000,
               "Cash And Cash Equivalents":1817230000000,
               "Cash Cash Equivalents And Short Term Investments":3279970000000,\n               "Cash Equivalents":38750000000,"Cash Financial":1334520000000,
               "Common Stock Equity":9444040000000,"Available For Sale Securities":1632380000000,
               "Capital Lease Obligations":203700000000,"Mystery Field":123}
        row = {"statement":"balance_sheet","currency":"INR",
               "unit":"absolute INR from NSE XBRL; EPS in INR/share","period_end":"2026-09-30","data":raw}
        result = normalize_statement_row(row)
        self.assertEqual(result["metrics"]["accounts_payable"],2686700000000)
        self.assertEqual(result["metrics"]["accounts_receivable"],595640000000)
        self.assertEqual(result["metrics"]["cash_and_cash_equivalents"],1817230000000)
        self.assertEqual(result["metrics"]["cash_and_short_term_investments"],3279970000000)\n        self.assertEqual(result["metrics"]["cash_equivalents"],38750000000)\n        self.assertEqual(result["metrics"]["cash_financial"],1334520000000)
        self.assertEqual(result["metrics"]["total_equity"],9444040000000)
        self.assertEqual(result["metrics"]["investments"],1632380000000)
        self.assertEqual(result["metrics"]["lease_liabilities"],203700000000)
        self.assertIn("Mystery Field",result["unmapped"])
        self.assertEqual(result["value_unit"],"INR")
        self.assertEqual(row["data"],raw)
    def test_income_and_cash_flow_classification(self):
        income=normalize_statement_row({"statement":"income","currency":"INR","unit":"provider_native",
            "data":{"RevenueFromOperations":1000,"ProfitLoss":100,"Basic EPS":2.5}})
        self.assertEqual(income["metrics"]["revenue"],1000)
        self.assertEqual(income["metrics"]["profit_after_tax"],100)
        self.assertIn("per_share",income["sections"])
        cash=normalize_statement_row({"statement":"cash_flow","currency":"INR","unit":"provider_native",
            "data":{"CashFlowsFromUsedInOperatingActivities":200,"Capital Expenditure":-50}})
        self.assertIn("operating",cash["sections"])
        self.assertIn("investing",cash["sections"])
    def test_overlapping_cash_metrics_are_never_added(self):
        result=normalize_statement_row({"statement":"balance_sheet","data":{
            "Cash And Cash Equivalents":100,"Cash Cash Equivalents And Short Term Investments":180}})
        self.assertEqual(result["metrics"]["cash_and_cash_equivalents"],100)
        self.assertEqual(result["metrics"]["cash_and_short_term_investments"],180)
        self.assertNotIn("total_cash",result["metrics"])
    def test_duplicate_aliases_generate_warning_instead_of_sum(self):
        result=normalize_statement_row({"statement":"balance_sheet","data":{
            "Accounts Payable":10,"accounts_payable":11}})
        self.assertEqual(result["metrics"]["accounts_payable"],11)
        self.assertEqual(result["warnings"][0]["type"],"duplicate_alias")
    def test_aliases_resolve_deterministically(self):
        self.assertEqual(ALIAS_TO_METRIC["accounts payable"],"accounts_payable")

if __name__ == "__main__":
    unittest.main()
