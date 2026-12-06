-- Run once in the Supabase SQL editor after deploying the Worker change.
-- Removes older duplicates for the same source/document URL.
-- This is a data-changing cleanup; review/backup the table before running.
delete from live_news_items a
using live_news_items b
where a.source = b.source
  and a.source_url = b.source_url
  and a.id > b.id;
