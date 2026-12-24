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
| `DATABASE_URL` | local `ops` role | PostgreSQL role that owns the tables, loads data and stores users and orders |
| `READONLY_DATABASE_URL` | local `ops_reader` role | PostgreSQL role that answers questions; reads three tables only |
| `VECTOR_STORE_PATH` | `./vector_store` | Existing local vector-store directory |
| `COOKIE_SECURE` | `true` | Send the session cookie over HTTPS only; `false` is for plain http on your own computer |
| `DEMO_LOGIN` | `false` | Offer shared demo accounts without a password; turning it off ends their sessions |
| `LOGIN_WITHOUT_PASSWORD` | `off` | `users`: everyone except admins signs in with only a username. `everyone`: admins too. Anyone who can open the page can then use any account they can name |
| `CHAT_REQUESTS_PER_MINUTE` | `10` | Questions per user in each clock minute, 1–1000; then `429` |
| `DEMO_CHAT_REQUESTS_PER_MINUTE` | `200` | Questions per minute for all demo visitors together, 1–10000; each visitor also has the limit above |
| `MODEL_CALLS_PER_DAY` | `90` | Groq requests per UTC day for the whole app, retries included; `0` turns the model off |
| `MODEL_INPUT_PRICE` | `0.17` | US dollars per million input tokens, for the cost estimate only |
| `MODEL_OUTPUT_PRICE` | `0.36` | US dollars per million output tokens, for the cost estimate only |
| `DEMO_RESET` | `false` | Deletes the purchase orders of demo visitors and restores the sample stock once a day after midnight UTC; for a public demo only |
| `LOW_STOCK_CHECK_HOURS` | `0` | Hours between automatic low stock checks, 0–720; `0` means only when someone asks |
| `PURCHASING_URL` | `http://127.0.0.1:8000/sandbox` | Where approved orders are sent; change the port here if the app runs on another one |
| `PURCHASING_API_KEY` | random at start | Key for the purchasing service, at least 16 characters; set it when several server processes run |

Compose passes SQL limits, request timeout, retries, token cap, and log format
to the backend. SQL read access has no row-level tenant isolation. Groq health
is configuration-only; `/config` does not contact the provider. See
[SECURITY.md](SECURITY.md).

Both database addresses must start with `postgresql://` or `postgres://`. The
server refuses to start with any other address. `scripts/initialize_database.py`
gives `ops_reader` the password in `READONLY_DATABASE_URL`, so change it there
and run the script again.
