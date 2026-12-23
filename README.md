# Enterprise AI Operations Agent

[![CI](https://github.com/saqib-bhat/Enterprise-AI-Operation-Agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/saqib-bhat/Enterprise-AI-Operation-Agent/actions/workflows/ci.yml)

An AI operations assistant that answers business questions from a sales, inventory and vendor database and from company policy documents. It shows the evidence for every answer and refuses when it cannot check one.

**[Open the live demo](https://entopsaiagent-musf.onrender.com)** and choose a demo role, no account needed. It runs on a free server that sleeps when nobody uses it, so the first page can take about a minute.

## Features

- Questions about figures become a typed, validated query. Code turns that into parameterised SQL, so no model ever writes SQL or works out a figure
- Exclusions such as "all regions except Europe", and follow-ups such as "and for Asia Pacific?" or "by month"
- A word the agent does not understand leads to a refusal, not to an answer that ignores it
- Every answer opens with its main point. Code works out each figure, and the page shows the rows as a chart or a table
- Policy answers name the document, section and page, and the exact sentences are always one click away
- A second check compares every answer with the dates, names and figure in the question
- Runs without an LLM. An optional Groq model helps to read unusual wording, under the same checks
- Policy search with FAISS and a small embedding model on ONNX Runtime, light enough for a free 512 MB server
- Finds low stock, drafts purchase orders with their evidence, and creates each one exactly once after someone else approves it
- FastAPI REST API with login, four roles and usage limits
- A Users page where an admin adds people, sets their roles and blocks them
- A monitoring page for response times, failures, refusals and model cost ([details](#monitoring))
- Docker / Docker Compose
- CI on every push: tests, answer scores, lint, type checks, a dependency vulnerability scan and Docker builds
- Scored on 358 labelled questions ([results](#answer-quality))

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
│   ├── auth/                users, sessions and usage limits
│   │
│   ├── database/            tables, migrations and CSV loading
│   │
│   ├── evaluation/          labelled questions and scorer
│   │
│   ├── orders/              low stock, drafts, policy rules, sending
│   │
│   ├── monitoring.py        one row per request, without the question
│   ├── readiness.py         checks the database and the search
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
│   ├── sentences.npy        one vector per sentence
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
├── render.yaml              settings of the live demo
├── pyproject.toml
├── uv.lock
├── .env.example
├── .dockerignore
└── README.md
```

## Tech Stack

**Python 3.12 · FastAPI · Uvicorn · LangGraph · SQLAlchemy · PostgreSQL · Alembic · NumPy · FAISS · ONNX Runtime · HTML/CSS/JavaScript · Docker**

## Configuration

The agent works without a language model (`LLM_PROVIDER=mock`). With a Groq key, a model reads data questions whose wording the rules do not understand. It only fills in the fields of the typed query, and the result is checked against the question before it runs. The default model is `openai/gpt-oss-20b`. Another model must support strict JSON schema output; see [Groq's structured outputs page](https://console.groq.com/docs/structured-outputs). On 17 December 2026 a live run with this model raised the held-out score for answerable questions from 86.4% to 90.9%, with no wrong figures after two fixes. `llama-3.1-8b-instant` returned 404 on the same key. A free Groq key allows 100 requests a day; when they run out, the agent falls back to refusing unclear questions. Replies are saved for reuse, so a repeated question does not count again. The saved row holds a hash of the request, not the question.

The model also puts policy answers into plain words. It writes one line for each sentence it uses, and each line is checked against that sentence alone, so two rules cannot be merged into a new one. A line that adds a number, a limit or an option, or adds or drops a negation, is replaced by the sentence itself. These checks catch common mistakes, not every possible one, so the answer says that a model wrote it and links the exact wording. Without a model, the answer quotes the sentences.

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

Open `http://127.0.0.1:8000` and sign in with a demo account, or create your own user. The command asks for a password of at least 12 characters:

```powershell
python scripts/manage_user.py asha admin
```

That admin can add everyone else on the Users page: give a username, a role and a PIN of 4 digits, then pass them on. Another admin gets a password instead. The page also changes roles, sets new PINs and passwords, and blocks people. There is no public sign-up, because this is a company tool.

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

The image contains the embedding model, so the container downloads nothing when it starts. Compose limits the app to 512 MB, the size of the free server.

## Example Queries

SQL:

```text
What was July revenue?
```

RAG:

```text
What is the inventory reorder policy?
```

Purchase orders, for a requester or admin:

```text
Reorder anything low in WH-B
```

The API returns the query, answer, tools used, evidence, verification result, and errors.

## RAG Pipeline

1. Each PDF is split into its numbered sections. Tables and broken lines are left out.
2. FAISS finds the sections closest in meaning to the question.
3. Each sentence is scored by meaning and by the rare words it shares with the question.
4. If the best sentence scores below a limit, the agent says that the documents do not answer the question.
5. Otherwise the best sentence leads the answer and the others follow word for word, or a language model puts them into plain words. The verifier rejects any quoted line that is not in the source and any plain-language line that fails its checks.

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

The agent is scored on 358 labelled questions about figures, policies and things it cannot know. `scripts/build_evaluation_set.py` computes the expected figures from the CSV files with exact decimals and does not use the agent's code. An answer passes only if it shows exactly the expected figures, or cites the right document with the right sentence among its sources. CI fails when a score drops below its limit or when one wrong figure is shown as verified.

Scores on 23 December 2026, without a language model:

| Questions | Answerable, correct | Unanswerable, refused | Wrong figures shown as verified |
|---|---|---|---|
| 294 used during development | 98.1% | 100% | 0 |
| 64 held out, never used for tuning | 86.7% | 89.5% | 0 |

The held-out row is the better guide to new questions. The goal for it is 95%. Most misses are questions that were refused because of their wording. All questions were written for this project, so scores with real users may differ. When exclusions became supported, the one held-out question about them moved from the unanswerable to the answerable group.

`python -m app.evaluation.retrieval` measures document retrieval alone: the right document comes first for 19 of 20 questions and is in the top three for all 20.

## Purchase orders

Type "Reorder anything low in WH-B", or press "Draft orders for low stock" on the orders page:

1. **Find.** A product is low when its stock, plus what is already on order, is at or below its reorder point.
2. **Draft.** The quantity fills the warehouse up to the maximum stock. Of the vendors within 5% of the lowest price, the best rated one is chosen. Vendors rated below 3.5 are left out, as the onboarding policy requires. Lines for the same vendor and warehouse share one order.
3. **Check.** The draft shows the stock figures, the units sold in the last 90 days, every vendor quote and the policy sentences that apply. An order above $5,000 without three usable quotes cannot be approved.
4. **Decide.** The requester can change quantities. Someone else approves or rejects, with a reason. Every order needs approval, whatever its value.
5. **Send.** A background worker checks the stock again, then sends the order to the purchasing service. If the service does not answer, the worker tries up to five times with the same key, so an order is never created twice.

```text
pending --> approved --> created
   |            |
   |            +--> cancelled   stock arrived or the vendor's rating fell while it waited
   |            +--> failed      no success after five attempts; an approver can send it again
   +--> rejected
   +--> deleted      gone from every list; the audit log keeps who deleted it
```

Every step is written to an audit log that the app can add to but not change. The purchasing service is a sandbox inside this app under `/sandbox`; no real vendor is contacted.

Stock levels, reorder points and vendor quotes are sample data made by `scripts/generate_data.py`. Running `scripts/initialize_database.py` again puts the stock back to these figures. The app does not record deliveries yet, so a created order keeps counting as on order.

| Route | Who | What it does |
|---|---|---|
| `POST /orders/drafts` | requester, admin | Drafts orders for one `warehouse` or for all |
| `GET /orders`, `GET /orders/{id}` | requester (own), approver, admin | Lists orders, or shows one with its history. `?status=decided` lists who approved or rejected what |
| `PATCH /orders/{id}` | the person who requested it | Changes quantities before the decision |
| `DELETE /orders/{id}?version=` | requester (own), approver, admin | Deletes a draft nobody has decided yet |
| `POST /orders/{id}/decision` | approver, admin | Approves or rejects the version that was read |
| `POST /orders/{id}/retry` | approver, admin | Sends a failed order again |

## Users

| Route | Who | What it does |
|---|---|---|
| `GET /admin/users` | admin | Lists the users, never their PIN or password |
| `POST /admin/users` | admin | Adds a user |
| `PATCH /admin/users/{username}` | admin | Changes the role, PIN or password, blocks or unblocks |

A change signs that user out at once. Admins cannot block themselves or change their own role. Blocked users stay in the list, because approvals refer to their names.

## Monitoring

An admin finds the Monitoring page in the menu. It shows, for the last 24 hours, 7 days or 30 days:

- the median and 95th percentile response time, and the time of each step;
- how many questions were answered, refused or failed, and why;
- model calls, tokens and an estimate of their cost.

A failed answer shows the user a reference. Paste it on the page to see the type of error, the step and the line of code. Rows never hold the question, the answer or the text of an error, and are deleted after 30 days.

`GET /ready` checks that the tables are up to date, that the question role can read them and that the policy search works. A GitHub workflow calls it on the live demo twice an hour.

### Load test

```powershell
python scripts/load_test.py http://127.0.0.1:8000 --users 20
```

On 23 December 2026, with the server held to a tenth of a CPU core and 512 MB, which is what Render's free plan offers, 20 visitors at once made 140 requests and none failed. A question took 3.7 seconds in the median and 15.6 seconds at the 95th percentile. The process used at most 342 MB. The database ran outside this limit. CI repeats a shorter test in the container on every push.

The same test against the live demo that day also had no failures in 140 requests. A question took 2.0 seconds in the median and 5.5 seconds at the 95th percentile.

## API

### `GET /health` and `GET /ready`

`/health` says that the process runs. `/ready` says whether it can answer, and returns `503` if not:

```json
{
  "status": "ready",
  "checks": {"database": true, "search": true}
}
```

### Login

- `POST /login` with `username` and `password` (a PIN goes there too), or `POST /login/demo` with `role`, sets the session cookie.
- `GET /me` returns the signed-in user. `POST /logout` ends the session.

### `POST /chat`

Needs a signed-in user. More than 10 questions in a minute returns `429` with a `Retry-After` header.

Request:

```json
{
  "query": "What was July revenue?"
}
```

For a follow-up, also send the `context` of the last answer. It is the typed query of that answer. The server checks it like any other query, so an edited one can only ask for figures the user may see anyway.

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
   "latency": {"understand": 0.004, "sql": 0.006, "evidence": 0.001, "verify": 0.001, "write_answer": 0.003},
   "context": null
}
```

Unsupported forecasting questions are refused because the agent does not contain a forecasting model. Empty queries return HTTP `422`.

## Known limitations

- About one in seven answerable questions in new wording is not answered correctly, see [answer quality](#answer-quality). Most are refused; rephrasing usually helps.
- A question outside the policy documents can occasionally get a quote that does not answer it. The exact source text is always listed.
- A plain-language policy answer is written by a language model. Automatic checks catch changed numbers, limits and negations, not every possible change of meaning.
- Follow-ups cannot add a comparison ("and compared to 2025?") and work only after an answer with figures.
- Not supported: medians, averages per month, and limits on totals.
- Orders go to a sandbox, and deliveries are not recorded.

## Current Status

| Component | Status |
|---|---|
| FastAPI | Working |
| Docker Compose | Built and started in CI |
| SQL Tool | Read-only database role, read-only transaction, statement timeout and row cap |
| RAG Retrieval | Working |
| CPU Embeddings | Working |
| Monitoring | One row per request, admin page, readiness check |
| Purchase orders | Draft, approval and sending, tested for double approval, timeouts, crashes and changed stock |
| Login and roles | Four roles, tested against every route |
| Verification | Checks dates, names, figures and quotes against the question and the evidence |
| Tests | Run in CI on every push |
| Answer quality | Scored in CI on 358 labelled questions |

## Design Goals

- Evidence-grounded answers, and a refusal when the evidence is missing
- Clear separation of planning, tools, generation, and verification
- CPU-friendly deployment
- Containerized execution
- Testable components
- Easy LLM provider replacement

## Deployment

`render.yaml` describes the live demo: one free Render web service for the API and the interface, and a free Supabase project for PostgreSQL.

- Render deploys a commit on `main` only after CI has passed.
- The container updates the tables before the server starts. If that fails, Render keeps the previous version running.
- `DEMO_RESET=true` deletes the orders of demo visitors and restores the sample stock after midnight UTC. Orders of real users stay.
- Use Supabase's session pooler address (port 5432) for both database settings, because Render has no IPv6. The user names are `postgres.<project>` and `ops_reader.<project>`.
- `.github/workflows/uptime.yml` holds the address of the demo for the uptime check. Change it if the demo moves.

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

