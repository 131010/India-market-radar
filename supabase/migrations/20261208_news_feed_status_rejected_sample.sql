-- Applied to project frwehaewtfpjzjuhtfit on 2026-12-08 (migration: news_feed_status_rejected_sample). Additive only.
alter table public.news_feed_status add column if not exists rejected_sample text;
comment on column public.news_feed_status.rejected_sample is 'First item the parser rejected (reason: raw XML, truncated). Shows why raw_items > items.';
comment on column public.news_feed_status.diagnosis is 'items_found | partial_rejection | empty_feed | all_items_rejected | blocked_403 | http_<code> | server_error | not_a_feed | network_error. An empty feed is healthy.';
