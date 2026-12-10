<div align="center">

# NEO — The Production RAG

### Enterprise Knowledge Assistant with RAG, LangGraph, AWS Bedrock, and Automated AWS Deployment

**Document intelligence · Conversational memory · Guardrails · Human review · Observability · CI/CD**

</div>

---

## Overview

**NEO — The Production RAG** is a streamlined, full-stack enterprise knowledge assistant that answers natural-language questions over uploaded organizational documents using retrieval-augmented generation (RAG). It combines a FastAPI backend, LangGraph orchestration, Amazon Bedrock models (`Nova Lite` + `Titan Text Embeddings V2`), persistent local ChromaDB vector search, and PostgreSQL-backed conversation history with a lightweight HTML/CSS/JS dashboard.

> **Project status:** Reference implementation. The demo identity context (`demo-user`) is not a real authentication/authorization system, and HITL approval decisions record human review without executing destructive operations.

## Quick Start

1. Create and activate a Python 3.11+ virtual environment, then install dependencies:
   ```bash
   python -m pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in your AWS and PostgreSQL settings. ChromaDB stores its local index under `CHROMA_DATA_PATH`.
3. Initialize PostgreSQL:
   ```bash
   python scripts/init_db.py
   ```
4. Run FastAPI:
   ```bash
   python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
   ```
5. Open **http://127.0.0.1:8000** (OpenAPI docs at **http://127.0.0.1:8000/api/docs**).

## Run with Docker

```bash
docker build -t neo-production-rag:local .
docker run --rm --name neo-production-rag --env-file .env -e CHROMA_DATA_PATH=/data/chroma -v neo-chroma:/data/chroma -p 8000:8000 neo-production-rag:local
```

## CI/CD Deployment to AWS

The workflow in `.github/workflows/ci-cd.yml` runs `ruff` and `pytest`, builds and pushes a commit-tagged Docker image to Amazon ECR (`ECR_REPOSITORY_NAME`, e.g. `neo-production-rag`), and deploys on the EC2 self-hosted runner (`[self-hosted, linux, x64, neo-ec2]`) using `/opt/neo/.env`.

The EC2 deploy workflow mounts `/opt/neo/chroma` into the container so indexed vectors survive container updates. See [docs/SETUP.md](docs/SETUP.md) for AWS, ChromaDB, PostgreSQL, Guardrails/HITL, and Rius observability details.
