-- Additive financial statements store for the personal NSE research terminal.
-- Raw provider values are retained; no synthetic values or assumed currency scaling.
create table if not exists public.company_financial_statements (
  id bigserial primary key,
  symbol text not null references public.stocks(symbol) on update cascade,
  statement text not null check (statement in ('income','balance_sheet','cash_flow')),
  period_type text not null check (period_type in ('annual','quarterly')),
  basis text not null default 'provider_default',
  period_end date not null,
  currency text,
  unit text not null default 'provider_native',
  data jsonb not null,
  provider text not null,
  source_url text,
  fetched_at timestamptz not null default now(),
  unique(symbol, statement, period_type, basis, period_end)
);
create index if not exists company_financial_statements_lookup_idx
  on public.company_financial_statements(symbol, statement, period_type, period_end desc);
alter table public.company_financial_statements enable row level security;
drop policy if exists "Public read company financial statements" on public.company_financial_statements;
create policy "Public read company financial statements"
  on public.company_financial_statements for select to anon, authenticated using (true);
grant select on public.company_financial_statements to anon, authenticated;

create table if not exists public.company_financial_refresh_state (
  symbol text primary key references public.stocks(symbol) on update cascade,
  last_attempt_at timestamptz not null default now(),
  last_success_at timestamptz,
  provider text,
  status text not null default 'pending',
  statements_written integer not null default 0,
  error text,
  updated_at timestamptz not null default now()
);
alter table public.company_financial_refresh_state enable row level security;
