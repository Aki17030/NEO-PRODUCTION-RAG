"""Document extraction, chunking, embedding, and OpenSearch Serverless indexing."""

from __future__ import annotations

import io
from typing import Any

from pypdf import PdfReader

from app.aws import download_s3_object, embed_text
from app.config import get_settings
from app.db import log_audit, update_document_status
from app.observability import trace_span
from app.vector import upsert_chunks


def extract_text(raw_bytes: bytes, filename: str, content_type: str = "") -> str:
    """Extract plain text from PDF or text-based documents."""
    lower = filename.lower()
    if lower.endswith(".pdf") or content_type == "application/pdf":
        reader = PdfReader(io.BytesIO(raw_bytes))
        pages = [page.extract_text() or "" for page in reader.pages]
        return "\n\n".join(pages).strip()
    return raw_bytes.decode("utf-8", errors="replace").strip()


def chunk_text(text: str, chunk_size: int = 900, overlap: int = 150) -> list[str]:
    """Split text into overlapping character chunks."""
    if not text:
        return []
    if chunk_size <= overlap:
        raise ValueError("chunk_size must be greater than overlap.")
    chunks: list[str] = []
    start = 0
    step = chunk_size - overlap
    while start < len(text):
        piece = text[start : start + chunk_size].strip()
        if piece:
            chunks.append(piece)
        start += step
    return chunks


def ingest_document(doc: dict[str, Any], actor: str = "demo-user") -> dict[str, Any]:
    """Download a document from S3, embed its chunks, and index into OpenSearch Serverless."""
    settings = get_settings()
    doc_id = doc["id"]
    filename = doc["filename"]
    s3_key = doc["s3_key"]
    content_type = doc.get("content_type", "application/octet-stream")

    update_document_status(doc_id, "processing")
    try:
        with trace_span("ingest.document", {"document_id": doc_id, "filename": filename}):
            raw_bytes = download_s3_object(s3_key)
            text = extract_text(raw_bytes, filename, content_type)
            if not text:
                raise ValueError("Document contains no extractable text.")

            pieces = chunk_text(
                text,
                chunk_size=settings.chunk_size,
                overlap=settings.chunk_overlap,
            )
            vectors: list[dict[str, Any]] = []
            for idx, piece in enumerate(pieces):
                vec = embed_text(piece)
                vectors.append(
                    {
                        "id": f"{doc_id}::chunk_{idx}",
                        "values": vec,
                        "metadata": {
                            "document_id": doc_id,
                            "filename": filename,
                            "chunk_index": idx,
                            "text": piece,
                        },
                    }
                )

            upsert_chunks(vectors)
            updated = update_document_status(doc_id, "indexed", chunk_count=len(vectors))
            log_audit(
                "document_indexed",
                actor,
                {"document_id": doc_id, "filename": filename, "chunks": len(vectors)},
            )
            return updated or doc
    except Exception as exc:
        update_document_status(doc_id, "failed", error_message=str(exc))
        log_audit(
            "document_ingest_failed",
            actor,
            {"document_id": doc_id, "filename": filename, "error": str(exc)},
        )
        raise
