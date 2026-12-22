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

The API still has no end-user identity, tenant isolation, or per-user
authorization. Approval tokens remain shared bearer credentials and do not
authenticate the reviewer label. Deploy only behind an identity-aware gateway
with TLS and appropriate access controls. No external business action is
performed by this phase.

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
