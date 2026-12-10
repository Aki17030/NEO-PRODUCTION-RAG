# Setup & Operations — NEO — The Production RAG

## Services
1. **AWS S3 & Bedrock**: Configure a private S3 bucket with CORS `PUT` allowed from your frontend origin, and enable Bedrock access for `amazon.titan-embed-text-v2:0` and `amazon.nova-lite-v1:0`.
2. **Amazon OpenSearch Serverless**:
   - Create a **Vector search** collection in your `AWS_REGION` and configure a network policy (allowing access from your EC2/local IP or VPC) and a data access policy granting your runtime IAM role/user index and document permissions (`aoss:CreateIndex`, `aoss:UpdateIndex`, `aoss:DescribeIndex`, `aoss:ReadDocument`, `aoss:WriteDocument`) on `index/<collection-name>/*`.
   - Grant the runtime IAM role/user `aoss:APIAccessAll` on the collection ARN.
   - Set `OPENSEARCH_ENDPOINT` in `.env` (e.g., `https://<collection-id>.us-east-1.aoss.amazonaws.com`). `app/vector.py` creates the 1,024-dimension cosine k-NN index (`neo-rag-index`) automatically if it does not exist.
3. **PostgreSQL**: Set `DATABASE_URL` in `.env` and run `python scripts/init_db.py` to apply `infra/schema.sql`.

## Guardrails, HITL & Observability
- **Guardrails** (`app/guardrails.py`): Deterministic input/output checks block prompt-injection and credential-leakage patterns, logging evaluations to `guardrail_events`.
- **HITL Approvals**: When `HITL_ENABLED=true`, destructive/privileged requests create a `pending` record in `approvals` and do **not** execute the action.
- **Rius Observability** (`app/observability.py`): Optional; set `RIUS_API_KEY` and `RIUS_SERVICE_NAME=neo-production-rag`, or set `RIUS_DISABLED=true`.
