# Reference

Details behind the [README](../README.md): the routes, purchase orders, policy search, the language model, monitoring and deployment. [DECISIONS.md](../DECISIONS.md) explains why the app is built this way.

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

### Example

The first command signs in and keeps the session. In PowerShell:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/login/demo" -Method POST -ContentType "application/json" -Body '{"role":"viewer"}' -SessionVariable session
Invoke-RestMethod -WebSession $session -Uri "http://127.0.0.1:8000/chat" -Method POST -ContentType "application/json" -Body '{"query":"What was July revenue?"}'
```

With curl:

```bash
curl --cookie-jar session.txt --json '{"role":"viewer"}' http://127.0.0.1:8000/login/demo
curl --cookie session.txt --json '{"query":"What was July revenue?"}' http://127.0.0.1:8000/chat
```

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

## Policy search

1. Each PDF is split into its numbered sections. Tables and broken lines are left out.
2. FAISS finds the sections closest in meaning to the question.
3. Each sentence is scored by meaning and by the rare words it shares with the question.
4. Without a model, the best sentence must reach a score of 0.6, or the agent says that the documents do not answer the question. With a model, sentences from 0.5 on are shown to it, and it says whether they answer the question.
5. For an answer, the best sentence leads the answer and the others follow word for word, or a language model puts them into plain words. The verifier rejects any quoted line that is not in the source and any plain-language line that fails its checks.

`returns_policy`, `warehouse_safety`, `data_access_policy`, `vendor_onboarding` and `stock_transfer_sop` are sample policies written for this project. Edit them in `data/policies` and run `python scripts/build_policy_pdfs.py`, then rebuild the index.

## Language model

The agent works without a language model (`LLM_PROVIDER=mock`). With a Groq key, a model reads data questions whose wording the rules do not understand. It only fills in the fields of the typed query, and the result is checked against the question before it runs. The default model is `openai/gpt-oss-20b`. Another model must support strict JSON schema output; see [Groq's structured outputs page](https://console.groq.com/docs/structured-outputs). On 17 December 2026 a live run with this model raised the held-out score for answerable questions from 86.4% to 90.9%, with no wrong figures after two fixes. `llama-3.1-8b-instant` returned 404 on the same key. A free Groq key allows 100 requests a day; when they run out, the agent works as it does without a model. Replies are saved for reuse, so a repeated question does not count again. The saved row holds a hash of the request, not the question.

The model also decides whether the policy sentences that were found answer the question, and puts them into plain words. It writes one line for each sentence it uses, and each line is checked against that sentence alone, so two rules cannot be merged into a new one. A line that adds a number, a limit or an option, or adds or drops a negation, is replaced by the sentence itself. These checks catch common mistakes, not every possible one, so the answer says that a model wrote it and links the exact wording. Without a model, the answer quotes the sentences.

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

The last two lines are for `http://127.0.0.1` only. Leave them out on a public server. [CONFIGURATION.md](../CONFIGURATION.md) lists every setting.

Never commit `.env` or API keys. `.env.example` is safe to commit.

Docker Compose reads the same `.env`.

## Changing the data

Rebuild the policy index after a change to the PDFs in `data/documents`:

```powershell
uv run python scripts/ingest_documents.py
```

Load the CSV files again after a change in `data/raw`. Rows that fail a check are listed with their line number, the good rows are stored, and the command returns an error code:

```powershell
uv run python scripts/initialize_database.py
```

## Monitoring

An admin finds the Monitoring page in the menu. It shows, for the last 24 hours, 7 days or 30 days:

- the median and 95th percentile response time, and the time of each step;
- how many questions were answered, refused or failed, and why;
- model calls, tokens and an estimate of their cost.

A failed answer shows the user a reference. Paste it on the page to see the type of error, the step and the line of code. Rows never hold the question, the answer or the text of an error, and are deleted after 30 days.

`GET /ready` checks that the tables are up to date, that the question role can read them and that the policy search works. `.github/workflows/uptime.yml` calls it on the live demo on a schedule. While the free server sleeps, Render's bot check can turn that call away, and the workflow then fails although the site is fine.

### Load test

```powershell
python scripts/load_test.py http://127.0.0.1:8000 --users 20
```

On 23 December 2026, with the server held to a tenth of a CPU core and 512 MB, which is what Render's free plan offers, 20 visitors at once made 140 requests and none failed. A question took 3.7 seconds in the median and 15.6 seconds at the 95th percentile. The process used at most 342 MB. The database ran outside this limit. CI repeats a shorter test in the container on every push.

The same test against the live demo that day also had no failures in 140 requests. A question took 2.0 seconds in the median and 5.5 seconds at the 95th percentile.

## Deployment

`render.yaml` describes the live demo: one free Render web service for the API and the interface, and a free Supabase project for PostgreSQL.

- Render deploys a commit on `main` only after CI has passed.
- The container updates the tables before the server starts. If that fails, Render keeps the previous version running.
- `DEMO_RESET=true` deletes the orders of demo visitors and restores the sample stock after midnight UTC. Orders of real users stay.
- Use Supabase's session pooler address (port 5432) for both database settings, because Render has no IPv6. The user names are `postgres.<project>` and `ops_reader.<project>`.
- `.github/workflows/uptime.yml` holds the address of the demo. Change it if the demo moves.

## Limits on running a question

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
contents. See [SECURITY.md](../SECURITY.md) and [CONFIGURATION.md](../CONFIGURATION.md).

## Project Structure

```text
.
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
│   └── raw/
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
├── docs/                    this file and the screenshots
├── CONFIGURATION.md         every setting
├── DECISIONS.md             why it is built this way
├── SECURITY.md
└── README.md
```
