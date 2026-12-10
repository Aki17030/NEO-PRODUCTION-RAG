"""Amazon OpenSearch Serverless vector index management, upsert, and semantic retrieval."""

from __future__ import annotations

from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

import boto3
from opensearchpy import AWSV4SignerAuth, OpenSearch, RequestsHttpConnection

from app.config import get_settings


def _extract_host(endpoint: str) -> str:
    """Normalize an OpenSearch Serverless endpoint URL or hostname to its host."""
    cleaned = endpoint.strip()
    if "://" in cleaned:
        parsed = urlparse(cleaned)
        return parsed.netloc or parsed.path.strip("/")
    return cleaned.strip("/")


@lru_cache(maxsize=1)
def get_opensearch_client() -> OpenSearch:
    """Return a cached OpenSearch Serverless client authenticated with runtime IAM credentials."""
    settings = get_settings()
    if not settings.opensearch_endpoint:
        raise RuntimeError("OPENSEARCH_ENDPOINT is not configured.")

    credentials = boto3.Session().get_credentials()
    if credentials is None:
        raise RuntimeError("AWS credentials are not available for OpenSearch Serverless.")

    auth = AWSV4SignerAuth(credentials, settings.aws_region, "aoss")
    host = _extract_host(settings.opensearch_endpoint)
    return OpenSearch(
        hosts=[{"host": host, "port": 443}],
        http_auth=auth,
        use_ssl=True,
        verify_certs=True,
        connection_class=RequestsHttpConnection,
        timeout=30,
    )


def ensure_index_exists() -> str:
    """Ensure the configured OpenSearch Serverless k-NN index exists and return its name."""
    settings = get_settings()
    client = get_opensearch_client()
    index_name = settings.opensearch_index_name

    if not client.indices.exists(index=index_name):
        body = {
            "settings": {
                "index": {
                    "knn": True,
                }
            },
            "mappings": {
                "properties": {
                    "embedding": {
                        "type": "knn_vector",
                        "dimension": settings.embed_dim,
                        "method": {
                            "name": "hnsw",
                            "space_type": "cosinesimil",
                            "engine": "faiss",
                        },
                    },
                    "namespace": {"type": "keyword"},
                    "chunk_id": {"type": "keyword"},
                    "document_id": {"type": "keyword"},
                    "filename": {"type": "keyword"},
                    "chunk_index": {"type": "integer"},
                    "text": {"type": "text"},
                }
            },
        }
        client.indices.create(index=index_name, body=body)
    return index_name


def upsert_chunks(vectors: list[dict[str, Any]], namespace: str = "default") -> int:
    """Index embedded document chunks into OpenSearch Serverless in batches."""
    if not vectors:
        return 0
    client = get_opensearch_client()
    index_name = ensure_index_exists()
    batch_size = 100
    total = 0
    for i in range(0, len(vectors), batch_size):
        batch = vectors[i : i + batch_size]
        bulk_body: list[dict[str, Any]] = []
        for item in batch:
            meta = item.get("metadata", {})
            # OpenSearch Serverless vector collections require auto-generated _id.
            bulk_body.append({"index": {"_index": index_name}})
            bulk_body.append(
                {
                    "chunk_id": item.get("id", ""),
                    "namespace": namespace,
                    "embedding": item["values"],
                    "document_id": meta.get("document_id", ""),
                    "filename": meta.get("filename", "unknown"),
                    "chunk_index": meta.get("chunk_index", 0),
                    "text": meta.get("text", ""),
                }
            )
        client.bulk(body=bulk_body)
        total += len(batch)
    return total


def query_vectors(
    query_embedding: list[float],
    top_k: int | None = None,
    namespace: str = "default",
) -> list[dict[str, Any]]:
    """Query OpenSearch Serverless for the top-K most relevant document chunks."""
    settings = get_settings()
    client = get_opensearch_client()
    index_name = ensure_index_exists()
    k = top_k if top_k is not None else settings.top_k

    body = {
        "size": k,
        "query": {
            "knn": {
                "embedding": {
                    "vector": query_embedding,
                    "k": k,
                    "filter": {"term": {"namespace": namespace}},
                }
            }
        },
    }
    res = client.search(index=index_name, body=body)
    hits = res.get("hits", {}).get("hits", [])
    results: list[dict[str, Any]] = []
    for hit in hits:
        source = hit.get("_source", {})
        score = hit.get("_score", 0.0) or 0.0
        results.append(
            {
                "id": source.get("chunk_id") or hit.get("_id", ""),
                "score": round(float(score), 4),
                "document_id": source.get("document_id", ""),
                "filename": source.get("filename", "unknown"),
                "chunk_index": source.get("chunk_index", 0),
                "text": source.get("text", ""),
            }
        )
    return results
