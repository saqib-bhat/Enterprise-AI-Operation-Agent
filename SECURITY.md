# Security model and known limitations

## SQL tool

Questions are answered through a separate PostgreSQL role, `ops_reader`. It
holds `SELECT` on `sales`, `inventory` and `vendors` and no other grant, so the
database itself refuses writes, schema changes and reads of the approval
requests. As a second layer, every query runs in a read-only transaction with a
statement timeout, and PostgreSQL does not allow a query to switch read-only
off again. Each query is sent as a prepared statement, which can hold only one
statement. `SQL_MAX_ROWS` bounds the returned rows. The tests prove each of
these limits, including that the grants alone stop a write.

Error responses intentionally do not include SQL text, addresses or raw
PostgreSQL messages. The role does not provide row-level authorization: all
users of this application see the same business tables. Like every PostgreSQL
role, it can also read the names of tables and columns in the system catalog.
Set strong passwords for both roles outside local development. A timed-out non-SQL Python tool may
continue in its worker thread because Python threads cannot be forcefully
terminated; the executor limits workers, runs each attempt against a detached
state copy, and stops waiting, while SQL itself is interruptible. A timed-out
worker therefore cannot mutate the live agent state after the run proceeds.
This does not sandbox the process: Python worker threads still share imported
modules, caches, and filesystem/network access. Current registered tools are
limited to read-only data access, document retrieval, and local calculations;
RAG may initialize its shared in-process embedding-model cache. A future tool
with external side effects must use an explicit approval/idempotency design or
stronger process isolation, because a thread timeout cannot roll back effects.

## Credentials, logs, and API

Never commit `.env` or credentials. Provider errors and request logs omit
authorization headers, API keys, prompt/body contents, and raw exception text.
The `/config` endpoint reports whether a Groq key is configured, never its
value. Request IDs are normalized as UUIDs before being reflected/logged.

## Login, roles and sessions

Every route except `/health`, the login routes and the static page needs a
signed-in user. The API documentation at `/docs` is public too; it describes the
routes and holds no data. A test compares every route with every role, and fails
when a new route is missing from its table.

| Role | Ask questions | Propose | See requests | Decide | `/config` |
|---|---|---|---|---|---|
| viewer | yes | no | no | no | no |
| requester | yes | yes | own | no | no |
| approver | yes | no | all | yes | no |
| admin | yes | yes | all | yes | yes |

- Nobody can decide their own request, admins included. The API refuses it, and
  a constraint in the database refuses it again. The names on a request come
  from the session, never from the request body.
- Passwords are hashed with scrypt and a random salt. A wrong name and a wrong
  password give the same reply and take the same time.
- A session is a random token in an `HttpOnly`, `Secure`, `SameSite=Strict`
  cookie. PostgreSQL stores only its hash. It ends after 12 hours, at logout, and
  when the user's role or password changes or the user is blocked.
- Changes sent by another website are refused, based on the `Sec-Fetch-Site` and
  `Origin` headers.
- Demo accounts are shared, have no password and cannot be admin. They are off by
  default. All visitors who use one share its question limit.
- `ops_reader` cannot read the users, sessions or usage counters.

## Usage limits

Limits are counted in PostgreSQL, so they survive a restart and hold for several
server processes. Each user can ask 10 questions a minute. Each username allows
10 login attempts in 15 minutes. This stops guessing, but it also means that
someone who knows a username can block its login for that time. The app makes at
most 90 model calls a day; after that it answers with its rules only.

Known gaps: there is no limit per network address, no password reset by email and
no second login factor. Use HTTPS. No external business action is performed yet.

## Operational safeguards

Settings validate finite ranges for query rows/time, agent steps, tool wait,
LLM timeout/retries, and output tokens. Mock provider mode is local and remains
available for tests. Groq health reporting is configuration-only and does not
make a network request.

The graph routing test supplies deterministic RAG evidence. The separate
SentenceTransformer/FAISS integration tests run only when the model is already
cached; their subprocesses force Hugging Face offline mode. If the model is not
cached, only those model-dependent integration cases are skipped, while SQL,
chunking, routing, and orchestration tests remain runnable without network
access.
