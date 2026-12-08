-- Applied to project frwehaewtfpjzjuhtfit on 2026-12-08 (additive only).
alter table public.live_news_items
  add column if not exists summary text,
  add column if not exists date_source text not null default 'feed';
alter table public.live_news_items drop constraint if exists live_news_items_date_source_check;
alter table public.live_news_items add constraint live_news_items_date_source_check check (date_source in ('feed','first_seen'));
comment on column public.live_news_items.summary is 'Short description/subject from official feeds (NSE, BSE, PIB, RBI), e.g. "...|SUBJECT: Declaration of NAV".';
comment on column public.live_news_items.date_source is 'feed = publish time from the feed; first_seen = feed gave no date, time is when we first saw the item (PIB).';
