# Security model and known limitations

## SQL tool

Questions are answered through a separate PostgreSQL role, `ops_reader`. It
holds `SELECT` on `sales`, `inventory` and `vendors` and no other grant, so the
database itself refuses writes, schema changes and reads of users and
purchase orders. As a second layer, every query runs in a read-only transaction with a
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
RAG may initialize its shared in-process embedding-model cache. Steps with
effects, such as drafting an order, stay outside the graph, because a thread timeout
cannot roll back effects.

## Credentials, logs, and API

Never commit `.env` or credentials. Provider errors and request logs omit
authorization headers, API keys, prompt/body contents, and raw exception text.
The `/config` endpoint reports whether a Groq key is configured, never its
value. Request IDs are normalized as UUIDs before being reflected/logged.

## Login, roles and sessions

Every route except `/health`, `/ready`, the login routes and the static page needs a
signed-in user. The API documentation at `/docs` is public too; it describes the
routes and holds no data. A test compares every route with every role, and fails
when a new route is missing from its table.

| Role | Ask questions | Draft orders | See orders | Decide | Users, Monitoring, `/config` |
|---|---|---|---|---|---|
| viewer | yes | no | no | no | no |
| requester | yes | yes | own | no | no |
| approver | yes | no | all | yes | no |
| admin | yes | yes | all | yes | yes |

- Nobody can decide their own order, admins included. The API refuses it, and
  a constraint in the database refuses it again. The names on an order come
  from the session, never from the request body.
- Admins have a password of at least 12 characters. Everyone else has a PIN of
  4 digits, which is easier to use and weaker. Simple PINs such as 1000 or
  1111 are allowed. The login limits below slow down guessing, but someone who
  knows a username can still try the common ones.
- Passwords and PINs are hashed with scrypt and a random salt. A wrong name and a wrong
  password give the same reply and take the same time.
- `LOGIN_WITHOUT_PASSWORD` can make the username enough, for everyone except
  admins (`users`) or for all (`everyone`). Anyone who can open the page can then
  sign in as anyone whose username they know. It is `off` by default, and the
  stored passwords and PINs work again once it is back to `off`.
- A session is a random token in an `HttpOnly`, `Secure`, `SameSite=Strict`
  cookie. PostgreSQL stores only its hash. It ends after 12 hours, at logout, and
  when the user's role, PIN or password changes or the user is blocked.
- Changes sent by another website are refused, based on the `Sec-Fetch-Site` and
  `Origin` headers.
- Demo visitors and real users have separate orders. Neither side can see, decide
  or change an order of the other, and each counts only its own orders as stock
  that is on its way.
- Only an admin can create users. The first one comes from
  `scripts/manage_user.py`, the others from the Users page. There is no sign-up.
- Demo accounts are shared, have no password and cannot be admin. They are off by
  default. Each demo session has its own question limit, and a second limit covers
  all demo sessions together, because anyone can open more of them.
- `ops_reader` cannot read the users, sessions, usage counters or request log.
- Supabase gives its public web API access to new tables by default.
  `scripts/initialize_database.py` takes that access away.

## Usage limits

Limits are counted in PostgreSQL, so they survive a restart and hold for several
server processes. Each user can ask 10 questions a minute. Each username allows
10 login attempts in 15 minutes and 20 in a day, so trying all 10,000 PINs takes
more than a year. It also means that someone who knows a username can block its
login until midnight UTC. A new PIN or password from an admin clears the count. The app makes at
most 90 model calls a day; after that it answers with its rules only.

Known gaps: there is no limit per network address, no password reset by email and
no second login factor. Use HTTPS.

## Purchase orders

- The agent graph can only read. Drafting an order happens outside it, with the
  identity of the signed-in user, and only when the whole message is understood.
- An approver approves one version. If the order was changed after they opened
  it, the approval is refused. An approved order cannot be changed.
- A draft can be deleted by its requester, an approver or an admin, until someone
  decides it. It leaves every list, but the row and its log entries stay.
- Orders are sent with one key per order, and the purchasing service creates one
  order per key. A timeout, a crash or a second worker therefore cannot create a
  second order. The tests cover each of these cases.
- Stock and the vendor's rating are checked again just before the first attempt.
- A database trigger refuses every change to the audit log. The owner of the
  tables could still remove the trigger, so this protects against mistakes and
  bugs in the app, not against a database administrator.
- `/sandbox` stands in for a vendor's system. It accepts calls with the key in
  `PURCHASING_API_KEY` only. No real vendor is contacted.

## Request log

The app stores one row per request for the monitoring page: route pattern, role,
status, step times, tokens, and for a failure its type, step and line of code.
It does not store the question, the answer, the username or the text of an error,
because an error text can repeat what a person typed. Only admins can read the
figures, and rows are deleted after 30 days. `/ready` is public and names only
which part is down.

`DEMO_RESET` lets the app itself delete the orders of demo visitors and their audit log
every night. Orders of real users stay.
It is meant for a public demo and is off by default.

## Operational safeguards

Settings validate finite ranges for query rows/time, agent steps, tool wait,
LLM timeout/retries, and output tokens. Mock provider mode is local and remains
available for tests. Groq health reporting is configuration-only and does not
make a network request.

The graph routing test supplies deterministic RAG evidence. The separate
embedding model and FAISS integration tests run only when the model is already
cached; their subprocesses force Hugging Face offline mode. If the model is not
cached, only those model-dependent integration cases are skipped, while SQL,
chunking, routing, and orchestration tests remain runnable without network
access.
