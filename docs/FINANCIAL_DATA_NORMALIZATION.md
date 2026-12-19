# Financial data normalisation (Phase 1)

## Purpose
The financial statement table keeps the original provider payload in `data` and stores a second, versioned canonical representation in `normalized_data`. The canonical layer groups metrics into statement sections so the frontend can render consistent statements across providers.

## Data contract
- `data`: unchanged provider field names and numeric values; audit/source of truth.
- `normalized_data.schema_version`: currently `1.0`.
- `normalized_data.metrics`: canonical metric key to original numeric value.
- `normalized_data.sections`: grouped display-ready metric metadata (label, value, value type, unit).
- `normalized_data.unmapped`: raw fields not yet mapped. Nothing is discarded.
- `normalized_data.warnings`: duplicate aliases and other mapping diagnostics.
- `normalization_version`: version used to create the stored payload.

## Safety rules
1. No values are summed to create totals. Provider-reported totals remain separate metrics.
2. Overlapping measures remain separate: cash and cash equivalents is not added to cash plus short-term investments.
3. Missing values remain missing; they are never changed to zero.
4. Exact aliases only. Unknown fields remain in `unmapped`; there is no fuzzy guessing.
5. Raw numbers are not scaled in this phase. NSE values identified as absolute INR carry an INR unit; Yahoo and BSE provider-native values remain marked provider-native until their unit contract is verified.
6. Per-share values such as EPS are tagged separately from currency totals.
7. Standalone/consolidated basis and reporting period are retained.

## Categories
- Balance Sheet: equity, borrowings, other liabilities, cash and bank, investments, fixed assets, other assets.
- Profit & Loss: revenue, expenses, profitability, tax, comprehensive income, per-share metrics.
- Cash Flow: operating, investing, financing, cash reconciliation.

## Deployment order
1. Apply `supabase/migrations/20261219_financial_normalization.sql` in the Supabase SQL Editor.
2. Run `python scripts/backfill_financial_normalization.py` once to classify existing statement rows without re-fetching any provider data.
3. Future runs of `scripts/refresh_company_financials.py` write both the raw and canonical payloads.

The normalisation tests run through `company-financials-tests.yml`. The frontend should use `normalized_data.sections` and retain a fallback to raw `data` until the migration and backfill are complete.
