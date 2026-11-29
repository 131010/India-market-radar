-- Intraday market prices for a separately licensed/authorised provider.
-- This migration creates storage only; it does not enable a data feed or public redistribution.
create table if not exists public.intraday_price_bars (
    id bigint generated always as identity primary key,
    symbol text not null references public.stocks(symbol) on update cascade on delete cascade,
    bar_timestamp timestamptz not null,
    interval_seconds integer not null default 60 check (interval_seconds > 0),
    open numeric(20, 6),
    high numeric(20, 6),
    low numeric(20, 6),
    close numeric(20, 6),
    volume bigint,
    provider text not null,
    delay_minutes integer not null check (delay_minutes >= 0),
    source_published_at timestamptz,
    retrieved_at timestamptz not null default now(),
    constraint intraday_price_bars_ohlc_valid check (
        (open is null or open >= 0) and
        (high is null or high >= 0) and
        (low is null or low >= 0) and
        (close is null or close >= 0) and
        (volume is null or volume >= 0)
    ),
    constraint intraday_price_bars_provider_bar_unique
        unique (symbol, bar_timestamp, interval_seconds, provider)
);

create index if not exists intraday_price_bars_symbol_time_idx
    on public.intraday_price_bars (symbol, bar_timestamp desc);

create index if not exists intraday_price_bars_provider_time_idx
    on public.intraday_price_bars (provider, retrieved_at desc);

alter table public.intraday_price_bars enable row level security;

-- No anon/authenticated read policy is created. The backend service key can
-- write/read this table; the public website should receive only fields that
-- the data agreement explicitly permits it to display.
