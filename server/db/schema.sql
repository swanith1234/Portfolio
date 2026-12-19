-- ============================================================
--  SWANITH // ORBIT — Supabase schema
--
--  Run once in the Supabase SQL editor (or `psql -f`).
--  Every table is RLS-enabled with NO policies, so only the
--  service_role key the server holds can read or write.
--  Nothing here is reachable from the browser.
-- ============================================================

create extension if not exists pgcrypto;

-- ------------------------------------------------------------
-- Campaigns: one row per shareable source link (/visit/<slug>)
-- ------------------------------------------------------------
create table if not exists campaigns (
  slug        text primary key,
  label       text,
  muted       boolean     not null default false,
  created_at  timestamptz not null default now()
);

-- ------------------------------------------------------------
-- Visitors: one row per browser (random id, never a fingerprint)
-- No raw IP is ever stored — only a salted truncated hash.
-- ------------------------------------------------------------
create table if not exists visitors (
  id            text primary key,
  first_seen    timestamptz not null default now(),
  last_seen     timestamptz not null default now(),
  name          text,
  organization  text,
  country       text,
  city          text,
  device        text,
  browser       text,
  os            text,
  ip_hash       text,
  blocked       boolean     not null default false
);

-- ------------------------------------------------------------
-- Visitor × source: the unique-visit ledger, and the dedupe key
-- that stops repeat alerts for the same person on the same link.
-- ------------------------------------------------------------
create table if not exists visitor_sources (
  visitor_id     text        not null references visitors(id) on delete cascade,
  source         text        not null,
  first_visit_at timestamptz not null default now(),
  last_visit_at  timestamptz not null default now(),
  visit_count    integer     not null default 1,
  primary key (visitor_id, source)
);

-- ------------------------------------------------------------
-- Visits: append-only, one row per verified pageview
-- ------------------------------------------------------------
create table if not exists visits (
  id            bigserial primary key,
  visitor_id    text        not null,
  source        text        not null,
  path          text,
  referrer_host text,
  country       text,
  city          text,
  region        text,
  device        text,
  browser       text,
  os            text,
  user_agent    text,
  created_at    timestamptz not null default now()
);

create index if not exists visits_created_at_idx on visits (created_at desc);
create index if not exists visits_source_idx     on visits (source, created_at desc);
create index if not exists visits_visitor_idx    on visits (visitor_id);

-- ------------------------------------------------------------
-- Chat sessions: name → organisation → chat → closed
-- ------------------------------------------------------------
create table if not exists chat_sessions (
  id             text primary key,
  visitor_id     text        not null,
  source         text        not null default 'direct',
  name           text,
  organization   text,
  stage          text        not null default 'name'
                 check (stage in ('name', 'org', 'chat', 'closed')),
  exchange_count integer     not null default 0,
  ip_hash        text,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  closed_at      timestamptz
);

create index if not exists chat_sessions_visitor_idx
  on chat_sessions (visitor_id, source, created_at desc);

-- ------------------------------------------------------------
-- Chat messages: bot prompts, visitor turns, and the single reply
-- ------------------------------------------------------------
create table if not exists chat_messages (
  id                  bigserial primary key,
  session_id          text        not null references chat_sessions(id) on delete cascade,
  role                text        not null
                      check (role in ('bot', 'visitor', 'ai', 'owner')),
  text                text        not null,
  reply_to            bigint,
  telegram_message_id bigint,
  held                boolean     not null default false,
  created_at          timestamptz not null default now()
);

-- THE guarantee behind "only one response is shown, whichever came first".
-- A second writer — human or model — physically cannot insert a reply.
create unique index if not exists chat_messages_one_reply_per_turn
  on chat_messages (reply_to)
  where reply_to is not null;

create index if not exists chat_messages_session_idx on chat_messages (session_id, id);
create index if not exists chat_messages_tg_idx      on chat_messages (telegram_message_id);

-- ------------------------------------------------------------
-- Lock everything down: service_role only, no public policies
-- ------------------------------------------------------------
alter table campaigns       enable row level security;
alter table visitors        enable row level security;
alter table visitor_sources enable row level security;
alter table visits          enable row level security;
alter table chat_sessions   enable row level security;
alter table chat_messages   enable row level security;

-- ------------------------------------------------------------
-- Optional: retention. Privacy-conscious default — drop raw visit
-- rows after a year, keep the campaign aggregates.
--
--   delete from visits where created_at < now() - interval '365 days';
--   delete from chat_messages where created_at < now() - interval '180 days';
-- ------------------------------------------------------------
