"""FastAPI application and API routes for NEO — The Production RAG."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app.aws import create_presigned_upload_url
from app.config import get_settings
from app.db import (
    check_db_ready,
    close_pool,
    create_document,
    decide_approval,
    get_admin_metrics,
    get_document,
    get_guardrail_metrics,
    list_approvals,
    list_documents,
    log_audit,
    save_feedback,
)
from app.graph import run_rag_workflow
from app.memory import ensure_conversation, get_conversation_messages, save_message
from app.observability import init_observability
from worker.ingest import ingest_document

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_observability()
    yield
    close_pool()


app = FastAPI(
    title="NEO — The Production RAG",
    version="1.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


# --- Request / Response Models ---


class UploadRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", max_length=120)


class CompleteUploadRequest(BaseModel):
    document_id: str = Field(..., min_length=1)


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1)
    conversation_id: str | None = None


class FeedbackRequest(BaseModel):
    message_id: str | None = None
    conversation_id: str | None = None
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=1000)


class ApprovalDecisionRequest(BaseModel):
    decision: Literal["approved", "rejected"]
    decision_note: str | None = Field(default=None, max_length=1000)


# --- UI & Health Routes ---


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    """Serve the NEO — The Production RAG web dashboard."""
    settings = get_settings()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"app_name": settings.app_name},
    )


@app.get("/health/live")
def health_live() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "alive", "service": "neo-production-rag"}


@app.get("/health/ready")
def health_ready() -> dict[str, Any]:
    """Readiness probe verifying PostgreSQL and core configuration."""
    settings = get_settings()
    db_ok = check_db_ready()
    if not db_ok:
        raise HTTPException(status_code=503, detail="Database is not ready.")
    return {
        "status": "ready",
        "database": "connected",
        "opensearch_configured": bool(settings.opensearch_endpoint),
        "s3_bucket": settings.s3_bucket,
    }


# --- Document Routes ---


ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".csv", ".json"}


@app.post("/api/documents/uploads")
def request_upload(payload: UploadRequest) -> dict[str, Any]:
    """Create a document record and return a presigned S3 PUT URL."""
    settings = get_settings()
    doc_id = str(uuid.uuid4())
    safe_name = Path(payload.filename).name
    if Path(safe_name).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Allowed file types: PDF, TXT, MD, CSV, JSON.")
    s3_key = f"uploads/{doc_id}/{safe_name}"

    doc = create_document(
        doc_id=doc_id,
        filename=safe_name,
        content_type=payload.content_type,
        s3_key=s3_key,
        uploaded_by=settings.demo_actor,
    )
    upload_url = create_presigned_upload_url(s3_key=s3_key, content_type=payload.content_type)
    log_audit("document_upload_requested", settings.demo_actor, {"document_id": doc_id, "filename": safe_name})
    return {
        "document": doc,
        "upload_url": upload_url,
    }


@app.post("/api/documents/complete")
def complete_upload(payload: CompleteUploadRequest) -> dict[str, Any]:
    """Complete upload and synchronously ingest and index the document."""
    settings = get_settings()
    doc = get_document(payload.document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    if doc["status"] == "indexed":
        return {"document": doc}
    if doc["status"] == "processing":
        raise HTTPException(status_code=409, detail="Document is already processing.")

    try:
        updated = ingest_document(doc, actor=settings.demo_actor)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Ingestion failed: {exc}") from exc

    return {"document": updated}


@app.get("/api/documents")
def get_documents() -> dict[str, Any]:
    """List uploaded documents."""
    return {"documents": list_documents()}


# --- Chat & Memory Routes ---


@app.post("/api/chat")
def chat(payload: ChatRequest) -> dict[str, Any]:
    """Run the LangGraph RAG workflow for a user question."""
    settings = get_settings()
    conversation_id = ensure_conversation(
        conversation_id=payload.conversation_id,
        title=payload.question[:80],
        user_id=settings.demo_actor,
    )

    save_message(
        conversation_id=conversation_id,
        role="user",
        content=payload.question,
    )

    result = run_rag_workflow(
        conversation_id=conversation_id,
        question=payload.question,
        actor=settings.demo_actor,
    )

    assistant_msg = save_message(
        conversation_id=conversation_id,
        role="assistant",
        content=result["answer"],
        sources=result.get("sources", []),
        guardrail_status=result.get("guardrail_status", "passed"),
    )

    log_audit(
        "chat_turn_completed",
        settings.demo_actor,
        {
            "conversation_id": conversation_id,
            "guardrail_status": result.get("guardrail_status", "passed"),
            "hitl_approval_id": result.get("hitl_approval_id"),
        },
    )

    return {
        "conversation_id": conversation_id,
        "message_id": assistant_msg["id"],
        "answer": result["answer"],
        "sources": result.get("sources", []),
        "guardrail_status": result.get("guardrail_status", "passed"),
        "hitl_approval_id": result.get("hitl_approval_id"),
    }


@app.get("/api/conversations/{conversation_id}/messages")
def conversation_messages(conversation_id: str) -> dict[str, Any]:
    """Retrieve persisted messages for a conversation."""
    messages = get_conversation_messages(conversation_id)
    return {"conversation_id": conversation_id, "messages": messages}


# --- Feedback, Approvals & Admin Routes ---


@app.post("/api/feedback")
def submit_feedback(payload: FeedbackRequest) -> dict[str, Any]:
    """Record user feedback for an assistant answer."""
    settings = get_settings()
    record = save_feedback(
        message_id=payload.message_id,
        conversation_id=payload.conversation_id,
        rating=payload.rating,
        comment=payload.comment,
    )
    log_audit("feedback_submitted", settings.demo_actor, {"feedback_id": record["id"], "rating": payload.rating})
    return {"feedback": record}


@app.get("/api/approvals")
def get_approvals(status: str | None = None) -> dict[str, Any]:
    """List HITL approval requests."""
    return {"approvals": list_approvals(status=status)}


@app.post("/api/approvals/{approval_id}/decision")
def record_approval_decision(approval_id: str, payload: ApprovalDecisionRequest) -> dict[str, Any]:
    """Record a human decision for an approval request (does not auto-execute)."""
    settings = get_settings()
    updated = decide_approval(
        approval_id=approval_id,
        decision=payload.decision,
        decided_by=settings.demo_actor,
        decision_note=payload.decision_note,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Approval request not found.")
    log_audit(
        "approval_decided",
        settings.demo_actor,
        {"approval_id": approval_id, "decision": payload.decision},
    )
    return {"approval": updated}


@app.get("/api/admin/metrics")
def admin_metrics() -> dict[str, Any]:
    """Return operational metrics and recent audit logs."""
    return get_admin_metrics()


@app.get("/api/admin/guardrails")
def admin_guardrails() -> dict[str, Any]:
    """Return guardrail evaluation counts and recent events."""
    return get_guardrail_metrics()
