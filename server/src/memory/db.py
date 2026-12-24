"""
auralis/src/memory/db.py
─────────────────────────
Async PostgreSQL persistence layer for Auralis — Feature 10.

Uses SQLAlchemy 2.0 async engine + asyncpg driver.

Table: customer_sessions
─────────────────────────
  id             UUID PRIMARY KEY (server-generated)
  session_id     VARCHAR  — caller-supplied, e.g. user_id or conversation_id
  company_name   VARCHAR  — extracted by ConversationMemory
  persona_label  VARCHAR  — detected persona label
  objections_json JSONB   — list of {turn, label, confidence} dicts
  tools_json      JSONB   — list of tool names
  budget_signal  VARCHAR  — raw budget string
  created_at     TIMESTAMP WITH TIME ZONE
  updated_at     TIMESTAMP WITH TIME ZONE (auto-updated on UPSERT)

Public API
──────────
  async save_session(session_id: str, facts_dict: dict, owner_id: str, workspace_id: str) -> None
  async load_session(session_id: str, owner_id: str, workspace_id: str) -> dict | None
  async init_db() -> None   (creates table if not exists)
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

logger = logging.getLogger("auralis.memory.db")

# ─── Engine (lazy singleton) ──────────────────────────────────────────────────

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker | None = None


def _get_engine() -> AsyncEngine:
    global _engine, _session_factory
    if _engine is None:
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            raise RuntimeError("DATABASE_URL must be explicitly configured")
        if database_url.startswith("postgres://"):
            database_url = database_url.replace(
                "postgres://", "postgresql+asyncpg://", 1
            )
        elif database_url.startswith("postgresql://"):
            database_url = database_url.replace(
                "postgresql://", "postgresql+asyncpg://", 1
            )

        # SQLAlchemy passes query parameters as asyncpg keyword arguments.
        parsed = urlparse(database_url)
        query_params = dict(parse_qsl(parsed.query))
        if "channel_binding" in query_params:
            raise ValueError("channel_binding is unsupported; configure a supported database DSN")
        if "sslmode" in query_params:
            if "ssl" in query_params:
                raise ValueError("Specify only one of sslmode and ssl")
            query_params["ssl"] = query_params.pop("sslmode")
        database_url = urlunparse(parsed._replace(query=urlencode(query_params)))

        _engine = create_async_engine(
            database_url,
            echo=False,
            pool_size=5,
            max_overflow=10,
            pool_pre_ping=True,
        )
        _session_factory = async_sessionmaker(
            _engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        logger.info("Async DB engine created")
    return _engine


# ─── DDL ─────────────────────────────────────────────────────────────────────

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS customer_sessions (
    id              UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id      VARCHAR(255) NOT NULL UNIQUE,
    user_id         VARCHAR(320),
    company_name    VARCHAR(255),
    persona_label   VARCHAR(64),
    objections_json JSONB        NOT NULL DEFAULT '[]',
    tools_json      JSONB        NOT NULL DEFAULT '[]',
    budget_signal   VARCHAR(128),
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now()
);

ALTER TABLE customer_sessions ADD COLUMN IF NOT EXISTS user_id VARCHAR(320);
ALTER TABLE customer_sessions ADD COLUMN IF NOT EXISTS workspace_id VARCHAR(64);
ALTER TABLE customer_sessions ADD COLUMN IF NOT EXISTS messages_json JSONB NOT NULL DEFAULT '[]';
ALTER TABLE customer_sessions ADD COLUMN IF NOT EXISTS title VARCHAR(255);

CREATE INDEX IF NOT EXISTS idx_customer_sessions_session_id
    ON customer_sessions (session_id);
"""


async def init_db() -> None:
    """Create the customer_sessions table if it does not already exist."""
    engine = _get_engine()
    async with engine.begin() as conn:
        for stmt in _CREATE_TABLE_SQL.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
    logger.info("customer_sessions table initialised.")



# ─── Public API ───────────────────────────────────────────────────────────────


async def save_session(
    session_id: str,
    facts_dict: dict[str, Any],
    owner_id: str | None = None,
    workspace_id: str | None = None,
    messages: list[dict[str, Any]] | None = None,
) -> None:
    """
    Upsert session facts into customer_sessions.

    Parameters
    ----------
    session_id : Unique session identifier (e.g. user_id or conversation UUID).
    facts_dict : Output of ConversationMemory.get_facts().
    owner_id   : The user ID that owns this session.
    """
    if not owner_id or not workspace_id:
        raise ValueError("Authenticated owner and workspace are required")
    _get_engine()  # ensure engine is initialised

    now = datetime.now(tz=UTC)
    objections_json = json.dumps(facts_dict.get("objections_raised", []))
    tools_json = json.dumps(facts_dict.get("tools_mentioned", []))
    messages_json = json.dumps(messages or [])

    upsert_sql = text("""
        INSERT INTO customer_sessions
            (session_id, user_id, workspace_id, company_name, persona_label,
             objections_json, tools_json, budget_signal, messages_json,
             created_at, updated_at)
        VALUES
            (:session_id, :user_id, :workspace_id, :company_name, :persona_label,
             CAST(:objections_json AS jsonb), CAST(:tools_json AS jsonb),
             :budget_signal, CAST(:messages_json AS jsonb), :now, :now)
        ON CONFLICT (session_id) DO UPDATE SET
            user_id         = EXCLUDED.user_id,
            workspace_id    = EXCLUDED.workspace_id,
            company_name    = EXCLUDED.company_name,
            persona_label   = EXCLUDED.persona_label,
            objections_json = EXCLUDED.objections_json,
            tools_json      = EXCLUDED.tools_json,
            budget_signal   = EXCLUDED.budget_signal,
            messages_json   = EXCLUDED.messages_json,
            updated_at      = EXCLUDED.updated_at
        WHERE customer_sessions.user_id = EXCLUDED.user_id
          AND customer_sessions.workspace_id = EXCLUDED.workspace_id
        RETURNING session_id
    """)

    params = {
        "session_id": session_id,
        "user_id": owner_id,
        "workspace_id": workspace_id,
        "company_name": facts_dict.get("company_name"),
        "persona_label": facts_dict.get("persona_label"),
        "objections_json": objections_json,
        "tools_json": tools_json,
        "budget_signal": facts_dict.get("budget_signal"),
        "messages_json": messages_json,
        "now": now,
    }

    async with _session_factory() as session, session.begin():  # type: ignore[misc]
        result = await session.execute(upsert_sql, params)
        if result.fetchone() is None:
            raise PermissionError("Session belongs to another owner or workspace")

    logger.debug("Session saved for authenticated owner")


async def load_session(
    session_id: str, owner_id: str | None = None, workspace_id: str | None = None
) -> dict[str, Any] | None:
    """
    Load persisted session facts for a given session_id.

    Returns
    -------
    dict with same shape as ConversationMemory.get_facts(), or None if not found.
    Raises PermissionError if the session belongs to a different owner.
    """
    if not owner_id or not workspace_id:
        raise ValueError("Authenticated owner and workspace are required")
    _get_engine()

    select_sql = text("""
        SELECT user_id, workspace_id, company_name, persona_label, objections_json, tools_json, budget_signal, messages_json
        FROM   customer_sessions
        WHERE  session_id = :session_id
          AND  user_id = :owner_id
          AND  workspace_id = :workspace_id
        LIMIT  1
    """)

    async with _session_factory() as session:  # type: ignore[misc]
        result = await session.execute(
            select_sql,
            {"session_id": session_id, "owner_id": owner_id, "workspace_id": workspace_id},
        )
        row = result.fetchone()

    if row is None:
        logger.debug("No conversation found for authenticated owner")
        return None

    facts: dict[str, Any] = {
        "company_name": row.company_name,
        "persona_label": row.persona_label,
        "objections_raised": row.objections_json or [],
        "tools_mentioned": row.tools_json or [],
        "budget_signal": row.budget_signal,
        "messages": row.messages_json or [],
    }
    logger.debug("Session loaded for authenticated owner")
    return facts


async def list_sessions(owner_id: str, workspace_id: str) -> list[dict[str, Any]]:
    """List all sessions belonging to owner_id and workspace_id."""
    _get_engine()
    select_sql = text("""
        SELECT session_id, company_name, persona_label, updated_at, messages_json, title as custom_title
        FROM   customer_sessions
        WHERE  user_id = :owner_id AND workspace_id = :workspace_id
        ORDER BY updated_at DESC
    """)
    async with _session_factory() as session:  # type: ignore[misc]
        result = await session.execute(
            select_sql, {"owner_id": owner_id, "workspace_id": workspace_id}
        )
        rows = result.fetchall()

    res = []
    for row in rows:
        custom_title = row.custom_title
        company_title = row.company_name
        preview = "No messages yet"
        auto_title = None

        if row.messages_json and len(row.messages_json) > 0:
            msgs = row.messages_json
            # Use first user message as the conversation title fallback
            first_user = next((m for m in msgs if m.get("role") == "user"), None)
            if first_user:
                first_content = first_user.get("content", "")
                auto_title = first_content[:40] + (
                    "..." if len(first_content) > 40 else ""
                )

            # Use last user message as preview
            last_user = next(
                (m for m in reversed(msgs) if m.get("role") == "user"), None
            )
            if last_user:
                last_content = last_user.get("content", "")
                preview = last_content[:120] + (
                    "..." if len(last_content) > 120 else ""
                )

        final_title = custom_title or auto_title or company_title or "New Chat"

        res.append(
            {
                "session_id": row.session_id,
                "company_name": company_title,
                "title": final_title,
                "persona_label": row.persona_label,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                "preview": preview,
            }
        )
    return res


async def delete_session(session_id: str, owner_id: str, workspace_id: str) -> None:
    """Hard-delete only a session owned by the authenticated user/workspace."""
    if not owner_id or not workspace_id:
        raise ValueError("Authenticated owner and workspace are required")
    _get_engine()
    delete_sql = text("DELETE FROM customer_sessions WHERE session_id = :sid AND user_id = :owner_id AND workspace_id = :workspace_id")
    async with _session_factory() as session, session.begin():  # type: ignore[misc]
        result = await session.execute(delete_sql, {"sid": session_id, "owner_id": owner_id, "workspace_id": workspace_id})
        if result.rowcount != 1:
            raise PermissionError("Session not found for this owner or workspace")


async def rename_session(
    session_id: str, new_title: str, owner_id: str, workspace_id: str
) -> None:
    """Rename only a conversation owned by the authenticated user/workspace."""
    if not owner_id or not workspace_id:
        raise ValueError("Authenticated owner and workspace are required")
    _get_engine()
    update_sql = text("""
        UPDATE customer_sessions
        SET title = :title, updated_at = NOW()
        WHERE session_id = :session_id
          AND user_id = :owner_id
          AND workspace_id = :workspace_id
    """)
    async with _session_factory() as session, session.begin():
        result = await session.execute(update_sql, {
            "session_id": session_id,
            "title": new_title,
            "owner_id": owner_id,
            "workspace_id": workspace_id,
        })
        if result.rowcount != 1:
            raise PermissionError("Session not found for this owner or workspace")
