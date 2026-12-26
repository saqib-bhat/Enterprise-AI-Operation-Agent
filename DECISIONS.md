# Design decisions

The choices that shaped this app, what each one costs, and when to choose again.

## 1. The model never writes SQL

**Choice.** A question becomes a typed query: a metric, filters, exclusions, periods, groups, an order and a limit. Code turns that into parameterised SQL. A model may fill in the fields, but it never sees or writes SQL, and it never works out a figure.

**Why.** Wrong SQL that runs gives a wrong number that looks right. A small set of fields can be checked against the question before anything runs: is the year there, is the region there, is it the right metric?

**Cost.** The app answers only what the fields can express. Medians and averages per month are refused.

**Choose again** if people need free exploration of many tables. A semantic layer over the tables would then be the next step, not generated SQL.

## 2. Rules read the question first, a model second

**Choice.** Rules read the question. The model is asked only when a word is left over that the rules do not understand, and its reading passes the same checks.

**Why.** The rules take a few milliseconds, cost nothing and give the same result every time. The app also keeps working when the free model limit of 100 requests a day is used up.

**Cost.** The rules are code that has to be maintained, and unusual wording is refused without a model. That is the main reason why the held-out score is 86.7% and not higher.

**Choose again** if the model becomes cheap and fast enough to read every question. The typed query and the checks can stay as they are.

## 3. Refuse instead of guess

**Choice.** A word the app cannot use leads to a refusal that says why.

**Why.** Someone may place an order based on the answer. A refusal costs a rephrased question; a wrong figure can cost money.

**Cost.** The app sometimes refuses a question that it could have answered. The evaluation counts these as failures, so the cost stays visible.

## 4. Each plain-language line is checked against one sentence

**Choice.** The model writes one line for each policy sentence it uses. Code compares each line with that sentence: it may not add a number or a limit, and it may not add or drop a negation. A line that fails is replaced by the original sentence. The model also says whether the sentences answer the question at all.

**Why.** Free summaries merged two rules into a third one that no policy contains. A search score alone cannot tell "about the same subject" from "answers the question".

**What went wrong first.** The model was shown every sentence with a score of at least 0.4. On a new set of 100 questions, 75 of them not covered by the data, it then accepted rules that were only on a similar subject and declined just 35 of the 49 uncovered questions asked by then. Now a sentence needs 0.5, and the model must first name the one thing that the reader has to be told. The app then declined 70 of the 75 and answered 12 of the 15 that the documents settle. These questions shaped the fix, so this is not a score on unseen questions.

**Cost.** Up to two model calls for a policy question. The checks do not catch every change of meaning, so the answer says that a model wrote it and links the exact wording.

## 5. Score the answers, and keep some questions apart

**Choice.** CI scores the app on 358 labelled questions. A separate script works out the expected figures without the app's code. 64 of the questions are held out: the rules are not tuned on them, and CI does not list which ones fail.

**Why.** The score on questions used during development is 98.1%, and on held-out ones 86.7%. Only the second number says something about new questions. Without the split, the first one would have been reported.

**Cost.** Every new ability needs labelled questions, and a held-out question is used up once someone has read why it failed.

## 6. PostgreSQL, with a separate role for questions

**Choice.** PostgreSQL replaced SQLite. Questions run as `ops_reader`, a role that can only read three tables.

**Why.** Approvals and sending need row locks and several connections at once. A role without write rights is a limit that no bug in the app can get around, unlike a check of the SQL text.

**Cost.** Running it locally needs a database server, and the hosted demo needs a second service.

## 7. The orders table is the queue

**Choice.** A background thread claims approved orders with a row lock and sends them. There is no separate message broker.

**Why.** The order, its log and its place in the queue change in one transaction, so they cannot disagree. The claim ends after a minute, so a crash only delays an order.

**Cost.** The worker looks for work every two seconds and runs inside the web server. While the free server sleeps, nothing is sent.

**Choose again** at thousands of orders an hour, or when other systems need the same events.

## 8. One key per order

**Choice.** Each order gets a key when it is drafted. Every attempt to send it uses that key, and the purchasing service creates one order per key.

**Why.** After a timeout nobody knows whether the order arrived. Sending it again without a key can order twice, and not sending it can order nothing. With a key, a retry is safe.

**Cost.** The purchasing service has to support such keys. The sandbox does. A vendor without them would need a step that looks up existing orders first.

## 9. The database enforces the approval rule

**Choice.** The person who requested an order cannot decide it. The API refuses it, and a constraint in the table refuses it again. A trigger refuses changes to the audit log.

**Why.** A bug or a new route could skip a check in the code. The table cannot be skipped.

**Cost.** Exceptions need a migration. The owner of the tables could still remove the trigger, so it protects against mistakes, not against an administrator.

## 10. Sessions in the database, not JWTs

**Choice.** A session is a random token in a cookie that scripts cannot read. The database stores only its hash.

**Why.** Blocking a user or changing their role has to work at once. A JWT stays valid until it expires, unless the server keeps a list, which is the same lookup again.

**Cost.** One small query per request.

## 11. ONNX Runtime instead of PyTorch

**Choice.** The same embedding model runs on ONNX Runtime.

**Why.** The free server has 512 MB. With PyTorch it was stopped four times for using too much memory. With ONNX Runtime the app used at most 342 MB in a container with the same limit.

**Cost.** The model cannot be trained further in this setup, which the app does not need.

## 12. A FAISS file instead of a vector database

**Choice.** The policy index is a file inside the image.

**Why.** There are eight short documents, and they change only with a release. A file needs no server and no network call.

**Cost.** A new document needs a new build.

**Choose again** when people upload documents themselves. PostgreSQL with pgvector would then fit, because the database is already there.

## 13. Plain JavaScript, served by the API

**Choice.** The pages are plain HTML, CSS and JavaScript, without a framework or a build step.

**Why.** There are five small pages. One process serves everything, the session cookie stays on one site, and no build can break.

**Cost.** Shared parts are written by hand. A larger interface would need a framework.

## 14. LangGraph for the steps, not for the decisions

**Choice.** LangGraph runs the steps: read, run the tools, collect the evidence, verify, answer. The path is fixed, and the model does not choose tools in a loop.

**Why.** Each step can be tested, timed and shown on the monitoring page. The number of steps is limited, so the cost of a question is known.

**Cost.** With a fixed path the framework does little that plain functions could not do. It pays off only when steps branch or have to pause.

## 15. Things left out on purpose

- **Forecasts.** The app reports what was recorded.
- **A real vendor connection.** Orders go to a sandbox with the same rules on keys and errors.
- **Deliveries.** A created order keeps counting as on order.
- **Rights per row.** Everyone who may ask questions sees the same business data.
- **Public sign-up.** This is a tool for one company. An admin adds the users.
