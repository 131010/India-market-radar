-- Applied to project frwehaewtfpjzjuhtfit on 2026-12-06 (migration: create_news_feed_status).
-- Latest outcome per news feed, written by the Cloudflare Worker each run and exposed read-only at the Worker /feeds endpoint.
create table if not exists public.news_feed_status (
  source           text primary key,
  status           text not null check (status in ('ok','error')),
  items            integer,
  error            text,
  attempts         jsonb,
  duration_ms      integer,
  last_attempt_at  timestamptz not null default now(),
  last_success_at  timestamptz
);
comment on table public.news_feed_status is 'Latest outcome per news feed, written by the Cloudflare Worker each run. Read via the Worker /feeds endpoint.';
alter table public.news_feed_status enable row level security;
-- No policies: only the Worker (service role) reads and writes this table.
