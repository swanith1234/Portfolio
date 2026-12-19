"""Database schema, expressed once as SQLAlchemy Core tables.

`metadata.create_all()` builds it on SQLite and on Supabase Postgres alike, so
the two never drift. `backend/db/schema.sql` mirrors this file for anyone who
prefers to run the DDL by hand.

Only what the chat needs is stored:
  sources         campaign links and their mute state
  chat_sessions   onboarding state, exchange count, AI toggle, source
  chat_turns      each visitor message in the chat stage (forwarding, AI
                  context, and the "Let AI answer" button)
  chat_replies    the single reply to a turn; unique turn_id = first wins
  telegram_links  Telegram message -> chat turn, for owner reply routing
  app_settings    global AI toggle and blocked visitor ids

The visitor's visible transcript lives in browser localStorage; the server
never stores system/UI copy.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
)

metadata = MetaData()

# SQLite only auto-increments a column declared exactly INTEGER PRIMARY KEY.
BigPK = BigInteger().with_variant(Integer, "sqlite")
BigInt = BigInteger().with_variant(Integer, "sqlite")

sources = Table(
    "sources",
    metadata,
    Column("id", BigPK, primary_key=True, autoincrement=True),
    Column("slug", Text, nullable=False, unique=True),
    Column("label", Text),
    Column("muted", Boolean, nullable=False, default=False),
    Column("created_by", Text),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

chat_sessions = Table(
    "chat_sessions",
    metadata,
    Column("id", Text, primary_key=True),
    Column("visitor_id", Text, nullable=False),
    Column("source_id", BigInt, ForeignKey("sources.id", ondelete="CASCADE"), nullable=False),
    Column("stage", Text, nullable=False, default="name"),
    Column("name", Text),
    Column("organization", Text),
    Column("exchange_count", Integer, nullable=False, default=0),
    Column("ai_enabled", Boolean, nullable=False, default=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)

chat_turns = Table(
    "chat_turns",
    metadata,
    Column("id", BigPK, primary_key=True, autoincrement=True),
    Column("session_id", Text, ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
    Column("text", Text, nullable=False),
    Column("exchange", Integer, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

# One row per visitor turn at most. The unique constraint on turn_id is the
# first-wins referee: two racers cannot both insert a reply for the same turn.
chat_replies = Table(
    "chat_replies",
    metadata,
    Column("id", BigPK, primary_key=True, autoincrement=True),
    Column("session_id", Text, ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
    Column("turn_id", BigInt, ForeignKey("chat_turns.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("role", Text, nullable=False),  # owner | ai
    Column("author", Text),  # owner | llm | kb
    Column("text", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

# Maps a forwarded visitor message in Telegram back to its turn, so a reply
# from the owner routes to exactly that chat turn.
telegram_links = Table(
    "telegram_links",
    metadata,
    Column("id", BigPK, primary_key=True, autoincrement=True),
    Column("chat_id", BigInt, nullable=False),
    Column("message_id", BigInt, nullable=False),
    Column("session_id", Text, ForeignKey("chat_sessions.id", ondelete="CASCADE")),
    Column("turn_id", BigInt, ForeignKey("chat_turns.id", ondelete="CASCADE")),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("chat_id", "message_id", name="telegram_links_once"),
)

# Owner toggles (/ai off) and blocked visitor ids that must survive a restart.
app_settings = Table(
    "app_settings",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text),
)

Index("ix_chat_sessions_visitor", chat_sessions.c.visitor_id, chat_sessions.c.source_id, chat_sessions.c.updated_at)
Index("ix_chat_turns_session", chat_turns.c.session_id, chat_turns.c.id)
Index("ix_chat_replies_session", chat_replies.c.session_id, chat_replies.c.id)
