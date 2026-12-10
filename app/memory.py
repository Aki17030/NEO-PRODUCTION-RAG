"""Conversation persistence and recent-turn memory retrieval."""

from __future__ import annotations

import json
import uuid
from typing import Any

from app.config import get_settings
from app.db import get_conn


def ensure_conversation(conversation_id: str | None, title: str, user_id: str) -> str:
    """Return an existing conversation ID or create a new conversation."""
    cid = conversation_id or str(uuid.uuid4())
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO conversations (id, title, user_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET updated_at = NOW()
                """,
                (cid, title[:120], user_id),
            )
        conn.commit()
    return cid


def save_message(
    conversation_id: str,
    role: str,
    content: str,
    sources: list[dict[str, Any]] | None = None,
    guardrail_status: str = "passed",
) -> dict[str, Any]:
    """Persist a chat message turn."""
    msg_id = str(uuid.uuid4())
    sources_json = json.dumps(sources or [])
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO messages (id, conversation_id, role, content, sources_json, guardrail_status)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s)
                RETURNING *
                """,
                (msg_id, conversation_id, role, content, sources_json, guardrail_status),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row)


def get_conversation_messages(conversation_id: str, limit: int = 100) -> list[dict[str, Any]]:
    """Return all messages in a conversation ordered chronologically."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT * FROM messages
                WHERE conversation_id = %s
                ORDER BY created_at ASC
                LIMIT %s
                """,
                (conversation_id, limit),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def get_recent_turns(conversation_id: str, turns: int | None = None) -> list[dict[str, str]]:
    """Return the most recent N user/assistant turn pairs for conversational context."""
    settings = get_settings()
    max_turns = turns if turns is not None else settings.memory_turns
    if max_turns <= 0:
        return []
    limit = max_turns * 2
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT role, content FROM (
                    SELECT role, content, created_at
                    FROM messages
                    WHERE conversation_id = %s
                    ORDER BY created_at DESC
                    LIMIT %s
                ) sub
                ORDER BY created_at ASC
                """,
                (conversation_id, limit),
            )
            rows = cur.fetchall()
    return [{"role": r["role"], "content": r["content"]} for r in rows]
