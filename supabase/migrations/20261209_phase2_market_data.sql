-- Applied to project frwehaewtfpjzjuhtfit on 2026-12-09. Additive only.
alter table public.stocks
  add column if not exists isin text,
  add column if not exists series text,
  add column if not exists industry text,
  add column if not exists listing_date date,
  add column if not exists face_value numeric,
  add column if not exists market_lot integer,
  add column if not exists bse_code text,
  add column if not exists yahoo_symbol text,
  add column if not exists master_source text,
  add column if not exists master_updated_at timestamptz;
create index if not exists stocks_isin_idx on public.stocks (isin);
comment on column public.stocks.isin is 'ISIN from the NSE equity master (EQUITY_L.csv).';
comment on column public.stocks.bse_code is 'BSE scrip code. Not populated yet: needs a reachable BSE source.';

create table if not exists public.data_freshness (
  dataset text primary key,
  provider text not null,
  delay_class text not null check (delay_class in ('realtime','delayed','end_of_day','reference')),
  status text not null default 'ok',
  last_success_at timestamptz,
  last_data_at timestamptz,
  rows_last_run integer,
  symbols_last_run integer,
  notes text,
  updated_at timestamptz not null default now()
);
comment on table public.data_freshness is 'One row per dataset: where it comes from, whether it is realtime, delayed or end-of-day, and when it last updated successfully.';
alter table public.data_freshness enable row level security;
create index if not exists intraday_price_bars_bar_time_idx on public.intraday_price_bars (bar_timestamp);
