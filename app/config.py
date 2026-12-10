"""Runtime configuration for NEO — The Production RAG."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "NEO — The Production RAG"
    demo_actor: str = "demo-user"

    # AWS & Bedrock
    aws_region: str = "us-east-1"
    s3_bucket: str = "your-private-document-bucket"
    bedrock_embed_model: str = "amazon.titan-embed-text-v2:0"
    bedrock_chat_model: str = "amazon.nova-lite-v1:0"
    embed_dim: int = 1024

    # Local persistent vector store (mount this path on the EC2 host in production)
    chroma_data_path: str = "./chroma_data"

    # PostgreSQL
    database_url: str = ""

    # Workflow
    hitl_enabled: bool = True
    memory_turns: int = 6

    # Observability (GlassFlow Rius)
    rius_api_key: str = ""
    rius_service_name: str = "neo-production-rag"
    rius_disabled: bool = False
    rius_capture_content: bool = False

    # Chunking & retrieval defaults
    chunk_size: int = 900
    chunk_overlap: int = 150
    top_k: int = 5
    min_relevance: float = 0.25


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
