# Runtime configuration

All settings can be supplied as environment variables or in a local `.env`
file. Do not commit `.env`; `.env.example` contains safe defaults/placeholders.

| Variable | Default | Validated behavior |
|---|---:|---|
| `LLM_PROVIDER` | `mock` | `mock` or `groq`; mock makes no network calls |
| `GROQ_API_KEY` | unset | Required only for Groq; never returned by diagnostics or logs |
| `GROQ_MODEL` | `openai/gpt-oss-20b` | Model identifier sent to Groq |
| `REQUEST_TIMEOUT` | `30` | Groq request timeout in seconds, 1–300 |
| `MAX_RETRIES` | `2` | Bounded transient retries, 0–5 |
| `MAX_OUTPUT_TOKENS` | `512` | Groq response token cap |
| `SQL_MAX_ROWS` | `1000` | SQL response row cap, 1–10000 |
| `SQL_EXECUTION_TIMEOUT_MS` | `5000` | PostgreSQL statement timeout, 10–60000 ms |
| `AGENT_MAX_STEPS` | `8` | Maximum tools per run, 1–32 |
| `TOOL_EXECUTION_TIMEOUT` | `60` | Maximum wait per tool in seconds, >0 and at most 300 |
| `LOG_LEVEL` | `INFO` | `CRITICAL`, `ERROR`, `WARNING`, `INFO`, or `DEBUG` |
| `LOG_FORMAT` | `json` | `json` or `text`; request correlation is included |
| `DATABASE_URL` | local `ops` role | PostgreSQL role that owns the tables, loads data and stores approvals |
| `READONLY_DATABASE_URL` | local `ops_reader` role | PostgreSQL role that answers questions; reads three tables only |
| `VECTOR_STORE_PATH` | `./vector_store` | Existing local vector-store directory |
| `APPROVAL_API_TOKEN` | unset | Reviewer access token; use a high-entropy secret |
| `APPROVAL_SUBMIT_TOKEN` | unset | Submitter access token; keep separate from reviewer token |

Compose passes SQL limits, request timeout, retries, token cap, and log format
to the backend. SQL read access has no row-level tenant isolation. Groq health
is configuration-only; `/config` does not contact the provider. See
[SECURITY.md](SECURITY.md).

Both database addresses must start with `postgresql://` or `postgres://`. The
server refuses to start with any other address. `scripts/initialize_database.py`
gives `ops_reader` the password in `READONLY_DATABASE_URL`, so change it there
and run the script again.
