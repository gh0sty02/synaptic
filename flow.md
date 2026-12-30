# Synaptic Execution Flow

This file is the living, code-level map of how execution moves through Synaptic.
It records files, functions, state changes, branch order, and the exact path affected by active work.
It describes implemented behavior rather than intended roadmap behavior.

## Verification Boundary

- Last verified: 2026-10-23 for the scoped audit below; earlier runtime verification entries remain historical.
- Backfill branch: `feat/guardrails`
- Branch at final verification: `feat/replace-tsvector-with-pg-search-bm25`
- Audit commit: `bec1de9` plus pre-existing uncommitted working-tree changes.
- Audit basis: current code trace, read-only corpus aggregates, historical experiment/trace inspection, isolated regression probes, frontend browser inspection and lint/type checks.
- Verification limits: no fresh LLM evaluation, backend end-to-end request, deployment, migration, load test or recovery drill was completed.
- Primary sources: Present code, reachable commits, and implemented phase evidence

Only implemented phases and implemented slices of partial phases appear below.
Historical phase prose does not override present code.

## Active Change

### Phase 3.2: chats in Postgres, chat URLs, no Redis (D-047)

Status: built on `feat/chat-history`. `ChatStore` holds chats and messages, the question is saved before the model runs, and each answer is saved as complete, stopped, failed or withdrawn. The pages are server rendered: `frontend/app/(shell)/layout.tsx` fetches the user and the chat list, `app/(shell)/chat/[id]/page.tsx` fetches the messages and answers a missing or foreign chat with 404, and the browser only refetches the list after a send or a delete. `frontend/proxy.ts` sets the guest cookie, and any signed-in request moves that browser's guest chats to the account (`main.py:current_caller`), which replaced the claim endpoint. Expired guest chats are deleted hourly. Redis and the LangGraph checkpointer are removed: the guest question count is in the `guest_questions` table (`memory/guest_limit.py`), expired counts are deleted by the same hourly sweep, and the graph is compiled without a checkpointer. `add_chats.sql` ran on the local database on 2026-12-30. Checked in a browser as a guest with greetings: URL, sidebar, switching, reload, Back and Forward, delete, not found and phone width. Not yet checked with a signed-in account after the server rendering change.

```mermaid
flowchart TD
    B["/chat/{id}, rendered on the server"] --> N["Next.js: Clerk token, or guest cookie"]
    N --> A["FastAPI: who is calling"]
    A --> O{"owner of chat in Postgres"}
    O -- "someone else" --> X["Chat not found"]
    O -- "caller, or new chat" --> Q["save question"]
    Q --> H["load recent complete turns from Postgres"]
    H --> G["graph run, answer streams"]
    G --> S["check a stopped answer, then save with status and sources"]
```

### Phase 6: Clerk sign-in and session owners (D-045, D-046)

Status: in progress on `feat/phase6-clerk-auth`. The comprehension gate passed on 2026-12-28. Slice 1 is built: `backend/auth.py:TokenVerifier` and `optional_user_id`, plus optional `CLERK_JWKS_URL` and `CLERK_AUTHORIZED_PARTIES` in `backend/settings.py`. Slice 2 is built: `ShortTermMemory.may_use` enforces the owner for chat, `GET` and `DELETE /sessions/{id}` and the new `POST /sessions/{id}/claim`, long-term memory is filtered by `user_id` and skipped for guests, and the chat route sends no `Authorization` header. Slice 3 is built: chat and session endpoints first check the shared `X-Internal-Key` (`auth.py:require_internal_key`), a guest gets 2 chat questions per client address (`ShortTermMemory.count_guest_question`, 429 after that), and `memory/checkpointer.py` gives checkpoints the same 24-hour expiry as the turns. The request path below is implemented up to the graph. Slice 4 is built: `/ingest` and `/metrics` need a token whose user is in `ADMIN_USER_IDS` (`auth.py:require_admin`). Slice 5 is built: `frontend/proxy.ts` and `ClerkProvider`, Clerk's sign-in at `/auth`, the chat and session routes send the token (`lib/backend.ts`), and `lib/use-chat-session.ts` keeps the session ID in `sessionStorage`, claims the chat after sign-in and redraws it. Checked in a browser as a guest on 2026-12-28, and with a real account, including reload, on 2026-12-30. The admin endpoints with a real token and the Docker images are not yet checked. On 2026-12-28 `db/migrations/add_session_owners.sql` ran on the live database (0 rows deleted), and `scripts/delete_ownerless_sessions.py` removed the checkpoints of 79 chats and the stubs of 5 more.

Planned request path, not current behavior:

```mermaid
flowchart TD
    B["Browser chat window<br/>session ID kept in sessionStorage"] --> R["frontend/app/api/chat/route.ts<br/>auth().getToken()"]
    R -- "Bearer token if signed in (planned)" --> V["backend/auth.py<br/>check RS256, exp, nbf, azp"]
    V -- "bad token" --> E401["401"]
    V -- "no token: guest" --> O["owner check on session:{id}:meta"]
    V -- "valid: user_id = sub" --> O
    O -- "owned by someone else" --> E403["403"]
    O -- "no owner + signed in" --> C["HSETNX owner = user_id"]
    C --> G["graph run as today"]
    O -- "allowed" --> G
    G --> M["MemoryManager.load<br/>long-term recall filtered by user_id, skipped for guests"]
```

- Sign-in redirect: the chat window reads the session ID back from `sessionStorage`, calls `POST /sessions/{id}/claim`, and redraws the chat from `GET /sessions/{id}`.
- `memory_summaries` gains `user_id`. Existing sessions, checkpoints and summaries are deleted once, after the user confirms.

### Remote reranker (D-044)

Status: merged to main through PR #20 (merge commit `92f2a70`). An end-to-end check of 17 questions ran against the live service on 2026-12-26, plus a forced fallback on 2 questions. On 2026-12-28 all 112 backend tests, ruff, ESLint and the frontend type check pass on main. The chat window has not been checked in a browser.

- With `HOSTED_RERANKER_MODEL` set, `backend/retrieval/reranker.py:rerank` sends the query and the merged pool to the hosted model through OpenRouter, with each post cut to 4,000 characters.
- Posts scoring below 0.5 are dropped, and the top three are kept.
- If the hosted call fails, the local GTE ModernBERT model reranks instead, with its own cutoff of 0.82.
- With the setting empty, only the local model runs, as before.
- The retrieval stages before the reranker do not change.

### Phase 4: output checks, blocked routing, saving and sources (D-038 to D-043)

Status: merged to main through PR #19 (merge commit `80c004a`). The chat window change is checked by type and lint only and has not been seen in a browser against a live backend.

- Section 7 below shows the stream order.
- A triage `blocked` intent goes to the blocked node.
- The stop chunk carries the real sources of an accepted answer (D-043), and the sample chips are gone.
- The turn is saved by `backend/main.py:save_accepted_turn` after every check passes. There is no writer node.
- A withdrawn answer ends with `content_filter`, saves nothing, and shows a notice in the chat window.

### Package A, slice 1: validated settings (D-032)

Status: complete, merged to main. Files: `backend/settings.py` (new), `backend/llm.py`, `backend/ingestion/stackoverflow_loader.py`, `backend/evals/ragas_runner.py`, `docker-compose.yml`, `.env.example`, `backend/tests/test_settings.py` (new).

- `settings.get_settings()` loads `.env`, reads the environment once, checks it, and caches the result.
- `load_settings(environment)` is the pure function behind it, so tests pass a plain dict.
- `llm.py` reads its values from settings and exposes `get_judge_llm()` instead of a module-level `judge_llm`.
- `stackoverflow_loader.CONN_STR` comes from settings.
- `ragas_runner.main` calls `get_judge_llm()` first, so a missing key stops the run before any work.

### Package A, Redis: JSON and Search (D-033)

Status: complete, merged to main. Files: `docker-compose.yml`, `.github/workflows/ci.yml`, `backend/tests/conftest.py` (new), `backend/tests/test_redis.py` (new).

- The compose `redis` service uses `redis:8.4.0` instead of `redis:7-alpine`.
- The `redis_url` test fixture uses `TEST_REDIS_URL` when set, otherwise starts its own `redis-server` on a free port, and skips with a reason when neither exists.
- The tests check the compose image major version, the JSON and Search commands, and a checkpoint write and read.

### Package B: answerable benchmark (D-036)

Status: first slice complete, merged to main on 2026-12-10. Labels are checked by the assistant, not by a person. The reranker is GTE ModernBERT with a minimum score of 0.82, and the kept-aside questions in `evals/queries.test.jsonl` were run once. Files: `backend/evals/benchmark.py`, `backend/evals/retrieval_runner.py`, `backend/tests/test_eval_contract.py`, `evals/queries.dev.jsonl`, `evals/corpus-manifest.json`.

1. `load_queries` validates the question file and fails on any broken record.
2. The runner stops if a labelled post is missing or the stored content no longer matches the manifest.
3. Each question goes to BM25 and dense search, the results are merged, and the reranker picks the final documents.
4. Per-question ranks, settings and the code version are saved under `experiments/`.

### Pinned dependencies (D-035)

Status: complete, merged to main. Files: `backend/requirements.txt`, `backend/requirements-dev.txt` (new), `backend/requirements.lock.txt` (new), `backend/requirements-dev.lock.txt` (new), `backend/scripts/write_lock_files.py` (new), `backend/Dockerfile`, `.github/workflows/ci.yml`, `Makefile`, `backend/tests/test_requirements.py` (new).

- `make lock` rewrites both lock files from the installed packages.
- The Docker build installs `requirements.lock.txt`. CI installs the CPU torch version named in that file, then `requirements-dev.lock.txt`.

### Frontend chat proxy (D-034)

Status: complete, merged to main. Files: `frontend/app/api/chat/route.ts` (new), `frontend/components/ui/chat-container.tsx`, `docker-compose.yml`, `backend/tests/test_frontend_address.py` (new).

- `ChatContainer` posts `{ messages, session_id }` to `/api/chat` and reads the plain-text stream.
- `route.ts` runs on the server, calls the backend at `FASTAPI_URL` plus `/v1` through the OpenAI client, and forwards each token.
- Compose sets `FASTAPI_URL` for the `frontend` service.

### Phase 3.6: remove the tsvector rollback path (D-031)

Status: complete. Merged to main on 2026-12-09 and the migration applied to the live database.

Checked: all backend modules import, one live retrieval query, loader schema check against the live database, mocked eval tests.
Not checked: `schema.sql` on an empty database and a real ingestion run.
Backup taken before any database change, outside the repository.

Score floor: the `BM25_MIN_SCORE` default is `0`, scored with one valid RAGAS run (recall 0.121, precision 0.498, n=50).
The stackoverflow loader no longer overrides process environment variables with `.env`.
The migration ran on the live database on 2026-12-09: both columns and `idx_chunks_content_tsv` are gone, and the `chunks` row count is unchanged at 132,974.

- `RagChain` constructs `BM25Retriever` directly. The `SPARSE_RETRIEVER` switch is removed.
- `HybridRetriever.sparse` accepts only `BM25Retriever`.
- `stackoverflow_loader.py` stops writing `content_pretokenized`.
- `schema.sql` no longer creates the tsvector columns or index.
- `backend/db/migrations/drop_tsvector.sql` removes them from an existing database. A person runs it after a backup.
- Dense retrieval, candidate merging and reranking do not change.

### Previous: learning library

### Learning library: complete lessons 13, 14, and 15

Decision D-030 records the authorized educational scope.
The educational additions are complete and checked.

- Lesson 13: event streams, cancellation propagation, and accessible feedback.
- Lesson 14: request deadlines, bounded retries, and moderation decisions.
- Lesson 15: trace structure, operational metrics, and representative load tests.
- Each author owns the corresponding HTML file and numbered local teaching assets and checks.
- The integrating agent owns index, authoring-guide, and engineering-record updates.
- Simulations run locally without model, database, or external application calls.
- Present application execution remains authoritative and separate from proposed teaching designs.
- No browser review or live load test is part of this work.

Lesson 13 loads `13-transport-model.js` before `13-transport-lab.js` within its assets folder.
The model exports `Transport13` for event framing, terminal states, cancellation chains, and announcement batching.
Lesson 14 loads `14-resilience-model.js` before `14-resilience-lab.js` within that folder.
The model exports `Lesson14Resilience` for bounded retry schedules and labeled moderation cases.
Lesson 15 loads `15-observability-model.js` before `15-observability-lab.js` within that folder.
The model exports `ObservabilityLesson` for span timing, operational metrics, histograms, and bounded queue simulation.
Each adapter reads local controls and renders teaching results without live requests.
The corresponding transport, resilience, and observability checks in `labs/` verify calculations and DOM simulations.
The original Python labs also pass.
Static checks cover links, fragments, identifiers, labels, script wiring, and prose sentence limits.
The index and authoring guide now describe the completed educational scope.
These checks do not establish application implementation, accessibility conformance, provider behavior, or production capacity.

### Learning library: lessons 10 and 11

The user requested context and grounded answers, followed by evaluation.
Decision D-029 records this educational scope.

- Context lesson: `.lavish/learning/10-context-and-grounded-answers.html`.
- Evaluation lesson: `.lavish/learning/11-evaluation.html`.
- Each author owns numbered local assets and portable calculation checks.
- The integrating agent owns index, guide, and record updates.
- Teaching models update local diagrams and result tables without application calls.
- Status: educational files completed and checked.
- Application execution, model settings, and stored data remain unchanged.
- No browser tab or live database or inference operation is authorized by this task.

The context page loads `assets/10-context-model.js` before `assets/10-context-lab.js`.
The pure model exports `Lesson10Context` for budget, packing, citation, and evidence-policy calculations.
The evaluation page loads `assets/11-evaluation-model.js` before `assets/11-evaluation-lab.js`.
The pure model exports `Evaluation11` for ranking, judge coverage, answer thresholds, and paired bootstrap calculations.
Each page uses its numbered CSS asset and the shared learning styles.
The browser adapters read local controls and display results from these teaching models.
The index links to both pages, and the authoring guide lists their portable checks.
The numbered checks in `labs/` verify arithmetic, invalid inputs, invariants, and DOM simulation.
Static HTML checks verify local links, fragment targets, labels, and identifiers.
These checks do not establish browser layout quality or live application behavior.

### Learning library: lessons 02 through 05

The user approved the lesson 07 format and requested delegated authors for four additional lessons.
Decision D-028 records this educational scope.

- Mathematics: `02-mathematics-and-search.html` within `.lavish/learning/`.
- Inference: `03-llms-and-inference.html` within that folder.
- Ingestion: `04-dataset-and-ingestion.html` within that folder.
- Chunking: `05-chunking-strategy.html` within that folder.
- Continuation instructions: `.lavish/learning/AUTHORING-GUIDE.md`.
- Reusable assignment prompt: `.lavish/learning/LESSON-PROMPT.md`.
- Authors own their lesson files and numbered local assets.
- The integrating agent owns the index and engineering record updates.
- Browser exercises use local calculations without application requests.
- Application execution and stored data remain unchanged.
- Mathematics calculations use `Lesson02Math`; inference calculations use `Lesson03Inference`.
- Ingestion simulations use `Ingestion04`; chunking calculations use `Chunking05`.
- Their lesson-specific DOM adapters update local result tables and diagrams from native controls.
- Verification passed for pure calculations, failure cases, JavaScript syntax, local links, anchors, IDs, and sentence lengths.
- Portable checks are the lesson 02 through 05 check files in the learning folder's `labs/` directory.
- Limits: DOM mocks do not establish visual rendering; no browser, live inference, or database exercise ran.
- Status: all four requested educational lessons are available through the index.
- Browser tabs remain closed unless the user explicitly requests opening them.

### Learning library: lesson 07

The user requested a deeper lesson on PostgreSQL, vector storage, and HNSW.
The user also authorized examples from other applications and hypothetical large-scale systems.
Decision D-027 records the revised documentation scope.

- Entry file: `.lavish/learning/index.html`.
- New lesson: `.lavish/learning/07-postgresql-vector-storage-hnsw.html`.
- Teaching calculations: `assets/hnsw-model.js` within the learning folder.
- Browser controls: `assets/hnsw-lab.js` within that folder.
- Presentation: shared learning assets plus `assets/hnsw.css` and `assets/hnsw-code.js`.
- Downloadable exercise: `labs/07-vector-search.sql` within that folder.
- Data movement: local controls call teaching functions and update local diagrams and result tables.
- Database boundary: no browser experiment calls PostgreSQL or any application endpoint.
- External dependency: the optional SQL viewer loads its renderer after an explicit user click.
- Verification: model calculations, JavaScript syntax, sentence lengths, local links, and direct control references passed.
- Limits: no browser layout review or database execution was performed for this lesson.
- User preference: do not open browser tabs automatically.
- Status: lesson 07 is available; other uncreated lessons remain unstarted.
- Application execution remains unchanged.

### 2026-10-23 learning library sample

The user requested an educational HTML library and one sample before expansion.
Decision D-026 records this documentation scope and the approval boundary.

- Entry file: `.lavish/learning/index.html`.
- Available lesson: `.lavish/learning/01-application-foundations.html`.
- Local assets: `.lavish/learning/assets/learning.css` and `learning.js`.
- Browser exercises simulate contract checks, stream events, and retrieval waiting periods.
- The optional code viewer displays teaching code without executing Python.
- Project examples reference the inspected backend functions and their actual limitations.
- Status: sample written; review required before creating the remaining lessons.
- Application execution remains unchanged.

### 2026-10-23 audit and production roadmap documentation

Writing target: ASD-STE100 Issue 9.
Use `docs/ste100-writing-profile.md` for the writing rules and project terms.
The vocabulary review against the complete approved dictionary remains pending.
The language changes preserve code identifiers, measurements, proposed work, and historical source text.

- Authorization: the user requested a full project audit in HTML, then a concrete production roadmap and updates to current/future phase plans.
- Scope: documentation and local report artifacts only.
- Status: report and proposed roadmap written; implementation tasks remain unstarted by this audit.
- Records: decision D-024 and `docs/production-readiness-roadmap.md` describe ownership, dependencies, acceptance checks and proposed release targets.
- Editable report: `.lavish/synaptic-audit-review.html`.
- Portable report: `.lavish/synaptic-audit.html`.
- Implementation roadmap: `docs/production-readiness-roadmap.md`.
- Phase tasks: the active sections in all existing `docs/phase-*/README.md` files.
- Historical plan links: the execution notices in the affected earlier plan files.
- Package A owns serving settings and session reads.
- Package B owns query, evidence, and evaluation result contracts.
- Package C owns ingestion, embeddings, and chunk identity.
- Package D owns graph, context, filter, and output rules.
- Package E owns conversations and UI evidence.
- Package F owns authentication and ownership.
- Package G owns request observability.
- Package H owns image input.
- Package I owns migrations, deployment, and recovery.
- Proposed input state includes the authenticated principal, session ID, and request ID.
- The resolved query and validated filters enter retrieval.
- Raw candidate IDs remain separate from the evidence used in the prompt.
- The final outcome determines stream status and storage behavior.
- Evaluation and trace records use those same identities.
- Boundaries: no application Python, TypeScript, SQL, dependency, Docker, dataset or runtime configuration changes were made.
- Gate: substantial code implementation still requires teaching, correct quiz answers and explicit readiness confirmation.
- Review due: user review of this file, `decisions.md`, the HTML and phase roadmap before selecting an implementation slice.

### Current code corrections established by the audit

- `main.chat_completions` loads Redis/global long-term memory before the graph guardrail.
- `RagChain` performs condensation, optional HyDE, hybrid retrieval, context fitting and generation on the ordinary RAG path.
- `orchestrator_node` currently loads memory and retrieves the raw query concurrently; the D-016 shared condensation file is absent from this working tree.
- `metadata_filters` are written by triage but never applied by dense or sparse retrieval.
- `main.get_session` calls `stm.load()` without the required session ID; the audit reproduced the signature failure.
- `DELETE /sessions/{session_id}` calls archive, potentially retaining a summary, and does not erase checkpoints.
- Dense and BM25 results discard stable database IDs, retaining text/title and limited score metadata.
- Context fitting can discard/compress documents, but the evaluator uses the original source_documents instead of exact rendered context.
- Answer tokens are delivered before windowed output checks; the final partial window is unchecked.
- The Next.js proxy consumes content deltas only; chat attaches mock citations and mock history remains presentation scaffolding.
- BM25 is the constructed default when SPARSE_RETRIEVER is unset; the inspected local BM25_MIN_SCORE was 20, while older adoption evidence used a floor of zero.
- These corrections supersede conflicting present-tense descriptions below; they do not retroactively erase the historical decisions or mark future repairs implemented.

```mermaid
flowchart LR
    Audit[Current code and data audit] --> Plans[Existing phase plans updated]
    Plans --> Review[User reviews records and roadmap]
    Review --> Teach[Mental model and quiz for selected slice]
    Teach --> Ready{Correct answers and explicit readiness}
    Ready -->|Yes| Regression[Establish failing behavior]
    Regression --> Fix[Implement one vertical slice]
    Fix --> Verify[Verify and reconcile living records]
    Ready -->|No| Teach
```

The diagram describes proposed implementation procedure, not application behavior implemented by this documentation change.

### Historical active-change entries through 2026-09-16

- Change: D-020 (Accepted, 2026-09-16) — Phase 3.6, real BM25 via `pg_search` adopted as the default sparse retriever, COMPLETE. `idx_chunks_bm25` built and verified against the live 132,974-row `chunks` table (4.81s build, 187MB vs 104MB for the existing GIN index); `BM25Retriever` added, mirroring `FullTextRetriever`'s async contract, scored via `paradedb.score`, no in-process index; `SPARSE_RETRIEVER` env switch default flipped `fulltext` → `bm25`, `fulltext` kept live as the rollback path; `docker-compose.yml` pinned `pgvector/pgvector:pg16` → `paradedb/paradedb:0.25.3-pg18` (closes G-6, matches the pg_search version and PG major already verified live). `BM25_MIN_SCORE` stays `0.0` — the validated config, and the measured score distribution (50 held-out questions, 670 scored docs: min 20.0, median 27.7, max 56.1) shows no near-zero matches to cut and no negative examples to calibrate a cutoff against. Decision rule (fixed before either RAGAS arm ran): zero-doc rate materially down and context recall no worse than tsvector's → adopt. Both held: zero-doc rate 84%→10%, context recall 0.056→0.085 (+52% relative), context precision 0.347→0.412 (+19% relative). See D-020 in `decisions.md`.
- Change: D-023 (Accepted, 2026-08-21) — dark-hairline dev-ui theme applied to dark mode, COMPLETE. Zero-elevation token set, mono meta tier, token radii, accent reduced to CTA/brand/status-dot; light mode untouched. Lint + build clean; UI changes staged, not committed. See D-023 in `decisions.md`.
- Change: D-022 (Accepted, 2026-08-21) — frontend visual overhaul + dummy-data scaffolding, COMPLETE (superseded visually in dark mode by D-023). Backend untouched; the SSE stream still carries content deltas only. Citations, guardrail-warning demo, `/auth`, `/profile`, and sidebar history are presentation-only against `frontend/lib/mock.ts` — none of these are implemented capabilities and none are added to the phase ledger.
- Divergence note: D-022 edited `frontend/components/ui/chat-container.tsx`, which lies inside D-021's open-gate file list. Scope was visual/UX only (shell layout, streaming UX, mock sidebar); no session-persistence or listing mechanism was built, so D-021 remains Proposed with its gate OPEN.
- Gate status: OPEN for D-021. Do not edit `frontend/components/ui/chat-container.tsx`, `backend/main.py` session endpoints, or `backend/memory/*.py` for that feature until the briefing, quiz, and readiness confirmation complete.
- Last completed change before D-022: Closed D-019 (Accepted) on 2026-08-19 — `RERANK_SCORE_CUTOFF` sweep concluded after 3 of 5 planned points (0.0, 1.5, 3.0), not all 5. `LLMContextPrecisionWithoutReference`/`LLMContextRecall` declined monotonically as cutoff rose (0.608/0.265 → 0.530/0.227 → 0.406/0.167). A standalone zero-doc-count diagnostic across all 5 planned cutoffs confirmed why: 18%/28%/48%/80%/94% of the 50 held-out questions returned zero documents at cutoff 0.0/1.5/3.0/4.5/6.0 respectively — the decline is retrieval being deleted outright for a growing share of queries, not the cutoff selectively rejecting worse documents, so the remaining 2 points were judged not worth running. Decision: keep `RERANK_SCORE_CUTOFF` at its existing default `0.0` — no code change. The structurally-mismatched-document problem (D-017) remains open; a fixed absolute cutoff was ruled out as the fix, not replaced with one.
- Previously completed change: Reconciled Phase 3.5 (D-018) on 2026-08-19 — committed the in-progress `feat/replace-bm25-with-postgres-tsvector` migration (`BM25Retriever` → `FullTextRetriever` on Postgres `tsvector`/GIN, shared `tokenize()` module) and the `writer_node.py` append-turn timeout wrapper. Verified against the live DB before committing: `chunks.content_pretokenized`/`content_tsv` populated for all 132,974 rows, migration already applied and running, not merely written.
- Previously completed change: Tightened `BEHAVIORAL_GUARDRAILS` (D-017) on 2026-08-18; later found empirically insufficient (see D-017 addendum in `decisions.md`, dated 2026-08-19) — kept in the prompt but superseded in direction by D-019.
- Previously completed change: Fixed `orchestrator_node` retrieving on the raw, unresolved follow-up query (D-016) on 2026-08-18. Extracted `RagChain`'s condensation chain into shared `retrieval/query_condensation.py::condense_query`; `orchestrator_node` now loads memory, condenses the query against it, then retrieves, instead of running memory load and retrieval concurrently on the raw query. Comprehension gate ran before that code was edited.
- Status: Code and `decisions.md` reconciled through D-020. No open gate.
- Gate status: D-016/D-017/D-018/D-019/D-020 satisfied. D-019 was evaluation work and did not require the comprehension gate. D-020's index (Commit 2) and retriever (Commit 3) code ran the full gate (explain, quiz, re-quiz, readiness confirmation) before implementation, earlier in the same session; Commit 5 (default flip, `docker-compose.yml` pin) is a direct, already-understood consequence of that accepted decision, not new conceptual ground, and was not re-gated.
- Files changed (D-018): `backend/retrieval/fulltext_retriever.py` (new), `backend/retrieval/tokenize.py` (new), `backend/retrieval/bm25_retriever.py` (removed), `backend/retrieval/hybrid.py`, `backend/retrieval/chunks_retriever.py`, `backend/retrieval/reranker.py`, `backend/db/schema.sql`, `backend/ingestion/stackoverflow_loader.py`, `backend/scripts/backfill_pretokenized.py` (new), `backend/agents/nodes/writer_node.py`, `backend/main.py`, `backend/requirements.txt`, `decisions.md`, `flow.md`. Committed at `04a847f`.
- Files changed (D-019): `backend/evals/ragas_runner.py` (`--metrics`, `--workers`, `--pipeline-concurrency` flags added; pipeline stage parallelized; report now records `rerank_score_cutoff`/`metrics`) — uncommitted. `decisions.md`, `flow.md`.
- Files changed (D-020): `backend/db/schema.sql` (`idx_chunks_bm25`), `backend/retrieval/bm25_retriever.py` (new, re-added — removed in D-018, rebuilt on `pg_search` instead of the old in-process index), `backend/chain/rag_chain.py` (`SPARSE_RETRIEVER` switch, default flipped to `bm25`), `backend/main.py` (dead import removed), `backend/evals/sparse_diagnostic.py` (new), `backend/evals/ragas_runner.py` (`--metrics precision-recall`), `docker-compose.yml` (`paradedb/paradedb:0.25.3-pg18`), `decisions.md`, `flow.md`. Committed at `e803ee7`, `aa91366`, `858d456`; `docker-compose.yml`/`decisions.md`/`flow.md` uncommitted as of this entry.
- Open, unresolved: structurally-mismatched-but-highest-scoring retrieved documents (D-017's `LinkedList`-for-`List` case). D-019 ruled out a fixed absolute `RERANK_SCORE_CUTOFF` as the fix; a per-query-relative threshold (percentile, top-1 floor, z-score against that query's own candidates) was identified as structurally correct but not built — new scope, not started.
- Follow-up not in scope: Corpus has no document answering Java array/List/Collections reversal (verified by direct query against 132,981 ingested documents). Filling this gap is a Phase 3.1 ingestion decision, not part of D-016/D-017/D-019.

```mermaid
flowchart LR
    A["Phase or substantial change proposed"] --> B["Record proposed decision in decisions.md"]
    B --> C["Mark active path in flow.md"]
    C --> D["Explain files, functions, state, and tradeoffs"]
    D --> E["Quiz the user"]
    E --> F{"Key answers correct?"}
    F -- "No" --> G["Teach missed concepts"]
    G --> E
    F -- "Yes" --> H{"User confirms readiness?"}
    H -- "No" --> D
    H -- "Yes" --> I["Implement code"]
    I --> J["Update records at milestones and divergences"]
    J --> K["Reconcile actual flow at completion"]
```

## Implemented Phase Ledger

| Phase | Verified implementation | Evidence boundary |
| --- | --- | --- |
| Phase 1 - Foundation | FastAPI, PostgreSQL with pgvector, ingestion, RAG, basic frontend, and chat streaming exist. | Commits from `e8416f6`, current `backend/main.py`, `backend/chain/rag_chain.py`, and `frontend/`. |
| Phase 1.2 - Retrieval Quality | Dense score filtering, over-fetch, cross-encoder reranking, reranker cutoff, and empty-context handling exist. | Commits from `11594d0`, current retrievers, and `RagChain._answer`. |
| Phase 2 - Multi-Agent and Memory | `SynapticState`, LangGraph routing, triage, RAG, memory, orchestrator, Redis short-term memory, pgvector long-term memory, and checkpointing exist. | Branch `feat/memory-enginerring`, commits through `4f25ef4`, and current agent and memory modules. |
| Phase 3 - Context RAG | Context budgets, context assembly, compression path, query condensation, optional HyDE, and hybrid retrieval exist. | Branch `feat/context-engineering`, commits `e0470af`, `95c18f9`, `9d86b3f`, `72688b7`, and current context and retrieval modules. |
| Phase 3.1 - Answer-Grounded Dataset | Kaggle and StackExchange adapters, shared document building, document/chunk schema, holdout handling, and reference RAGAS code exist. | Branch `feat/update-dataset-and-ingestion`, commits through `7347a70`, and current ingestion and schema modules. |
| Phase 3.5 - Postgres Full-Text Search | Historical. Removed from code by D-031. In-memory BM25 replaced with a generated `tsvector`/GIN column on `chunks`, scored via `ts_rank_cd`; shared `tokenize()` used at ingestion and query time; live DB migration and backfill verified complete. | Branch `feat/replace-bm25-with-postgres-tsvector`, `backend/retrieval/fulltext_retriever.py`, `backend/retrieval/tokenize.py`, `backend/db/schema.sql`, decision D-018. |
| Phase 3.6 - Real BM25 via `pg_search` | `tsvector` replaced as the default sparse retriever with real BM25 scoring via the ParadeDB `pg_search` extension (`idx_chunks_bm25` index, `BM25Retriever`, `paradedb.score`) — fixes tsvector's AND-gate (partial-term matches dropped before scoring). `SPARSE_RETRIEVER` env switch keeps `FullTextRetriever`/tsvector live as the rollback path; tsvector/GIN deletion deferred one eval cycle past adoption (G-9). Verified: judge-free diagnostic (zero-doc rate 84%→10%, n=50) and RAGAS context precision/recall through the full hybrid pipeline (recall 0.056→0.085, precision 0.347→0.412, n=50, same judge). | Branch `feat/replace-tsvector-with-pg-search-bm25`, `backend/retrieval/bm25_retriever.py`, `backend/db/schema.sql` (`idx_chunks_bm25`), `backend/chain/rag_chain.py` (`SPARSE_RETRIEVER` default), `backend/evals/sparse_diagnostic.py`, decision D-020. |

D-031 update (2026-11-26): the `SPARSE_RETRIEVER` switch and the tsvector code named above are removed. On 2026-12-09 `drop_tsvector.sql` ran on the live database, so the tsvector column and its index are gone too.

| Phase | Verified implementation | Evidence boundary |
| --- | --- | --- |
| Retrieval follow-up - Hosted reranker | `backend/retrieval/reranker.py:rerank` uses Cohere Rerank 5 Fast through OpenRouter when `HOSTED_RERANKER_MODEL` is set, and falls back to the local GTE ModernBERT model on any failure. An answer that says nothing was found gets no sources. | PR #20, merge commit `92f2a70`. Decision D-044. |
| Phase 4 - Guardrails | Input heuristics, LLM classification, fail-closed routing, static refusals, a triage `blocked` route, windowed output checks with a final check and an overlap, a free prompt-leak check, withdrawal of a failed answer, saving only accepted answers, a withdrawn-answer notice in the chat window, real sources sent with the stop chunk, and a guardrail eval runner exist. The latest eval run on 312 questions blocked no good question and missed no attack. | Branch `feat/guardrails`, commits `76183d2`, `144dc24`, and `ea21d35`. PR #19, merge commit `80c004a`. Decisions D-038 to D-043. `experiments/guardrail_20261221_163859.json`. |
| Phase 5 - Implemented slices only | Langfuse traces, observed nodes, basic metrics, RAGAS reference evaluation code, and the basic chat UI exist. | Commits `60ac653` and `3646615`, current tracing, eval, metrics, and frontend code. The phase as a whole is not marked complete. |

## Startup Flow

FastAPI owns resource creation and injects shared dependencies before accepting requests.

```mermaid
flowchart TD
    A["FastAPI lifespan<br/>backend/main.py:lifespan"] --> B["Open Redis client"]
    A --> C["Open asyncpg pool"]
    A --> D["Create HuggingFaceEmbeddings"]
    D --> E["backend/agents/nodes/rag_agent.py:init"]
    E --> F["Build RagChain and HybridRetriever"]
    A --> G["Warm BM25 index"]
    A --> H["Create MemoryManager"]
    H --> I["Inject manager into memory and orchestrator modules"]
    A --> J["Open AsyncRedisSaver"]
    J --> K["Compile backend/agents/graph.py:graph_builder"]
    K --> L["Application ready"]
```

The current worktree also calls `backend/retrieval/reranker.py:preload` during startup.
That preload is uncommitted behavior and is not recorded as an accepted historical decision.
The ten second limit on saving a turn now lives in `backend/main.py:save_accepted_turn` (D-041).

## End-to-End Chat Request

```mermaid
flowchart TD
    UI["frontend/components/ui/chat-container.tsx<br/>handleSubmit"] --> SDK["OpenAI SDK<br/>chat.completions.create"]
    SDK --> API["POST /v1/chat/completions<br/>backend/main.py:chat_completions"]
    API --> QUERY["extract_query_from_messages"]
    API --> TRACE["make_langfuse_trace_id<br/>CallbackHandler"]
    API --> LOAD["MemoryManager.load"]
    LOAD --> STM[("Redis short-term turns")]
    LOAD --> LTM[("pgvector memory summaries")]
    API --> STATE["Assemble SynapticState"]
    STATE --> EVENTS["app_graph.astream_events"]
    EVENTS --> GUARD["guardrail_node"]
    GUARD --> SAFE{"guardrail_verdict present?"}
    SAFE -- "Yes" --> BLOCKED["blocked_node<br/>static refusal"]
    SAFE -- "No" --> TRIAGE["triage_node"]
    TRIAGE --> INTENT{"intent"}
    INTENT -- "rag or fallback" --> RAG["rag_agent"]
    INTENT -- "blocked" --> BLOCKED
    INTENT -- "memory" --> MEMORY["memory_node"]
    MEMORY --> RAG
    INTENT -- "multi" --> ORCH["orchestrator_node"]
    BLOCKED --> END["LangGraph END"]
    RAG --> END
    ORCH --> END
    EVENTS --> BRIDGE["backend/main.py:generate<br/>event-to-SSE bridge"]
    BRIDGE --> OUTCHECK["GuardrailClassifier.check_output<br/>at character windows and at the end"]
    BRIDGE --> SSE["chat.completion.chunk"]
    SSE --> UI
    OUTCHECK -- "all checks pass" --> APPEND["save_accepted_turn<br/>MemoryManager.append_turn"]
    APPEND --> STM
    APPEND --> DONE["finish_reason stop and data: DONE"]
    OUTCHECK -- "any check fails" --> WITHDRAW["finish_reason content_filter and data: DONE<br/>nothing saved"]
    WITHDRAW --> UI
```

## Ordered Request Calls

### 1. Frontend submission

1. `frontend/components/ui/chat-container.tsx:handleSubmit` creates a user message and an empty assistant message.
2. It keeps one browser-lifetime `session_id` in a React ref created with `crypto.randomUUID()`.
3. It calls the OpenAI client through `client.chat.completions.create` with `stream: true` and the current `session_id`.
4. It iterates SDK chunks and appends `choices[0].delta.content` to the assistant message.

### 2. FastAPI request setup

1. `backend/main.py:chat_completions` receives `ChatCompletionRequest` at `POST /v1/chat/completions`.
2. `extract_query_from_messages` walks backward to find the last user message and raises an HTTP error if none exists.
3. `make_langfuse_trace_id` normalizes a UUID-like session ID or derives a deterministic UUID5 trace ID.
4. `MemoryManager.load` concurrently loads short-term turns and relevant long-term summaries before graph execution.
5. `chat_completions` builds `SynapticState` with the query, memories, system prompt, empty result fields, trace metadata, and the `use_hyde` flag.
6. It passes the session ID to LangGraph as `thread_id` so `AsyncRedisSaver` can checkpoint graph state.
7. It returns a `StreamingResponse` backed by the nested `generate` async generator.

### 3. Graph entry and input guardrail

```mermaid
sequenceDiagram
    participant Graph as backend/agents/graph.py
    participant Node as guardrail_node
    participant Heuristics as guardrails/heuristics.py:check
    participant Classifier as GuardrailClassifier
    participant LLM as utility_llm
    participant Route as route_after_guardrail

    Graph->>Node: guardrail_node(SynapticState)
    Node->>Classifier: check_input(query, config)
    Classifier->>Heuristics: check(query)
    alt Known narrow pattern matches
        Heuristics-->>Classifier: category
        Classifier-->>Node: blocked GuardrailVerdict
    else No heuristic match
        Heuristics-->>Classifier: None
        Classifier->>LLM: classify query
        LLM-->>Classifier: JSON verdict
        Classifier->>Classifier: _parse with Pydantic
        Classifier-->>Node: GuardrailVerdict
    end
    alt Classifier raises
        Node->>Node: log and create classifier_error verdict
    end
    Node-->>Graph: guardrail_verdict or None
    Graph->>Route: route_after_guardrail(state)
```

1. `backend/agents/graph.py` starts every request at `guardrail_node`.
2. `GuardrailClassifier.check_input` runs `guardrails.heuristics.check` first.
3. A heuristic match returns a blocked verdict without an LLM call.
4. A miss calls `utility_llm`, strips optional JSON fences, and validates `GuardrailVerdict` with Pydantic.
5. Any exception in `guardrail_node` becomes a fail-closed `classifier_error` verdict.
6. The node stores only blocked verdicts in `SynapticState.guardrail_verdict`; a safe verdict becomes `None`.
7. `route_after_guardrail` sends blocked state to `blocked_node` and safe state to `triage_node`.
8. `blocked_node` selects a static refusal by category and writes `final_answer` without calling an LLM.

### 4. Triage and graph branches

`backend/agents/nodes/triage.py:triage_node` calls `Triage.run` with the query and short-term memory.
`Triage.run` asks `utility_llm` for a Pydantic-validated intent and metadata filters.

| Triage result | Exact graph path | Main work |
| --- | --- | --- |
| `rag` | `triage_node` -> `rag_agent` -> `END` | Assemble memory context, retrieve evidence, answer, and derive citations. |
| `memory` | `triage_node` -> `memory_node` -> `rag_agent` -> `END` | Reload memory into state, then execute the normal RAG path. |
| `multi` | `triage_node` -> `orchestrator_node` -> `END` | Load memory, condense the query against it, retrieve documents with the condensed query, then merge memory and retrieval with the main LLM. |
| `blocked` | `triage_node` -> `blocked_node` -> `END` | `route_query` returns `blocked`, and the static refusal is written without search or an answer model call (D-040). |
| Any other value | `triage_node` -> `rag_agent` -> `END` | `route_query` defaults every other value to `rag_agent`. The triage output is limited to the four intents, so this is a fallback only. |

### 5. RAG path

```mermaid
sequenceDiagram
    participant Node as rag_agent
    participant Context as context/engineer.py:assemble
    participant Chain as RagChain
    participant Condense as _condense
    participant HyDE as _hyde
    participant Hybrid as HybridRetriever
    participant Dense as ChunksRetriever
    participant Sparse as BM25Retriever
    participant Rank as reranker.rerank
    participant Answer as main_llm

    Node->>Context: assemble memory context
    Node->>Chain: ainvoke(question, memory_context, use_hyde)
    Chain->>Condense: rewrite follow-up when memory exists
    Condense-->>Chain: retrieval_question and condensed_query
    opt use_hyde is true
        Chain->>HyDE: generate_hypothetical_answer
        HyDE-->>Chain: answer-like retrieval_question
    end
    Chain->>Hybrid: ainvoke(retrieval_question)
    par Dense retrieval
        Hybrid->>Dense: pgvector cosine search
    and Sparse retrieval
        Hybrid->>Sparse: pg_search BM25 index (paradedb.score)
    end
    Dense-->>Hybrid: dense candidates
    Sparse-->>Hybrid: sparse candidates
    Hybrid->>Hybrid: deduplicate by exact page content
    Hybrid->>Rank: cross-encoder score and cutoff
    Rank-->>Chain: final top documents
    Chain->>Context: fit_chunks to token budget
    Chain->>Answer: original question, memory, fitted context
    Answer-->>Node: streamed answer
```

1. `rag_agent` calls `context.engineer.assemble` for short-term and long-term memory.
2. `RagChain._condense` calls the shared `retrieval/query_condensation.py::condense_query`, which keeps the original question when no memory exists.
3. When memory exists, `condense_query` sends only lines beginning with `Human:` to the condensation chain and produces a standalone retrieval question. `orchestrator_node` calls the same function before its own retrieval (see section 6).
4. `RagChain._hyde` optionally replaces only the retrieval question with `generate_hypothetical_answer` output.
5. `HybridRetriever._aget_relevant_documents` runs dense and sparse retrieval concurrently with `asyncio.gather`.
6. `ChunksRetriever` embeds the query, applies the pgvector cosine-distance cutoff, and over-fetches candidates.
7. `BM25Retriever` (the only sparse retriever since D-031) queries `chunks` via the `pg_search` extension's `idx_chunks_bm25` index (`id @@@ paradedb.match('content', query)`), scores with `paradedb.score(id)`, applies `BM25_MIN_SCORE`, and returns its top `BM25_TOP_K` candidates. No tokenizer call on the query — the index's own `source_code` tokenizer handles it, and unlike tsvector's `websearch_to_tsquery`/`@@` boolean match, `@@@` is not an AND-gate: a row with even one matching term is scored and returned rather than dropped. No in-memory corpus either way — every query hits the shared Postgres index directly.
8. `merge_candidates` deduplicates the combined candidates by exact `page_content`.
9. `reranker.rerank` cross-encodes the union, applies `RERANK_SCORE_CUTOFF`, and keeps `RETRIEVAL_TOP_K` documents.
10. `RagChain._answer` returns a static no-context reply when retrieval is empty.
11. Otherwise, `fit_chunks` enforces the retrieved-chunk token budget and the tagged main LLM chain generates the answer from the original question, memory, and fitted context.
12. `rag_agent` writes `final_answer`, `retrieved_chunks`, citations, condensed query, token counts, decisions, and budget state to `SynapticState`.

The current hybrid implementation is a deduplicated union followed by a cross-encoder rerank.
It is not reciprocal-rank fusion even if older planning text or commit wording uses the term RRF.

### 6. Memory and orchestration paths

```mermaid
flowchart LR
    A["MemoryManager.load"] --> B["asyncio.gather"]
    B --> C["ShortTermMemory.load"]
    B --> D["LongTermMemory.load"]
    C --> E[("Redis session turns")]
    D --> F[("pgvector memory summaries")]
    G["generate: save_accepted_turn"] --> H["MemoryManager.append_turn"]
    H --> I["ShortTermMemory.append"]
    I --> E
    J["DELETE /sessions/session_id"] --> K["MemoryManager.archive_session"]
    K --> L["Summarize sessions with at least 5 turns"]
    L --> M["LongTermMemory.save_summary"]
    M --> F
    K --> N["ShortTermMemory.delete"]

    O["orchestrator_node"] --> A
    A --> P["assemble memory-only bundle"]
    P --> Q["query_condensation.condense_query"]
    Q --> R["shared hybrid retriever"]
    R --> S["assemble bundle with chunks"]
    S --> T["Orchestrator.merge (original state.query)"]
```

- `MemoryManager.load` concurrently calls `ShortTermMemory.load` and `LongTermMemory.load`.
- Short-term memory uses `session:{session_id}:turns`, refreshes its TTL on append, caps stored turns, and truncates loaded context to its token budget.
- Long-term memory embeds the current query, searches stored summaries by cosine similarity, and applies relevance and recency scoring.
- `memory_node` reloads both memory sources and returns them into state before `rag_agent` runs.
- `orchestrator_node` calls `MemoryManager.load` first, assembles a memory-only bundle, and calls `query_condensation.condense_query` to resolve referential follow-ups (e.g. "how to do the same in react") against prior human turns before retrieval runs. This is sequential, not concurrent — retrieval depends on the condensed query. Retrieval still uses the shared hybrid retriever, and a second `assemble` call adds the retrieved chunks to the bundle. `Orchestrator.merge` receives the original `state["query"]`, not the condensed one, so the answer responds to what the user actually asked. `query_condensation.condense_query` is shared with `RagChain._condense` (see section 5) rather than duplicated.
- `backend/main.py:save_accepted_turn` persists the question and the final answer through `MemoryManager.append_turn` after every output check has passed. Static blocked refusals are saved too.
- That save has a ten second limit. A failure or a timeout is logged and swallowed, so it loses one turn and does not break the response.
- A withdrawn or cancelled answer saves nothing, neither the question nor the answer (D-041).
- `MemoryManager.archive_session` summarizes and clears only sessions with at least five turns.
- The LangGraph `AsyncRedisSaver` checkpoint is separate from conversation-turn storage even though both use Redis and the same session ID.

### 7. SSE bridge and output checks

No node runs after the answer is written.
`blocked_node`, `rag_agent` and `orchestrator_node` each go straight to `END`, and `backend/main.py:generate` owns the output checks and the save (D-038, D-041).

`generate` translates graph events into the OpenAI-compatible stream:

1. It emits an assistant role chunk before content.
2. It listens for `on_chat_model_stream` events tagged `final_answer`.
3. It adds each delta to an `OutputWindow` and yields the delta immediately.
4. Each time the window holds `OUTPUT_CHECK_WINDOW_CHARS` of unchecked text, it calls `output_check_blocks` with that text plus the `OUTPUT_CHECK_OVERLAP_CHARS` characters before it.
5. `GuardrailClassifier.check_output` first runs the free prompt-leak check. A match returns a blocked `leaked_prompt` verdict with no model call. Otherwise the model classifies the text.
6. A blocked verdict, or an error from the check itself, emits a `content_filter` finish chunk and `[DONE]` with no marker text, and returns without saving.
7. A static `blocked_node` response has no model stream, so `generate` takes its text from the root `on_chain_end` event and emits it as one chunk. Static refusals are never sent to the checker.
8. After the stream ends, the unchecked rest is checked the same way.
9. If every check passed, `save_accepted_turn` stores the question and answer, then `generate` updates in-memory metrics and emits `finish_reason="stop"` and `[DONE]`. The stop chunk carries a `citations` list from `chain/sources.py:build_sources` (D-043). The list is left out for a static refusal and for an answer that says nothing was found.
10. An upstream connection error emits a dedicated service message, and any other exception emits the generic failure message. Neither saves the turn. A cancelled stream saves nothing.

The final answer for the save, and the citations for the stop chunk, come from the root `on_chain_end` event, the one with no parent ids.

```mermaid
sequenceDiagram
    participant Model as Tagged final-answer model
    participant Generate as backend/main.py:generate
    participant Window as OutputWindow
    participant OutputGuard as check_output
    participant Memory as save_accepted_turn
    participant Client as OpenAI SDK client

    loop For each model delta
        Model-->>Generate: on_chat_model_stream delta
        Generate->>Window: add delta
        Generate-->>Client: yield delta immediately
        alt Window holds a full block of unchecked text
            Generate->>OutputGuard: block plus overlap
            alt blocked or check error
                OutputGuard-->>Generate: blocked
                Generate-->>Client: finish_reason content_filter
                Generate-->>Client: data DONE
            else safe
                OutputGuard-->>Generate: safe
            end
        end
    end
    Generate->>OutputGuard: unchecked rest plus overlap
    alt safe
        Generate->>Memory: question and answer
        Generate-->>Client: finish_reason stop
        Generate-->>Client: data DONE
    else blocked
        Generate-->>Client: finish_reason content_filter
        Generate-->>Client: data DONE
    end
```

Current output-guardrail limits are part of the actual flow:

- Text already yielded cannot be removed from the stream. The client removes it when it sees the withdrawal.
- Up to one window of text, plus text written while a check runs, can be on screen before a failure is known.
- The window of 1,000 characters has not been measured against real answer lengths.
- The orchestrator prompt is not part of the free leak check.
- Other static final answers or untagged model paths are not explicitly bridged by the current generator.

## Frontend Flow (D-022, implemented)

Routes: `/` (chat), `/auth` (mock sign-in), `/profile` (mock settings). `/auth` renders standalone; `/` and `/profile` render inside `app-shell.tsx`, which owns mobile-sidebar open state via `SidebarProvider` context.

```mermaid
flowchart TD
    subgraph AppShell
        SB["AppSidebar (mock history, UserMenu)"]
        MAIN["children column"]
    end
    subgraph MAIN["ChatContainer (page /)"]
        HD["header: PanelLeft toggle (mobile), title, SquarePen new chat, ThemeToggle"]
        MSGS["messages list — ChatMessage → AssistantMessage"]
        COMP["composer: textarea + Send/Stop swap"]
    end
    SB -- "onSelectConversation(mock)" --> MSGS
    COMP -- "send()/regenerate()" --> API["POST /api/chat (lines of JSON)"]
    API -- "token lines" --> MSGS
    MSGS -- "withdrawn flag from the proxy" --> WARN["WarningBanner"]
    MSGS -- "sources line from the proxy" --> CITE["CitationList"]
```

State movement in `ChatContainer`: `messages: Message[]` (`id, role, content, error?, withdrawn?, citations?`) is the single source of chat UI truth; `sessionId` ref regenerates on new-chat/sample-load; `abortRef`/`stoppedRef` own stream cancellation; `nearBottomRef` gates auto-scroll and is force-set true on send/regenerate/sample-load. Assistant messages get `error: true` only for non-abort failures; aborts return silently. Sidebar active item: `activeConversationId === null` means the live chat under "Today"; sending inside a loaded sample flips it to `'current'`.

Failure paths: fetch/network errors render a destructive error card with a Try-again shortcut into `regenerate()`; a withdrawn answer arrives as a `{"withdrawn": true}` line from `app/api/chat/route.ts`, which maps the `content_filter` finish reason to it (D-042). The chat window clears the answer text and shows the banner. Real sources arrive as a `{"sources": [...]}` line, which `lib/citations.ts:toCitations` turns into chips (D-043). Both terminate in normal message rendering, and no page-level error boundary exists client-side.



```mermaid
stateDiagram-v2
    [*] --> PhaseCreated
    PhaseCreated --> ProposedRecords: Record proposed decisions and planned flow
    ProposedRecords --> MentalModelGate: Before implementation
    MentalModelGate --> TeachingLoop: Incorrect or incomplete answer
    TeachingLoop --> MentalModelGate: Explain and re-quiz
    MentalModelGate --> Implementing: Correct answers and readiness confirmed
    Implementing --> MilestoneUpdate: Meaningful milestone
    MilestoneUpdate --> Implementing: Continue
    Implementing --> DivergenceUpdate: Code differs from plan
    DivergenceUpdate --> Implementing: Record reason and new path
    Implementing --> Reconciled: Phase completion
    Reconciled --> [*]: User prompted to review records
```

## Phase Update Lifecycle

### When a phase is created

- Add `Proposed` entries to `decisions.md` for meaningful choices.
- Replace the `Active Change` block with the planned file and function path.
- Show planned branches in Mermaid and label them as planned, not implemented.
- Proactively tell the user that the records were updated and that the quiz gate will run before code changes.

### Before phase implementation

- Re-read `decisions.md`, `flow.md`, the phase record, current branches, and relevant commits.
- Explain the proposed mental model at file, function, state, and dependency levels.
- Quiz the user with three to five questions covering execution order, ownership boundaries, failure behavior, and tradeoffs.
- Explain missed answers and re-quiz them until the key answers are correct.
- Ask the user to confirm readiness.
- Do not modify implementation code before both conditions are met.

### During implementation

- Update the active path at each meaningful milestone.
- Add or revise a decision when a meaningful choice is made or rejected.
- Record divergence before continuing with a path that differs from the accepted plan.
- Keep Mermaid diagrams synchronized with actual graph edges and call order.

### At phase completion

- Trace the code again instead of copying the planned path.
- Replace planned flow with actual flow.
- Mark decisions `Accepted`, `Rejected`, or `Superseded` with evidence.
- Update the implemented phase ledger only for capabilities present in code.
- Prompt the user to review both living records before declaring the phase complete.

## Flow Update Checklist

- [ ] The active change names the exact runtime or process segment being modified.
- [ ] Every changed module appears in the active path or is explicitly out of scope.
- [ ] Function names and graph edges match current code.
- [ ] State fields identify their writer and next reader.
- [ ] Concurrent work is shown as concurrent rather than sequential.
- [ ] Static outputs and streamed outputs are distinguished.
- [ ] Failure and blocked paths reach their actual terminal nodes.
- [ ] Mermaid diagrams describe implemented behavior and render with valid syntax.
- [ ] Planned phases are not presented as implemented.
- [ ] `decisions.md` records the reasons and accepted tradeoffs behind meaningful path changes.
