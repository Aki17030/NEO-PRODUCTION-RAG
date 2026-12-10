"""AWS S3 and Amazon Bedrock client helpers."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

import boto3
from botocore.config import Config

from app.config import get_settings


@lru_cache(maxsize=1)
def get_s3_client():
    """Return a cached S3 client using SigV4."""
    settings = get_settings()
    return boto3.client(
        "s3",
        region_name=settings.aws_region,
        config=Config(signature_version="s3v4"),
    )


@lru_cache(maxsize=1)
def get_bedrock_runtime_client():
    """Return a cached Amazon Bedrock Runtime client."""
    settings = get_settings()
    return boto3.client(
        "bedrock-runtime",
        region_name=settings.aws_region,
    )


def create_presigned_upload_url(
    s3_key: str,
    content_type: str,
    expires_in: int = 900,
) -> str:
    """Generate a presigned S3 PUT URL for direct browser upload."""
    settings = get_settings()
    client = get_s3_client()
    return client.generate_presigned_url(
        ClientMethod="put_object",
        Params={
            "Bucket": settings.s3_bucket,
            "Key": s3_key,
            "ContentType": content_type,
        },
        ExpiresIn=expires_in,
    )


def download_s3_object(s3_key: str) -> bytes:
    """Download an object's bytes from the configured S3 bucket."""
    settings = get_settings()
    client = get_s3_client()
    response = client.get_object(Bucket=settings.s3_bucket, Key=s3_key)
    return response["Body"].read()


def embed_text(text: str) -> list[float]:
    """Generate a 1,024-dimension embedding using Amazon Titan Text Embeddings V2."""
    settings = get_settings()
    client = get_bedrock_runtime_client()
    body = json.dumps(
        {
            "inputText": text,
            "dimensions": settings.embed_dim,
            "normalize": True,
        }
    )
    response = client.invoke_model(
        modelId=settings.bedrock_embed_model,
        body=body,
        contentType="application/json",
        accept="application/json",
    )
    payload = json.loads(response["body"].read())
    return payload["embedding"]


def generate_chat_response(
    system_prompt: str,
    messages: list[dict[str, str]],
    max_tokens: int = 1024,
    temperature: float = 0.2,
) -> str:
    """Call Amazon Bedrock Nova Lite using the Converse API."""
    settings = get_settings()
    client = get_bedrock_runtime_client()

    converse_messages: list[dict[str, Any]] = []
    for msg in messages:
        role = "user" if msg["role"] == "user" else "assistant"
        converse_messages.append(
            {
                "role": role,
                "content": [{"text": msg["content"]}],
            }
        )

    response = client.converse(
        modelId=settings.bedrock_chat_model,
        system=[{"text": system_prompt}],
        messages=converse_messages,
        inferenceConfig={
            "maxTokens": max_tokens,
            "temperature": temperature,
        },
    )
    output_content = response["output"]["message"]["content"]
    text_parts = [block["text"] for block in output_content if "text" in block]
    return "\n".join(text_parts).strip()
