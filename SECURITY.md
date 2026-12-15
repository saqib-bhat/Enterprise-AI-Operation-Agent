# Security model and known limitations

## SQL tool

`execute_select` opens file databases through SQLite URI `mode=ro`, enables
`PRAGMA query_only`, and installs an authorizer before executing user/planner
SQL. The authorizer permits SELECT/read/function/recursive actions only,
restricts table reads to `sales`, `inventory`, and `vendors`, and allows a
small built-in function set. This rejects writes, schema changes, PRAGMA,
extension loading, ATTACH/DETACH, transactions, and system catalog reads.
SQLite's `execute` API accepts one statement; additional statements fail.
`set_progress_handler` interrupts long-running virtual-machine work and
`fetchmany` bounds returned rows.

Error responses intentionally do not include SQL text, database paths, or raw
SQLite diagnostics. This is defense in depth, not a substitute for operating
system permissions or tenant isolation. The configured DB file and its parent
must be protected from untrusted writers. SQLite URI read-only mode does not
provide row-level authorization; all users of this application see the same
business tables. `:memory:` remains a special ephemeral connection for local
use, and is not a persistent dataset. A timed-out non-SQL Python tool may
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
