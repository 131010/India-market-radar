-- Additive canonical financial-data layer. Existing provider payloads remain untouched.
alter table public.company_financial_statements
  add column if not exists normalized_data jsonb not null default '{}'::jsonb,
  add column if not exists normalization_version text;
comment on column public.company_financial_statements.data is
  'Original provider payload; retained unchanged for audit and remapping.';
comment on column public.company_financial_statements.normalized_data is
  'Canonical metrics grouped by statement section; source values and units are preserved.';
comment on column public.company_financial_statements.normalization_version is
  'Version of scripts/financial_normalization.py used to create normalized_data.';
