-- Run once in the Supabase SQL editor after deploying the Worker change.
-- Back up the table first: this removes duplicate news rows and aligns fingerprints
-- with the Worker’s new SHA-256(source + '|' + source_url) scheme.
create extension if not exists pgcrypto with schema extensions;

delete from live_news_items a
using live_news_items b
where a.source = b.source
  and a.source_url = b.source_url
  and a.id > b.id;

update live_news_items
set fingerprint = encode(extensions.digest(lower(source || '|' || source_url), 'sha256'), 'hex')
where source is not null and source_url is not null;
