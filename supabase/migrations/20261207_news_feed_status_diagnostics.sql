-- Applied to project frwehaewtfpjzjuhtfit on 2026-12-07 (migration: news_feed_status_diagnostics). Additive only.
alter table public.news_feed_status
  add column if not exists http_status     integer,
  add column if not exists content_type    text,
  add column if not exists body_bytes      integer,
  add column if not exists raw_items       integer,
  add column if not exists recent_items    integer,
  add column if not exists skipped         jsonb,
  add column if not exists diagnosis       text,
  add column if not exists snippet         text,
  add column if not exists newest_item_at  timestamptz,
  add column if not exists last_items_at   timestamptz;
comment on column public.news_feed_status.items is 'Items parsed from the response (valid title, link and date).';
comment on column public.news_feed_status.raw_items is 'Item/entry nodes found in the XML before validation; raw_items > 0 with items = 0 means the parser rejected everything.';
comment on column public.news_feed_status.diagnosis is 'items_found | empty_feed | all_items_rejected | blocked_403 | http_<code> | server_error | not_a_feed | network_error. An empty feed is healthy.';
