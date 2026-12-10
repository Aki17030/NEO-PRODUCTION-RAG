"""Persistent local ChromaDB storage and semantic retrieval."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import chromadb

from app.config import get_settings

COLLECTION_NAME = "neo-rag"


@lru_cache(maxsize=1)
def get_chroma_collection() -> Any:
    """Return the persistent Chroma collection used for document chunks."""
    settings = get_settings()
    client = chromadb.PersistentClient(path=settings.chroma_data_path)
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def upsert_chunks(vectors: list[dict[str, Any]], namespace: str = "default") -> int:
    """Persist embedded document chunks in ChromaDB."""
    if not vectors:
        return 0

    collection = get_chroma_collection()
    collection.upsert(
        ids=[str(item["id"]) for item in vectors],
        embeddings=[item["values"] for item in vectors],
        metadatas=[
            {
                "namespace": namespace,
                "document_id": str(item.get("metadata", {}).get("document_id", "")),
                "filename": str(item.get("metadata", {}).get("filename", "unknown")),
                "chunk_index": int(item.get("metadata", {}).get("chunk_index", 0)),
                "text": str(item.get("metadata", {}).get("text", "")),
            }
            for item in vectors
        ],
    )
    return len(vectors)


def query_vectors(
    query_embedding: list[float],
    top_k: int | None = None,
    namespace: str = "default",
) -> list[dict[str, Any]]:
    """Query ChromaDB and return cosine similarity scores with chunk metadata."""
    settings = get_settings()
    collection = get_chroma_collection()
    total = collection.count()
    if total == 0:
        return []
    requested_k = top_k if top_k is not None else settings.top_k
    if requested_k <= 0:
        return []
    result = collection.query(
        query_embeddings=[query_embedding],
        n_results=min(requested_k, total),
        where={"namespace": namespace},
        include=["metadatas", "distances"],
    )

    ids = (result.get("ids") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    results: list[dict[str, Any]] = []
    for chunk_id, metadata, distance in zip(ids, metadatas, distances, strict=False):
        metadata = metadata or {}
        results.append(
            {
                "id": chunk_id,
                "score": round(1.0 - float(distance), 4),
                "document_id": metadata.get("document_id", ""),
                "filename": metadata.get("filename", "unknown"),
                "chunk_index": metadata.get("chunk_index", 0),
                "text": metadata.get("text", ""),
            }
        )
    return results
