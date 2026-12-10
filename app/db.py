"""PostgreSQL access, schema helpers, and audit logging."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

_pool: ConnectionPool | None = None


def get_pool() -> ConnectionPool:
    """Return or initialize the PostgreSQL connection pool."""
    global _pool
    if _pool is None:
        settings = get_settings()
        if not settings.database_url:
            raise RuntimeError("DATABASE_URL is not configured.")
        _pool = ConnectionPool(
            conninfo=settings.database_url,
            min_size=1,
            max_size=10,
            kwargs={"row_factory": dict_row},
            open=True,
        )
    return _pool


def close_pool() -> None:
    """Close the connection pool on application shutdown."""
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_conn() -> Iterator[psycopg.Connection[Any]]:
    """Yield a pooled PostgreSQL connection."""
    pool = get_pool()
    with pool.connection() as conn:
        yield conn


def check_db_ready() -> bool:
    """Verify PostgreSQL connectivity for readiness probes."""
    settings = get_settings()
    if not settings.database_url:
        return False
    try:
        with get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        return True
    except Exception:
        return False


def init_schema() -> None:
    """Apply infra/schema.sql to the configured PostgreSQL database."""
    schema_path = Path(__file__).resolve().parent.parent / "infra" / "schema.sql"
    sql = schema_path.read_text(encoding="utf-8")
    settings = get_settings()
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not configured.")
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)


def log_audit(event_type: str, actor: str, details: dict[str, Any] | None = None) -> str:
    """Record an application audit event."""
    event_id = str(uuid.uuid4())
    payload = json.dumps(details or {})
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO audit_logs (id, event_type, actor, details_json)
                VALUES (%s, %s, %s, %s::jsonb)
                """,
                (event_id, event_type, actor, payload),
            )
        conn.commit()
    return event_id


def log_guardrail_event(
    direction: str,
    rule_name: str,
    triggered: bool,
    details: dict[str, Any] | None = None,
) -> str:
    """Record an input or output guardrail evaluation."""
    event_id = str(uuid.uuid4())
    payload = json.dumps(details or {})
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO guardrail_events (id, direction, rule_name, triggered, details_json)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                """,
                (event_id, direction, rule_name, triggered, payload),
            )
        conn.commit()
    return event_id


def create_document(
    doc_id: str,
    filename: str,
    content_type: str,
    s3_key: str,
    uploaded_by: str,
) -> dict[str, Any]:
    """Insert a new document record in pending_upload status."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO documents (id, filename, content_type, s3_key, status, uploaded_by)
                VALUES (%s, %s, %s, %s, 'pending_upload', %s)
                RETURNING *
                """,
                (doc_id, filename, content_type, s3_key, uploaded_by),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row)


def update_document_status(
    doc_id: str,
    status: str,
    chunk_count: int | None = None,
    error_message: str | None = None,
) -> dict[str, Any] | None:
    """Update document ingestion status and optional chunk count or error."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE documents
                SET status = %s,
                    chunk_count = COALESCE(%s, chunk_count),
                    error_message = %s,
                    updated_at = NOW()
                WHERE id = %s
                RETURNING *
                """,
                (status, chunk_count, error_message, doc_id),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row) if row else None


def get_document(doc_id: str) -> dict[str, Any] | None:
    """Fetch a single document record by ID."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM documents WHERE id = %s", (doc_id,))
            row = cur.fetchone()
    return dict(row) if row else None


def list_documents(limit: int = 100) -> list[dict[str, Any]]:
    """List uploaded documents ordered by most recent first."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM documents ORDER BY created_at DESC LIMIT %s",
                (limit,),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def create_approval(
    conversation_id: str | None,
    request_text: str,
    action_type: str,
    reason: str,
) -> dict[str, Any]:
    """Create a pending HITL approval request."""
    approval_id = str(uuid.uuid4())
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO approvals (id, conversation_id, request_text, action_type, reason, status)
                VALUES (%s, %s, %s, %s, %s, 'pending')
                RETURNING *
                """,
                (approval_id, conversation_id, request_text, action_type, reason),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row)


def list_approvals(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    """List approval requests, optionally filtered by status."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            if status:
                cur.execute(
                    "SELECT * FROM approvals WHERE status = %s ORDER BY created_at DESC LIMIT %s",
                    (status, limit),
                )
            else:
                cur.execute(
                    "SELECT * FROM approvals ORDER BY created_at DESC LIMIT %s",
                    (limit,),
                )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def decide_approval(
    approval_id: str,
    decision: str,
    decided_by: str,
    decision_note: str | None = None,
) -> dict[str, Any] | None:
    """Record an approval or rejection decision without executing destructive actions."""
    if decision not in ("approved", "rejected"):
        raise ValueError("Decision must be 'approved' or 'rejected'.")
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE approvals
                SET status = %s,
                    decided_by = %s,
                    decision_note = %s,
                    decided_at = NOW()
                WHERE id = %s
                RETURNING *
                """,
                (decision, decided_by, decision_note, approval_id),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row) if row else None


def save_feedback(
    message_id: str | None,
    conversation_id: str | None,
    rating: int,
    comment: str | None = None,
) -> dict[str, Any]:
    """Persist user feedback for a chat response."""
    if rating not in (-1, 1):
        raise ValueError("Rating must be 1 or -1.")
    feedback_id = str(uuid.uuid4())
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO feedback (id, message_id, conversation_id, rating, comment)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING *
                """,
                (feedback_id, message_id, conversation_id, rating, comment),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row)


def get_admin_metrics() -> dict[str, Any]:
    """Return aggregate operational metrics for the admin dashboard."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS count FROM documents")
            doc_count = cur.fetchone()["count"]
            cur.execute("SELECT COUNT(*) AS count FROM documents WHERE status = 'indexed'")
            indexed_count = cur.fetchone()["count"]
            cur.execute("SELECT COUNT(*) AS count FROM conversations")
            conv_count = cur.fetchone()["count"]
            cur.execute("SELECT COUNT(*) AS count FROM messages")
            msg_count = cur.fetchone()["count"]
            cur.execute("SELECT COUNT(*) AS count FROM approvals WHERE status = 'pending'")
            pending_approvals = cur.fetchone()["count"]
            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE rating = 1) AS positive,
                    COUNT(*) FILTER (WHERE rating = -1) AS negative
                FROM feedback
                """
            )
            fb = cur.fetchone()
            cur.execute("SELECT * FROM audit_logs ORDER BY created_at DESC LIMIT 20")
            recent_audit = [dict(r) for r in cur.fetchall()]
    return {
        "documents_total": doc_count,
        "documents_indexed": indexed_count,
        "conversations_total": conv_count,
        "messages_total": msg_count,
        "approvals_pending": pending_approvals,
        "feedback_positive": fb["positive"],
        "feedback_negative": fb["negative"],
        "recent_audit_logs": recent_audit,
    }


def get_guardrail_metrics() -> dict[str, Any]:
    """Return guardrail evaluation counts and recent events."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    COUNT(*) AS total_checks,
                    COUNT(*) FILTER (WHERE triggered = TRUE) AS triggered_count,
                    COUNT(*) FILTER (WHERE direction = 'input' AND triggered = TRUE) AS input_blocked,
                    COUNT(*) FILTER (WHERE direction = 'output' AND triggered = TRUE) AS output_blocked
                FROM guardrail_events
                """
            )
            summary = dict(cur.fetchone())
            cur.execute("SELECT * FROM guardrail_events ORDER BY created_at DESC LIMIT 25")
            recent = [dict(r) for r in cur.fetchall()]
    return {
        "summary": summary,
        "recent_events": recent,
    }
