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
- FastAPI REST API with login, four roles and usage limits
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
   +-- figures ----> typed query --> parameterised SQL --> PostgreSQL (read-only role)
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
│   │   ├── access.py        who may call a route, and how often
│   │   └── routes/
│   │
│   ├── approvals/           stored approval requests
│   │
│   ├── auth/                users, sessions and usage limits
│   │
│   ├── database/            tables, migrations and CSV loading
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
│   └── processed/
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

**Python 3.12 · FastAPI · Uvicorn · LangGraph · SQLAlchemy · PostgreSQL · Alembic · NumPy · Sentence Transformers · FAISS · PyTorch CPU · HTML/CSS/JavaScript · Docker**

## Configuration

The agent works without a language model (`LLM_PROVIDER=mock`). With a Groq key, a model reads data questions whose wording the rules do not understand. It only fills in the fields of the typed query, and the result is checked against the question before it runs. The default model is `openai/gpt-oss-20b`. Another model must support strict JSON schema output; see [Groq's structured outputs page](https://console.groq.com/docs/structured-outputs). On 17 December 2026 a live run with this model raised the held-out score for answerable questions from 86.4% to 90.9%, with no wrong figures after two fixes. `llama-3.1-8b-instant` returned 404 on the same key. A free Groq key allows 100 requests a day; when they run out, the agent falls back to refusing unclear questions.

```env
LLM_PROVIDER=groq
GROQ_API_KEY=your_api_key
GROQ_MODEL=openai/gpt-oss-20b
DATABASE_URL=postgresql://ops:ops@127.0.0.1:5432/operations
READONLY_DATABASE_URL=postgresql://ops_reader:ops_reader@127.0.0.1:5432/operations
VECTOR_STORE_PATH=./vector_store
LOG_LEVEL=INFO
COOKIE_SECURE=false
DEMO_LOGIN=true
```

The last two lines are for `http://127.0.0.1` only. Leave them out on a public server. [CONFIGURATION.md](CONFIGURATION.md) lists every setting.

Never commit `.env` or API keys. `.env.example` is safe to commit.

Docker Compose reads these values from `.env`. Use `mock` to run without a model:

```env
LLM_PROVIDER=mock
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

Start PostgreSQL. With Docker:

```powershell
docker compose up -d db
```

Or use a PostgreSQL server you have installed (version 13 or newer), and create the role and database once:

```powershell
psql -U postgres -c "CREATE ROLE ops LOGIN CREATEROLE CREATEDB PASSWORD 'ops'"
psql -U postgres -c "CREATE DATABASE operations OWNER ops"
```

Create the tables and load the CSV files. Run this again after every update; it is safe to repeat:

```powershell
python scripts/initialize_database.py
```

Run the API:

```powershell
uvicorn app.api.main:app --reload
```

Open `http://127.0.0.1:8000` and sign in with a demo account, or create your own user. The command asks for a password:

```powershell
python scripts/manage_user.py asha admin
```

The API serves the web interface from `frontend/` itself, so there is no second process and no build step.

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

Chat example. The first command signs in and keeps the session:

```powershell
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8000/login/demo" `
  -Method POST `
  -ContentType "application/json" `
  -Body '{"role":"viewer"}' `
  -SessionVariable session

Invoke-RestMethod `
  -WebSession $session `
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

The API and the web interface are both at `http://127.0.0.1:8000`.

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

The tests need a running PostgreSQL server, see [Run Locally](#run-locally). They create their own database and remove it afterwards.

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

`python -m app.evaluation.retrieval` measures document retrieval alone: the right document comes first for 19 of 20 questions and is in the top three for all 20.

## Human approval queue

The API records proposed `inventory_replenishment` and `purchase_order` actions for a human decision. A requester proposes, and someone else decides. The names come from the login, so the record shows who really asked and who really approved.

- `POST /approvals` creates a pending request with a JSON payload. For requesters and admins.
- `GET /approvals?status=pending` lists requests; `GET /approvals/{id}` reads one. Requesters see only their own.
- `POST /approvals/{id}/decision` records one `approved` or `rejected` decision with a reason. For approvers and admins. Deciding your own request returns `403`, a second decision `409`.

It records decisions only. It does not create a purchase order, contact a vendor or take any other outside action. [SECURITY.md](SECURITY.md) has the full table of roles.

## API

### `GET /health`

```json
{
  "status": "ok"
}
```

### Login

- `POST /login` with `username` and `password`, or `POST /login/demo` with `role`, sets the session cookie.
- `GET /me` returns the signed-in user. `POST /logout` ends the session.

### `POST /chat`

Needs a signed-in user. More than 10 questions in a minute returns `429` with a `Retry-After` header.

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
- Proposing and approving orders works through the API only. The web page for it is not built yet.

## Current Status

| Component | Status |
|---|---|
| FastAPI | Working |
| Docker Compose | Built and started in CI |
| SQL Tool | Read-only database role, read-only transaction, statement timeout and row cap |
| RAG Retrieval | Working |
| CPU Embeddings | Working |
| Login and roles | Four roles, tested against every route |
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

Render deployments use the same repository and `main` branch. One web service runs the API and serves the interface at its root URL.

## Secure execution foundation

Questions run through the PostgreSQL role `ops_reader`, which can read `sales`,
`inventory` and `vendors` and nothing else. Every query also runs in a read-only
transaction with a statement timeout and a row cap, and only one statement is
accepted. SQL failures return category-level messages without addresses or raw
database messages.
The implementation does not use SQL text matching as its security boundary.

Every selected tool gets an execution ID, timestamps, status, and aggregate
result metadata in agent state. Input summaries omit query text and business
records. Tool wait time is bounded; a timed-out worker can continue only against
an isolated state copy, and PostgreSQL stops the query at its own deadline. Groq
requests use configured timeouts and bounded retries; mock mode remains the
default and requires no external service. Request logs include a validated
correlation ID and avoid request bodies, authorization headers, and exception
contents. See [SECURITY.md](SECURITY.md) and [CONFIGURATION.md](CONFIGURATION.md).

