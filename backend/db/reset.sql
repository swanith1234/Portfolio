-- ============================================================
--  SWANITH // ORBIT — destructive reset
--
--  Drops every table from both the old analytics schema and the
--  Option D schema so db/schema.sql can recreate a clean
--  database. Run this once when upgrading an existing Supabase
--  project, then run db/schema.sql (or restart the backend).
-- ============================================================

drop table if exists chat_replies   cascade;
drop table if exists telegram_links cascade;
drop table if exists chat_turns     cascade;
drop table if exists chat_messages  cascade;
drop table if exists chat_sessions  cascade;
drop table if exists events         cascade;
drop table if exists visitor_sources cascade;
drop table if exists visits         cascade;
drop table if exists visitors       cascade;
drop table if exists visit_nonces   cascade;
drop table if exists sources        cascade;
drop table if exists app_settings   cascade;
