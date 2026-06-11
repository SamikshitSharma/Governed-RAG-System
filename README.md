# Governed Enterprise RAG System

A governed Retrieval-Augmented Generation platform for enterprise knowledge access. The system combines document ingestion, embeddings, vector retrieval, role-based access control, trust scoring, faithfulness evaluation, evidence-backed responses, audit logging, a FastAPI backend, a Next.js frontend, and Azure Container Apps deployment assets.

![System UI](./screenshot.png)

## What This Project Demonstrates

Traditional RAG systems can retrieve sensitive information, answer without enough evidence, or produce responses that are difficult to audit. This project adds a governance layer around RAG so responses are controlled by user role, grounded in retrieved sources, scored for trust and faithfulness, and refused when the system cannot answer safely.

## Architecture

```text
User
  -> Next.js command-center UI
  -> Next.js API proxy routes
  -> FastAPI backend
  -> Governed RAG pipeline
       -> Document ingestion and preprocessing
       -> Embeddings generation
       -> ChromaDB vector store
       -> Authority-aware retrieval
       -> RBAC and trust decision gate
       -> Evidence-backed answer generation
       -> Faithfulness and hallucination-risk checks
       -> Audit logging
```

## Repository Contents

| Path | Purpose |
| --- | --- |
| `app/` | Next.js frontend and API proxy routes |
| `api/` | FastAPI application, ingest endpoints, and API Dockerfile |
| `data/raw_documents/` | Small synthetic sample corpus safe for public demos |
| `infra/` | Azure Bicep deployment template |
| `*.py` at repo root | Core ingestion, retrieval, governance, evaluation, and CLI modules |
| `runtime_http_verify.py` | Runtime smoke-test helper for local API validation |
| `deploy.ps1` | Azure Container Apps deployment helper |

## Data and Metrics

The public repository includes only a small synthetic enterprise-policy sample corpus:

- 9 sample documents
- Approximately 25 KB of text
- Approximately 3.7K words

The private internal/NDA corpus used for validation is not included in this repository. It was processed locally with the NDA ingestion profile:

- 439 NDA files processed
- Approximately 12,771-12,775 chunks generated
- 0 failed files during ingestion

Logged validation metrics from project runs:

- 83 query evaluations
- 53 answered queries
- 30 governance or safety refusals
- Average trust score overall: 0.546
- Average trust score on answered queries: 0.774
- Average faithfulness on answered queries: 0.941
- Maximum faithfulness score: 1.0

These are project validation metrics from logged test queries, not a public benchmark score.

## Governance Model

The backend maps each user role to allowed document authorities. Retrieval is filtered by authorized authority before generation, and the decision gate can refuse responses for weak evidence, insufficient access, high risk, or faithfulness failure.

Representative roles:

- `public`: public-only information
- `employee`: public and employee handbook information
- `auditor`: evidence-focused access to governed records
- `manager`: public, employee, engineering, and management information
- `executive`: executive, financial, legal, and strategic information
- `admin`: administrative override

## Prerequisites

- Python 3.11
- Node.js 20 or newer
- npm
- Docker, for container builds
- Azure CLI, for cloud deployment
- Optional OpenAI and Anthropic API keys

The system can run in local fallback mode for embeddings and answer extraction. API keys enable hosted model-backed embeddings, generation, and faithfulness judging where configured.

## Local Setup

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
py -3.11 -m pip install -r requirements.txt
npm install
Copy-Item .env.example .env
```

Edit `.env` locally. Do not commit `.env` or real credentials.

```env
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
BACKEND_API_BASE_URL=http://127.0.0.1:8000
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
EMBEDDING_BACKEND=local
```

## Run Locally

Start the backend:

```powershell
npm run dev:api
```

Start the frontend in another terminal:

```powershell
npm run dev:ui
```

Open the UI at `http://localhost:3000`.

The API exposes:

- `GET /health`
- `GET /documents`
- `GET /vector-stats`
- `POST /query`
- `POST /ingest`
- `DELETE /ingest/{doc_id}`

## Ingest Documents

Seed or refresh the sample corpus:

```powershell
py -3.11 main.py ingest --replace-existing
```

Ingest a private NDA corpus locally:

```powershell
py -3.11 main.py ingest --profile nda --replace-existing --source-dir "<path-to-private-nda-folder>"
```

Private corpora, generated vector stores, embeddings, and audit logs are intentionally ignored by Git.

## Query From CLI

```powershell
py -3.11 main.py query --question "What is the company mission?" --user-id demo --user-role public
py -3.11 main.py query --question "What are the Q4 revenue metrics?" --user-id demo --user-role executive
```

## Runtime Verification

With the backend running at `http://127.0.0.1:8000`, run:

```powershell
py -3.11 runtime_http_verify.py
```

The verifier checks vector-store stats and representative role-based query behavior.

## Build

Frontend:

```powershell
npm run build
```

Backend container:

```powershell
docker build -t governed-rag-api -f api/Dockerfile .
```

Frontend container:

```powershell
docker build -t governed-rag-ui -f Dockerfile .
```

## Azure Deployment

`deploy.ps1` provisions and updates Azure Container Apps, Azure Container Registry, Key Vault, Log Analytics, and Azure Files-backed Chroma persistence through `infra/main.bicep`.

Required local environment variables or `.env` values:

```env
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
```

Optional deployment overrides:

```env
AZURE_RESOURCE_GROUP=rag-rg
AZURE_LOCATION=eastus
AZURE_ACR_NAME=<globally-unique-acr-name>
AZURE_KEY_VAULT_NAME=<globally-unique-key-vault-name>
```

Deploy:

```powershell
.\deploy.ps1
```

## Security and Publication Notes

- Do not commit `.env`, API keys, credentials, private documents, logs, vector databases, embeddings, or generated audit traces.
- `data/raw_documents/` contains a synthetic sample corpus for public demonstration.
- NDA-derived files and generated vector stores must remain local or in controlled private storage.
- Audit logs can contain prompts, source traces, retrieved snippets, local paths, and operational metadata; they are ignored by Git.
- Azure names in examples are placeholders or local deployment defaults, not credentials.

## License

This project is licensed under the GNU Affero General Public License v3.0 or later. AGPL is used because the project is a networked AI service; it preserves copyleft obligations for modified versions deployed as hosted services, not only redistributed binaries.

See [LICENSE](./LICENSE).
