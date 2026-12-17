# Enterprise AI Operations Agent

[![CI](https://github.com/saqib-bhat/Enterprise-AI-Operation-Agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/saqib-bhat/Enterprise-AI-Operation-Agent/actions/workflows/ci.yml)

An AI operations assistant that answers business questions from a sales, inventory and vendor database and from company policy documents. It shows the evidence for every answer and refuses when it cannot check one.

## Features

- Questions about figures become a typed, validated query. Code turns that into parameterised SQL, so no model ever writes SQL or a number
- A word the agent does not understand, such as "excluding", leads to a refusal, not to an answer that ignores it
- Policy answers quote sentences from the documents word for word, with document, section and page
- A second check compares every answer with the dates, names and figure in the question
- Runs without an LLM. An optional Groq model helps to read unusual wording, under the same checks
- FAISS + Sentence Transformers for CPU-friendly retrieval
- FastAPI REST API
- Docker / Docker Compose
- CI on every push: tests, answer scores, lint, type checks, a dependency vulnerability scan and Docker builds
- Scored on 356 labelled questions ([results](#answer-quality))

## Architecture

```text
Question (API or web page)
   |
   v
Question reader: rules, then an optional model for unclear wording
   |
   +-- cannot be read or not recorded -------> Refuse and say why
   |
   +-- figures ----> typed query --> parameterised SQL --> SQLite (read-only)
   |                                                        |
   +-- policy -----> FAISS sections --> best sentences      |
                          |                                 |
                          v                                 v
                       Evidence: source sentences, rows, calculations
                          |
                          v
                       Answer written by code from the evidence
                          |
                          v
                       Verifier: does it fit the question and the evidence?
                          |
                 +--------+--------+
                 |                 |
               Answer            Refuse
```

## Project Structure

```text
ENTERPRISE AI OPERATIONS AGENT/
│
├── app/
│   ├── agent/
│   │   ├── graph.py
│   │   ├── question.py      reads a question with rules
│   │   ├── query_spec.py    typed query and the SQL built from it
│   │   ├── planner.py       optional model reading
│   │   ├── evidence.py
│   │   ├── tool_executor.py
│   │   ├── verifier.py
│   │   └── response.py
│   │
│   ├── api/
│   │   ├── main.py
│   │   └── routes/
│   │       └── chat.py
│   │
│   ├── evaluation/          labelled questions and scorer
│   │
│   ├── llm/
│   │   └── providers.py
│   │
│   ├── rag/
│   │   ├── embeddings.py
│   │   ├── ingestion.py
│   │   ├── passages.py      sections and sentences
│   │   └── retrieval.py
│   │
│   ├── tools/
│   │   ├── calculator_tool.py
│   │   ├── data_analysis_tool.py
│   │   └── sql_tool.py
│   │
│   └── config.py
│
├── data/
│   ├── documents/
│   ├── policies/            text of the sample policies
│   ├── raw/
│   ├── processed/
│   └── operations.db
│
├── vector_store/
│   ├── index.faiss
│   └── metadata.json
│
├── tests/
│
├── frontend/
│
├── scripts/
│
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── uv.lock
├── .env.example
├── .dockerignore
└── README.md
```

## Tech Stack

**Python 3.12 · FastAPI · Uvicorn · LangGraph · SQLAlchemy · SQLite · NumPy · Sentence Transformers · FAISS · PyTorch CPU · Streamlit · Docker**

## Configuration

The agent works without a language model (`LLM_PROVIDER=mock`). With a Groq key, a model reads data questions whose wording the rules do not understand. It only fills in the fields of the typed query, and the result is checked against the question before it runs. The default model is `openai/gpt-oss-20b`. Another model must support strict JSON schema output; see [Groq's structured outputs page](https://console.groq.com/docs/structured-outputs). On 17 December 2026 a live run with this model raised the held-out score for answerable questions from 86.4% to 90.9%, with no wrong figures after two fixes. `llama-3.1-8b-instant` returned 404 on the same key. A free Groq key allows 100 requests a day; when they run out, the agent falls back to refusing unclear questions.

```env
LLM_PROVIDER=groq
GROQ_API_KEY=your_api_key
GROQ_MODEL=openai/gpt-oss-20b
DATABASE_URL=sqlite:///./data/operations.db
VECTOR_STORE_PATH=./vector_store
LOG_LEVEL=INFO
```

Never commit `.env` or API keys. `.env.example` is safe to commit.

Docker Compose reads these values from `.env`. Use `mock` to run without a model:

```env
LLM_PROVIDER=mock
DATABASE_URL=sqlite:///./data/operations.db
VECTOR_STORE_PATH=./vector_store
LOG_LEVEL=INFO
```

## Run Locally

You need Python 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/). Install the locked dependencies into `.venv` and create your settings file:

```powershell
uv sync --all-groups
Copy-Item .env.example .env
```

Skip the copy if you already have an `.env` file, because it would overwrite your settings. The first policy question downloads the embedding model from Hugging Face.

Activate the virtual environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

Run the API:

```powershell
uvicorn app.api.main:app --reload
```

In a second terminal, run the Streamlit frontend:

```powershell
streamlit run frontend/streamlit_app.py
```

Open `http://127.0.0.1:8501`. The local frontend defaults to `http://127.0.0.1:8000`; override it with `API_URL` when needed.

If the PDFs in `data/documents` change, rebuild the RAG index:

```powershell
python scripts/ingest_documents.py
```

If the CSV files in `data/raw` change, load them into the database. Rows that fail a check are listed with their line number, the good rows are stored, and the command returns an error code:

```powershell
python scripts/initialize_database.py
```

Health check:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/health"
```

Chat example:

```powershell
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8000/chat" `
  -Method POST `
  -ContentType "application/json" `
  -Body '{"query":"What was July revenue?"}'
```

## Run with Docker

```powershell
docker compose build --no-cache
docker compose up -d
```

Check the container:

```powershell
docker compose ps
```

Stop:

```powershell
docker compose down
```

The API is available at `http://127.0.0.1:8000` and Streamlit at `http://127.0.0.1:8501`. Inside Compose, Streamlit reaches the API through `http://app:8000`.

The Docker image installs **CPU-only PyTorch**, avoiding unnecessary CUDA/NVIDIA packages.

## Example Queries

SQL:

```text
What was July revenue?
```

RAG:

```text
What is the inventory reorder policy?
```

The API returns the query, answer, tools used, evidence, verification result, and errors.

## RAG Pipeline

1. Each PDF is split into its numbered sections. Tables and broken lines are left out.
2. FAISS finds the sections closest in meaning to the question.
3. Each sentence is scored by meaning and by the rare words it shares with the question.
4. If the best sentence scores below a limit, the agent says that the documents do not answer the question.
5. Otherwise the best sentences are quoted word for word. The verifier rejects any line that is not in the source.

`returns_policy`, `warehouse_safety`, `data_access_policy`, `vendor_onboarding` and `stock_transfer_sop` are sample policies written for this project. Edit them in `data/policies` and run `python scripts/build_policy_pdfs.py`, then rebuild the index.

## Testing

Run all tests:

```powershell
uv run pytest -q
```

The RAG integration tests are skipped if the embedding model is not cached locally. CI downloads the model and runs them.

Run the other CI checks:

```powershell
uv run ruff check .
uv run mypy
uv audit --locked
```

### Answer quality

```powershell
uv run python -m app.evaluation.evaluator
```

The agent is scored on 356 labelled questions about figures, policies and things it cannot know. `scripts/build_evaluation_set.py` computes the expected figures from the CSV files with exact decimals and does not use the agent's code. An answer passes only if it shows exactly the expected figures, or cites the right document and quotes the right sentence. CI fails when a score drops below its limit or when one wrong figure is shown as verified.

Scores on 16 December 2026, without a language model:

| Questions | Answerable, correct | Unanswerable, refused | Wrong figures shown as verified |
|---|---|---|---|
| 292 used during development | 98.1% | 100% | 0 |
| 64 held out, never used for tuning | 86.4% | 90% | 0 |

The held-out row is the better guide to new questions. The goal for it is 95%. Most misses are questions that were refused because of their wording. All questions were written for this project, so scores with real users may differ.

`routing_eval.py` measures document retrieval alone: the right document comes first for 19 of 20 questions and is in the top three for all 20.

## Human approval queue

The API can record proposed `inventory_replenishment` and `purchase_order` actions for a human decision. Approval records are stored in a separate SQLite file (`APPROVAL_DATABASE_URL`, default `./data/approvals.db`) so workflow state does not share the operational analytics database. Proposal creation requires `APPROVAL_SUBMIT_TOKEN`; listing, reading, and deciding requests require the separate reviewer credential `APPROVAL_API_TOKEN`. When the required token is unset, that API operation returns `503` and remains disabled. Keep the submitter credential away from reviewers and the reviewer credential away from automated requesters.

```env
APPROVAL_DATABASE_URL=sqlite:///./data/approvals.db
APPROVAL_API_TOKEN=replace-with-a-long-random-reviewer-secret
APPROVAL_SUBMIT_TOKEN=replace-with-a-different-long-random-submitter-secret
```

- `POST /approvals` creates a pending request with a JSON payload.
- `GET /approvals?status=pending` lists requests; `GET /approvals/{id}` reads one.
- `POST /approvals/{id}/decision` records one `approved` or `rejected` decision, reviewer label, reason, and timestamp. A second decision returns `409`.

This increment records and gates decisions only. It does not create a purchase order, contact a vendor, or execute any external action. The submitter and reviewer labels are audit annotations; neither is verified as an individual identity by these shared bearer credentials. Configure distinct strong secrets and place the API behind your normal identity-aware access layer before using it beyond a trusted local environment.
## API

### `GET /health`

```json
{
  "status": "ok"
}
```

### `POST /chat`

Request:

```json
{
  "query": "What was July revenue?"
}
```

Response includes:

```json
{
  "query": "...",
  "answer": "...",
  "tools_used": ["sql"],
   "evidence": [
      {
         "source": "rag",
         "document": "inventory_policy.pdf",
         "page": 1,
         "section": "Reorder Thresholds",
         "excerpt": "...reorder threshold..."
      }
   ],
   "verification": {"ok": true, "attempts": 1},
   "errors": [],
   "latency": {}
}
```

Unsupported forecasting questions are refused because the agent does not contain a forecasting model. Empty queries return HTTP `422`.

## Known limitations

- About one in seven answerable questions in new wording is not answered correctly, see [answer quality](#answer-quality). Most are refused; rephrasing usually helps.
- A question outside the policy documents can occasionally get a quote that does not answer it. The quote is always real text with its source.
- Not supported: exclusions ("all regions except Europe"), medians, averages per month, and limits on totals.
- SQLite adds figures in floating point. Totals are tested to equal the exact decimal sums to the cent.
- `/chat` has no login or rate limit. Do not expose it publicly with a paid provider key.

## Current Status

| Component | Status |
|---|---|
| FastAPI | Working |
| Docker Compose | Built and started in CI |
| SQL Tool | Read-only URI, SQLite authorizer, query deadline and row cap |
| RAG Retrieval | Working |
| CPU Embeddings | Working |
| Verification | Checks dates, names, figures and quotes against the question and the evidence |
| Tests | Run in CI on every push |
| Answer quality | Scored in CI on 356 labelled questions |

## Design Goals

- Evidence-grounded answers, and a refusal when the evidence is missing
- Clear separation of planning, tools, generation, and verification
- CPU-friendly deployment
- Containerized execution
- Testable components
- Easy LLM provider replacement

## Deployment

Render deployments use the same repository and `main` branch. Deploy the backend and Streamlit services after changes. Configure the Streamlit service with:

```env
API_URL=https://your-api-service.onrender.com
```

The frontend uses `http://127.0.0.1:8000` locally, `http://app:8000` in Docker Compose, and the configured `API_URL` on Render.

## Secure execution foundation

SQL queries open the configured SQLite file in read-only URI mode, set
`query_only`, and pass through a SQLite authorizer that permits reads from the
`sales`, `inventory`, and `vendors` tables plus a bounded set of scalar and
aggregate functions. A single SQLite statement is executed; results are capped
and SQLite VM execution is interrupted at the configured deadline. SQL failures
return category-level messages without database paths or raw SQLite diagnostics.
The implementation does not use SQL text matching as its security boundary.

Every selected tool gets an execution ID, timestamps, status, and aggregate
result metadata in agent state. Input summaries omit query text and business
records. Tool wait time is bounded; a timed-out worker can continue only against
an isolated state copy, and SQLite also has an interruptible deadline. Groq
requests use configured timeouts and bounded retries; mock mode remains the
default and requires no external service. Request logs include a validated
correlation ID and avoid request bodies, authorization headers, and exception
contents. See [SECURITY.md](SECURITY.md) and [CONFIGURATION.md](CONFIGURATION.md).

