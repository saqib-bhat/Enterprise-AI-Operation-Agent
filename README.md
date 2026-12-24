# Enterprise AI Operations Agent

[![CI](https://github.com/saqib-bhat/Enterprise-AI-Operation-Agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/saqib-bhat/Enterprise-AI-Operation-Agent/actions/workflows/ci.yml)

An assistant for an operations team. It answers questions about sales, inventory, vendors and company policy, shows the evidence for each answer, and refuses when it cannot check one. It also finds low stock and drafts purchase orders that a second person has to approve.

**[Open the live demo](https://entopsaiagent-musf.onrender.com)** and press a demo role. You need no account. The free server sleeps when nobody uses it, so the first page can take about a minute.

![A question that compares revenue by region, answered with the percentage changes and a chart](docs/images/answer.png)

## Try it

| Sign in as | Do this | What it shows |
|---|---|---|
| Viewer | Ask "Compare revenue by region between 2025 and 2026", then "and only for Electronics?" | Figures from the database, and a follow-up |
| Viewer | Ask "How do I handle a data breach?" | A policy answer with its document, section and page |
| Viewer | Ask "What will revenue be next year?" | A refusal, because the app has no forecast |
| Requester | Ask "Reorder anything low in WH-B" | Draft orders with stock figures, vendor quotes and policy rules |
| Approver | Open Purchase orders and approve one of them | The order is sent once and gets an order number |

![A draft purchase order with its stock figures and the policy rules it meets](docs/images/order.png)

## What makes it different

- **No model writes SQL or works out a figure.** A question becomes a typed query with a fixed set of fields. Code turns that into parameterised SQL and calculates the results.
- **Every answer is checked against the question.** A second check looks for the dates, names and figures that the question asked for. A word the app does not understand leads to a refusal, not to an answer that ignores it.
- **Policy answers keep their source.** The exact sentences stay one click away. When a language model puts them into plain words, each line is checked against its own sentence.
- **It works without a language model.** An optional Groq model helps with unusual wording and policy answers. When its daily limit is used up, the app falls back to its rules.
- **An order is created at most once.** Every attempt to send it carries the same key, also after a timeout or a crash. Nobody can approve their own order, and the database enforces that too.
- **Answer quality is measured on every push.** CI fails when a score drops below its limit.

## How it works

```mermaid
flowchart TD
    Q[Question] --> R{Reader: rules first,<br/>then an optional model}
    R -->|cannot be read| N[Refuse and say why]
    R -->|figures| S[Typed query] --> D[(PostgreSQL,<br/>read-only role)]
    R -->|policy| F[FAISS search] --> P[Best matching sentences]
    D --> E[Evidence]
    P --> E
    E --> A[Write the answer] --> V{Does it fit the question<br/>and the evidence?}
    V -->|yes| O[Answer with its sources]
    V -->|no| N
```

Purchase orders stay outside this flow, because the part that answers questions can only read:

```mermaid
flowchart LR
    L[Low stock] --> P[pending]
    P -->|someone else approves| A[approved]
    P --> X[rejected or deleted]
    A -->|worker sends it with one key| C[created]
    A -->|no success after 5 attempts| F[failed]
    A -->|stock or vendor changed| K[cancelled]
```

**Built with** Python 3.12, FastAPI, LangGraph, SQLAlchemy, Alembic, PostgreSQL, FAISS, ONNX Runtime, plain HTML/CSS/JavaScript, Docker and GitHub Actions. It runs on Render and Supabase.

[DECISIONS.md](DECISIONS.md) explains the main choices and what each one costs.

## Results

### Answer quality

The app is scored on 358 labelled questions about figures, policies and things it cannot know. `scripts/build_evaluation_set.py` works out the expected figures from the CSV files without using the app's code. An answer passes only if it shows exactly these figures, or cites the right document and sentence.

Scores without a language model, on 24 December 2026:

| Questions | Answerable, correct | Unanswerable, refused | Wrong figures shown as verified |
|---|---|---|---|
| 294 used during development | 98.1% | 100% | 0 |
| 64 held out, not used to tune the rules | 86.7% | 89.5% | 0 |

The held-out row is the better guide to new questions, and its goal is 95%. Most misses are questions that were refused because of their wording. All of these questions were written for this project, so scores with real users may differ.

### Load

| Server | Requests from 20 visitors at once | Failed | Question, median | Question, 95th percentile |
|---|---|---|---|---|
| Live demo on the free plan | 140 | 0 | 2.0 s | 5.5 s |
| Local container with 0.1 CPU and 512 MB | 140 | 0 | 3.7 s | 15.6 s |

Both were measured on 23 December 2026. The local container used at most 342 MB. CI repeats a shorter test on every push.

## Run it on your computer

With Docker:

```bash
cp .env.example .env
docker compose up --build
```

Open `http://127.0.0.1:8000` and press a demo role.

Without Docker you need Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/) and PostgreSQL 13 or newer. These commands work in PowerShell and in bash:

```bash
uv sync --all-groups
cp .env.example .env
psql -U postgres -c "CREATE ROLE ops LOGIN CREATEROLE CREATEDB PASSWORD 'ops'"
psql -U postgres -c "CREATE DATABASE operations OWNER ops"
uv run python scripts/initialize_database.py
uv run uvicorn app.api.main:app --reload
```

- Skip the copy if you already have an `.env` file, because it would overwrite your settings.
- Run `initialize_database.py` again after every update. It updates the tables and is safe to repeat.
- The first policy question downloads the embedding model from Hugging Face.
- `uv run python scripts/manage_user.py asha admin` creates your first admin and asks for a password. That admin adds everyone else on the Users page.
- To use a language model, set `LLM_PROVIDER=groq` and `GROQ_API_KEY` in `.env`. Never commit that file.

[CONFIGURATION.md](CONFIGURATION.md) lists every setting. The `.env.example` values are for your own computer only.

## Tests

The tests need a running PostgreSQL server. They create their own database and remove it afterwards.

```bash
uv run pytest -q
uv run ruff check .
uv run mypy
uv run python -m app.evaluation.evaluator
```

CI runs all of this on every push. It also scans the dependencies for known vulnerabilities, starts the Docker image, takes one purchase order from low stock to created, and runs the load test. More than 400 tests cover, among other things, every route with every role, double approval, a lost reply from the purchasing service, and a database role that must not be able to write.

## Known limitations

- About one in seven answerable questions in new wording is not answered correctly. Most are refused, and rephrasing usually helps.
- A policy question that the documents do not cover can get a passage that does not answer it. The source is always listed.
- The checks on plain-language policy answers catch changed numbers, limits and negations, not every change of meaning.
- Follow-ups cannot add a comparison ("and compared to 2025?") and work only after an answer with figures.
- Medians, averages per month and limits on totals are not supported.
- The data and most of the policies are samples made for this project. Orders go to a sandbox, not to a real vendor, and deliveries are not recorded.

## More

- [DECISIONS.md](DECISIONS.md): why it is built this way
- [docs/REFERENCE.md](docs/REFERENCE.md): routes, order states, policy search, monitoring, deployment and the file layout
- [SECURITY.md](SECURITY.md): roles, limits and what is not protected
- [CONFIGURATION.md](CONFIGURATION.md): every setting
