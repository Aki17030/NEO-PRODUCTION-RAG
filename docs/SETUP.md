# Setup & Operations — NEO — The Production RAG

## Services
1. **AWS S3 & Bedrock**: Configure a private S3 bucket with CORS `PUT` allowed from your frontend origin, and enable Bedrock access for `amazon.titan-embed-text-v2:0` and `amazon.nova-lite-v1:0`.
2. **ChromaDB**: The application uses a local persistent ChromaDB collection with cosine similarity. Set `CHROMA_DATA_PATH` to a writable directory. The EC2 deployment mounts `/opt/neo/chroma` at `/data/chroma`, so vectors survive container replacements. Back up this directory along with the source S3 documents.
3. **PostgreSQL**: Set `DATABASE_URL` in `.env` and run `python -m scripts.init_db` to apply `infra/schema.sql`.

## Guardrails, HITL & Observability
- **Guardrails** (`app/guardrails.py`): Deterministic input/output checks block prompt-injection and credential-leakage patterns, logging evaluations to `guardrail_events`.
- **HITL Approvals**: When `HITL_ENABLED=true`, destructive/privileged requests create a `pending` record in `approvals` and do **not** execute the action.
- **Rius Observability** (`app/observability.py`): Optional; set `RIUS_API_KEY` and `RIUS_SERVICE_NAME=neo-production-rag`, or set `RIUS_DISABLED=true`.
