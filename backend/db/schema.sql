-- ============================================================
--  SWANITH // ORBIT — Supabase (PostgreSQL) schema
--
--  Option D: the visitor's chat transcript lives in browser
--  localStorage. The server stores only campaign sources, chat
--  session state, visitor turns, one reply per turn, Telegram
--  reply routing and owner toggles.
--
--  The backend runs this automatically at boot (SQLAlchemy
--  create_all). This file is the same schema in plain SQL, for
--  anyone who prefers the Supabase SQL editor.
--
--  Upgrading from the analytics-era schema? Run db/reset.sql
--  first (it drops the old tables and their test data), then
--  run this file or restart the backend.
--
--  Every table is locked down with RLS and no policies. Only the
--  service-role connection your server holds can read or write.
-- ============================================================

create table if not exists sources (
  id          bigserial primary key,
  slug        text        not null unique,
  label       text,
  muted       boolean     not null default false,
  created_by  text,
  created_at  timestamptz not null
);

create table if not exists chat_sessions (
  id              text primary key,
  visitor_id      text        not null,
  source_id       bigint      not null references sources(id) on delete cascade,
  stage           text        not null default 'name',
  name            text,
  organization    text,
  exchange_count  integer     not null default 0,
  ai_enabled      boolean     not null default true,
  created_at      timestamptz not null,
  updated_at      timestamptz not null
);

create table if not exists chat_turns (
  id          bigserial primary key,
  session_id  text        not null references chat_sessions(id) on delete cascade,
  text        text        not null,
  exchange    integer     not null,
  created_at  timestamptz not null
);

-- The unique constraint on turn_id is the first-wins guarantee:
-- one reply per visitor turn, enforced by the database itself.
create table if not exists chat_replies (
  id          bigserial primary key,
  session_id  text        not null references chat_sessions(id) on delete cascade,
  turn_id     bigint      not null unique references chat_turns(id) on delete cascade,
  role        text        not null,   -- owner | ai
  author      text,                   -- owner | llm | kb
  text        text        not null,
  created_at  timestamptz not null
);

create table if not exists telegram_links (
  id          bigserial primary key,
  chat_id     bigint      not null,
  message_id  bigint      not null,
  session_id  text        references chat_sessions(id) on delete cascade,
  turn_id     bigint      references chat_turns(id) on delete cascade,
  created_at  timestamptz not null,
  constraint telegram_links_once unique (chat_id, message_id)
);

create table if not exists app_settings (
  key    text primary key,
  value  text
);

create table if not exists visitors (
  visitor_id            text        primary key,
  first_source_id       bigint      references sources(id) on delete set null,
  name                  text,
  organization          text,
  device_type           text,
  os                    text,
  browser               text,
  city                  text,
  country               text,
  ip_hash               text,
  chat_started_at       timestamptz,
  resume_downloaded_at  timestamptz,
  chat_messages         integer     not null default 0,
  resume_downloads      integer     not null default 0,
  first_seen_at         timestamptz not null,
  last_seen_at          timestamptz not null
);

create table if not exists visitor_events (
  id           bigserial primary key,
  visitor_id   text        not null references visitors(visitor_id) on delete cascade,
  source_id    bigint      not null references sources(id) on delete cascade,
  session_id   text        references chat_sessions(id) on delete set null,
  action       text        not null,
  detail       text,
  device_type  text,
  os           text,
  browser      text,
  city         text,
  country      text,
  created_at   timestamptz not null
);

-- indexes -----------------------------------------------------
create index if not exists ix_chat_sessions_visitor      on chat_sessions (visitor_id, source_id, updated_at);
create index if not exists ix_chat_turns_session         on chat_turns (session_id, id);
create index if not exists ix_chat_replies_session       on chat_replies (session_id, id);
create index if not exists ix_visitors_last_seen         on visitors (last_seen_at);
create index if not exists ix_visitor_events_action_time on visitor_events (action, created_at);
create index if not exists ix_visitor_events_visitor     on visitor_events (visitor_id, created_at);
create index if not exists ix_visitor_events_source      on visitor_events (source_id, created_at);

-- lock everything down ---------------------------------------
alter table sources        enable row level security;
alter table chat_sessions  enable row level security;
alter table chat_turns     enable row level security;
alter table chat_replies   enable row level security;
alter table telegram_links enable row level security;
alter table app_settings   enable row level security;
alter table visitors       enable row level security;
alter table visitor_events enable row level security;

-- retention (run occasionally, or schedule it) ---------------
-- delete from chat_sessions where updated_at < now() - interval '180 days';
