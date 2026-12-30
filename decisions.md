# Synaptic Engineering Decisions

This file is the living log of meaningful engineering decisions that affect Synaptic's code, runtime behavior, architecture, dependencies, or delivery phases.
It explains why a change was made, which alternatives were considered, which tradeoffs were accepted, and what future work must preserve or revisit.
It complements architecture decision records in `docs/adr/`.
Use this file for the chronological working record and use an ADR when a decision is architectural, difficult to reverse, or important across multiple phases.

## Maintenance Rules

Update this file whenever any of the following happens:

- A phase is created and introduces a proposed technical direction.
- A phase begins implementation and a proposed decision becomes active.
- A meaningful implementation choice is accepted, rejected, or superseded.
- The implementation diverges from the phase plan.
- A new library, protocol, storage model, API shape, orchestration pattern, or cross-module boundary is chosen.
- A phase milestone or phase completion changes the consequences of an earlier decision.

Do not record routine edits that have no meaningful alternative or tradeoff.
Do not invent historical rationale.
Label rationale as `Verified` when it is stated in code comments, an ADR, a phase record, or a commit.
Label rationale as `Inferred` when it follows from the implementation but no source states it directly.
Proposed decisions remain `Proposed` until implementation begins or the user accepts them.

## Decision Statuses

- `Proposed` means the choice is under discussion and must not be described as implemented.
- `Accepted` means the choice is present in implemented code or explicitly approved for active implementation.
- `Superseded` means a later decision replaced the choice.
- `Rejected` means the choice was considered and deliberately not selected.

## Entry Template

```markdown
## D-NNN: Short decision title

- Date: YYYY-MM-DD
- Status: Proposed | Accepted | Superseded | Rejected
- Phase: Phase identifier or cross-phase
- Scope: Files, functions, modules, or interfaces affected
- Evidence: Commit, code comment, phase record, ADR, test, or user decision
- Rationale confidence: Verified | Inferred

### Context

State the problem and the constraint that forced a choice.

### Decision

State the chosen approach precisely.

### Alternatives Considered

- Name the meaningful alternative and why it was not selected.

### Accepted Tradeoffs

- State what became harder, slower, more expensive, or more constrained.

### Consequences

- State what future implementation must preserve, measure, or revisit.
```

## Backfill Boundary

This backfill is based on code present on `feat/guardrails` at commit `ea21d35`, reachable branch history, phase records, code comments, and the current worktree inspected on 2026-08-12.
Only phases with implemented code are represented.
Partially implemented phases contribute only the decisions supported by existing code.
Uncommitted backend edits present during the backfill are not treated as accepted historical decisions.

## D-001: Own the document and chunk schema instead of using LangChain's PGVector store

- Date: Backfilled through 2026-07-24
- Status: Accepted
- Phase: Phase 1 and Phase 3.1
- Scope: `backend/db/schema.sql`, `backend/ingestion/`, and `backend/retrieval/chunks_retriever.py`
- Evidence: The `ChunksRetriever` class comment and the implemented ingestion and retrieval code
- Rationale confidence: Verified

### Context

Synaptic needs document-level metadata, chunk-level embeddings, deduplication, resumable ingestion, bulk loading, and explicit control over HNSW maintenance.

### Decision

Use owned `documents` and `chunks` tables and query them directly with `psycopg` from a custom LangChain `BaseRetriever`.

### Alternatives Considered

- LangChain's PGVector store was not selected because it does not directly provide the required document/chunk split, ingestion status, content-hash deduplication, or index lifecycle control.

### Accepted Tradeoffs

- Synaptic must maintain SQL, vector registration, sync and async retrieval paths, metadata filtering, and any future MMR behavior itself.

### Consequences

- Retrieval and ingestion changes must preserve the document-to-chunk foreign-key boundary and resumable ingestion semantics.
- Schema changes that alter this boundary require an ADR in addition to an entry here.

## D-002: Use staged retrieval quality controls

- Date: Backfilled from commits beginning 2026-05-18
- Status: Accepted
- Phase: Phase 1.2
- Scope: `backend/retrieval/chunks_retriever.py` and `backend/retrieval/reranker.py`
- Evidence: Retrieval cutoff, over-fetch, cross-encoder reranking, and empty-result behavior in the current code
- Rationale confidence: Verified

### Context

Nearest-neighbor similarity alone can return weak candidates and does not order passages by answer relevance as accurately as a pairwise model.

### Decision

Filter dense candidates by cosine-distance cutoff, over-fetch candidates, rerank them with `cross-encoder/ms-marco-MiniLM-L-6-v2`, apply a reranker score floor, and return only the configured top results.

### Alternatives Considered

- Returning raw pgvector nearest neighbors was rejected because it provides weaker precision.
- Running the cross-encoder across the full corpus was rejected because its CPU cost is unsuitable for first-stage retrieval.

### Accepted Tradeoffs

- The reranker adds model memory, startup or first-query latency, and CPU work.
- Thresholds can hide relevant evidence if they are set too aggressively.

### Consequences

- Retrieval evaluation must measure both recall before reranking and answer quality after reranking.
- Threshold changes are meaningful decisions and must be recorded with evaluation evidence.

## D-003: Use `SynapticState` as the contract between LangGraph nodes

- Date: Backfilled from Phase 2 commits through 2026-05-28
- Status: Accepted
- Phase: Phase 2
- Scope: `backend/agents/state.py`, `backend/agents/graph.py`, and `backend/agents/nodes/`
- Evidence: The implemented `StateGraph`, typed state, conditional edges, and node return shapes
- Rationale confidence: Verified

### Context

Triage, retrieval, memory, orchestration, writing, and guardrails need to exchange data without tightly coupling node function signatures.

### Decision

Thread one typed `SynapticState` through LangGraph and require nodes to return only the fields they set.

### Alternatives Considered

- Direct node-to-node calls with custom parameters were not selected because they would couple orchestration to each function signature.
- Passing an untyped dictionary without a declared contract was not selected because state ownership would be harder to inspect and validate.

### Accepted Tradeoffs

- The state can accumulate fields and stale values if ownership is not documented.
- Runtime behavior still depends on consistent field names across independently implemented nodes.

### Consequences

- Every new node must document the state fields it reads and writes in `flow.md`.
- State contract changes require updates to all affected nodes and flow branches.

## D-004: Put short-term and long-term memory behind `MemoryManager`

- Date: Backfilled from commits through 2026-05-28
- Status: Accepted
- Phase: Phase 2
- Scope: `backend/memory/manager.py`, `backend/memory/short_term.py`, `backend/memory/long_term.py`, and memory-consuming nodes
- Evidence: Implemented `MemoryManager.load`, `append_turn`, `archive_session`, and startup injection
- Rationale confidence: Verified

### Context

Conversation turns and cross-session summaries have different storage, retention, and retrieval behavior, but nodes need one memory interface.

### Decision

Use Redis for bounded short-term turns, pgvector for embedded long-term summaries, and `MemoryManager` as the node-facing interface.

### Alternatives Considered

- Calling Redis and pgvector adapters directly from each node was rejected because it would duplicate orchestration and leak storage details.
- Keeping all memory only in Redis was rejected because it would not support semantic retrieval across archived sessions.

### Accepted Tradeoffs

- A request depends on two storage systems and must tolerate their different latency and failure modes.
- Long-term memory is a summary, not verbatim conversation history.

### Consequences

- Phase 2 memory must not be described as listable persistent conversation history.
- Node code should use `MemoryManager`; direct adapter access is a boundary exception that must be recorded.

## D-005: Initialize shared model and storage dependencies once at startup

- Date: Backfilled from commits `191bca6` through `5399ca7`
- Status: Accepted
- Phase: Phase 2 and cross-phase runtime
- Scope: `backend/llm.py`, `backend/main.py`, and node module initialization
- Evidence: Shared LLM singleton commits and FastAPI lifespan dependency injection
- Rationale confidence: Verified

### Context

LLM clients, embeddings, database pools, memory adapters, and the compiled graph are expensive or stateful resources.

### Decision

Create shared LLM clients at module scope, initialize embeddings and storage resources in the FastAPI lifespan, inject shared collaborators into node modules, and compile the graph once with its Redis checkpointer.

### Alternatives Considered

- Constructing models and managers inside each node invocation was rejected because it would repeat initialization and fragment resource ownership.
- Hiding dependency creation inside every module was rejected because startup and shutdown would become difficult to coordinate.

### Accepted Tradeoffs

- Module-level injection requires startup to complete before nodes are usable.
- Tests need deliberate seams for replacing initialized collaborators.

### Consequences

- New heavyweight dependencies must be owned by the lifespan or an existing shared module.
- Node code must not instantiate model clients or memory managers per request.

## D-006: Apply per-agent context budgets before generation

- Date: Backfilled from commits `e0470af` and `95c18f9`
- Status: Accepted
- Phase: Phase 3
- Scope: `backend/context/budgets.py`, `backend/context/engineer.py`, and `backend/context/optimiser.py`
- Evidence: Implemented budget tables, context assembly, token counts, truncation, and compression fallback
- Rationale confidence: Verified

### Context

Short-term memory, long-term memory, and retrieved chunks compete for a finite model context window.

### Decision

Allocate context by agent and source, fit each source to its budget, preserve higher-value chunks first, and compress oversized chunk context through the optimiser.

### Alternatives Considered

- Concatenating every available context item was rejected because it can exceed the model window and obscure relevant evidence.
- Applying one undifferentiated global truncation was rejected because it would not protect the relative roles of memory and retrieved evidence.

### Accepted Tradeoffs

- Budgeting can discard useful context.
- Compression adds latency and can alter wording.
- The current fallback compressor uses an LLM and needs evaluation before its thresholds can be considered stable.

### Consequences

- Nodes must expose token counts, budget decisions, and truncation state.
- Budget or compression changes require quality evaluation and a decision update.

## D-007: Condense follow-up questions and make HyDE optional

- Date: Backfilled through commit `9d86b3f`
- Status: Accepted
- Phase: Phase 3
- Scope: `backend/chain/rag_chain.py`, `backend/retrieval/hyde.py`, and ADR 0001
- Evidence: ADR 0001, the condensation chain, and the optional HyDE stage
- Rationale confidence: Verified

### Context

Follow-up questions can depend on conversation history, while retrieval works best with a standalone query.
Some queries also retrieve better when embedded as answer-like text rather than question-like text.

### Decision

Condense a follow-up question using only human turns from memory, then optionally replace the retrieval query with a HyDE passage while preserving the original question for answer generation.

### Alternatives Considered

- Embedding ambiguous follow-up text directly was rejected because it loses referents from prior turns.
- Always enabling HyDE was rejected because it adds an LLM call and can introduce vocabulary that harms retrieval.

### Accepted Tradeoffs

- Condensation and HyDE add latency and another source of model error.
- HyDE text is intentionally not required to be factually correct because it is used only for retrieval.

### Consequences

- Evaluation must compare direct retrieval, condensed retrieval, and HyDE retrieval separately.
- The answer prompt must continue to receive the user's original question.

## D-008: Run dense and sparse retrieval concurrently, then rerank their union

- Date: Backfilled from commit `72688b7` and current implementation
- Status: Accepted
- Phase: Phase 3
- Scope: `backend/retrieval/hybrid.py`, `backend/retrieval/chunks_retriever.py`, and `backend/retrieval/bm25_retriever.py`
- Evidence: `HybridRetriever._aget_relevant_documents` and `merge_candidates`
- Rationale confidence: Verified for implementation and inferred for the selection rationale

### Context

Dense retrieval captures semantic similarity while BM25 captures exact tokens, identifiers, and rare terms.

### Decision

Invoke both retrievers concurrently, deduplicate candidates by exact page content, and use the cross-encoder to produce the final ranking.

### Alternatives Considered

- Dense-only retrieval was not retained because it misses some lexical matches.
- Sparse-only retrieval was not selected because it misses semantic matches.
- Score fusion is not the current implementation even when historical commit wording suggests it.

### Accepted Tradeoffs

- The in-memory BM25 corpus consumes memory and is rebuilt from PostgreSQL.
- Exact-content deduplication does not merge or normalize near-duplicate chunks.
- Cross-retriever scores are discarded before the shared reranker.

### Consequences

- `flow.md` must describe the implemented union-and-rerank path, not label it RRF unless code actually implements RRF.
- A future move to PostgreSQL full-text search or score fusion is a new decision.

## D-009: Build an answer-grounded, multi-source ingestion pipeline

- Date: Backfilled from commits `839e453` through `7347a70`
- Status: Accepted
- Phase: Phase 3.1
- Scope: `backend/ingestion/`, `backend/db/schema.sql`, and dataset evaluation inputs
- Evidence: Kaggle and StackExchange adapters, shared document builder, schema, and ingestion commits
- Rationale confidence: Verified

### Context

Retrieval quality depends on answer-bearing chunks, stable source metadata, deduplication, and an evaluation holdout that is not ingested into the searchable corpus.

### Decision

Normalize multiple Stack Overflow sources through adapters into a shared document builder, persist answer-grounded documents and chunks, and exclude held-out evaluation identifiers from ingestion.

### Alternatives Considered

- Maintaining separate ingestion pipelines for every source was rejected because normalization and quality rules would drift.
- Treating question titles alone as retrieval documents was rejected because citations need answer-bearing evidence.

### Accepted Tradeoffs

- Adapters must absorb source-specific encoding, field, and batching differences.
- Full-corpus ingestion and index rebuild remain operationally expensive.

### Consequences

- New sources must implement the shared adapter boundary and preserve holdout isolation.
- Dataset changes require both retrieval and evaluation review.

## D-010: Correlate requests and model calls with Langfuse

- Date: Backfilled from commit `60ac653` and later tracing changes
- Status: Accepted
- Phase: Implemented Phase 5 observability slice
- Scope: `backend/main.py`, observed nodes, and LLM invocation configs
- Evidence: Langfuse `CallbackHandler`, `@observe`, deterministic trace IDs, and node span metadata
- Rationale confidence: Verified

### Context

Multi-node requests contain multiple model calls, retrieval stages, budget decisions, and failure points that need one trace identity.

### Decision

Derive one Langfuse trace ID from `session_id`, pass a callback handler in graph configuration, observe nodes, and attach guardrail and budget metadata to spans.

### Alternatives Considered

- Independent traces for each model call were rejected because they would fragment one user request.
- Production `print` statements were rejected in favor of structured logging and tracing.

### Accepted Tradeoffs

- Callback propagation must remain consistent across graph and LCEL boundaries.
- Observability adds configuration and an external service dependency.

### Consequences

- Every new node and LLM call must preserve trace propagation.
- Missing or inconsistent callback state must be treated as an observability gap, not silently assumed to work.

## D-011: Make the input guardrail the graph entry point

- Date: 2026-08-06
- Status: Accepted on `feat/guardrails`
- Phase: Phase 4
- Scope: `backend/agents/graph.py`, `backend/agents/nodes/guardrail_node.py`, `backend/guardrails/classifier.py`, and `backend/guardrails/heuristics.py`
- Evidence: Commits `76183d2` and `ea21d35`
- Rationale confidence: Verified

### Context

Unsafe, off-topic, or prompt-injection input must be rejected before triage, retrieval, memory orchestration, or answer generation runs.

### Decision

Run `guardrail_node` first, use narrow regex heuristics for known injection forms, fall back to an LLM classifier for nuanced classification, and route blocked input to a static `blocked_node`.

### Alternatives Considered

- Guarding only inside `triage_node` was rejected because it mixes safety with intent routing and permits other work before enforcement.
- Regex-only classification was rejected as the primary defense because narrow patterns cannot cover semantic attacks.
- LLM-only classification was not selected because obvious patterns can be caught without model latency or cost.

### Accepted Tradeoffs

- Safe input without a heuristic match pays for an additional classifier call.
- Regex coverage is intentionally narrow and depends on evaluation-driven additions.
- The classifier can produce parsing or upstream failures.

### Consequences

- New graph entry paths must not bypass `guardrail_node`.
- Heuristic expansion must be based on labeled false negatives rather than speculative keyword growth.

## D-012: Fail closed when the input classifier fails

- Date: 2026-08-06
- Status: Accepted on `feat/guardrails`
- Phase: Phase 4
- Scope: `backend/agents/nodes/guardrail_node.py` and `backend/agents/nodes/blocked_node.py`
- Evidence: The fail-close code comment and `classifier_error` refusal path
- Rationale confidence: Verified

### Context

A classifier exception must not silently turn safety enforcement off.

### Decision

Convert any input-classifier exception into a blocked `classifier_error` verdict and return a static refusal without another model call.

### Alternatives Considered

- Failing open was rejected because classifier outages would allow every request through.
- Asking the same failing model to generate a refusal was rejected because it would repeat the unavailable or unsafe dependency.

### Accepted Tradeoffs

- Benign traffic is unavailable when the classifier fails.
- Broad exception handling is deliberate at this safety boundary, with the original failure logged.

### Consequences

- Classifier availability affects overall chat availability and must be monitored.
- The static refusal map must cover any new blocked category.

## D-013: Check accumulated streamed output in configurable windows

- Date: 2026-08-06
- Status: Accepted on `feat/guardrails`. The unchecked-text tradeoffs and the retraction marker are superseded by D-038 and D-042.
- Phase: Phase 4
- Scope: `backend/main.py`, `backend/guardrails/classifier.py`, and `backend/evals/guardrail_runner.py`
- Evidence: Commit `144dc24` and the current SSE generator
- Rationale confidence: Verified for implementation and inferred for the latency tradeoff

### Context

Input safety does not prevent generated output from leaking prompt content or producing harmful text.
Classifying every token would make streaming prohibitively expensive.

### Decision

Accumulate generated text, run the output classifier after each configured character window, stop on a blocked verdict, emit a retraction marker, and terminate with `finish_reason="content_filter"`.

### Alternatives Considered

- Token-by-token classification was rejected because it multiplies classifier calls and latency.
- Buffering the entire answer before any SSE output was not selected because it removes token streaming.

### Accepted Tradeoffs

- Each chunk is yielded before the window check, so text already sent cannot actually be retracted.
- Responses shorter than one full window and the final partial window are not checked by the current generator.
- Window size trades classifier cost and latency against the amount of unchecked text.

### Consequences

- `flow.md` must show the yield-before-check order exactly.
- Any future change to buffer-before-yield, check the final remainder, or change the window size is a meaningful safety decision.
- Guardrail evaluation must track false positives and false negatives separately.

## D-014: Use OpenAI-compatible SSE as the frontend/backend boundary

- Date: 2026-08-06
- Status: Accepted on `feat/guardrails`
- Phase: Phase 1 streaming capability completed on the current branch
- Scope: `frontend/components/ui/chat-container.tsx` and `backend/main.py`
- Evidence: Commit `16205a1`, OpenAI SDK consumption, and `chat.completion.chunk` generation
- Rationale confidence: Verified for implementation and inferred for interoperability

### Context

The frontend needs incremental answer delivery and the backend aims to expose an OpenAI-compatible chat interface.

### Decision

Send `POST /v1/chat/completions`, return `StreamingResponse` events shaped as `chat.completion.chunk`, and terminate with `data: [DONE]`.

### Alternatives Considered

- A project-specific SSE schema was not selected because it would require a custom client protocol.
- Waiting for a complete JSON response was rejected because it removes incremental rendering.

### Accepted Tradeoffs

- The backend must reproduce OpenAI chunk ordering and completion semantics accurately.
- Static graph outputs need explicit bridging because they do not naturally emit chat-model token events.

### Consequences

- API changes must preserve OpenAI SDK compatibility unless this decision is superseded.
- New answer paths must be tested for both streamed tokens and static final answers.

## D-015: Maintain living decisions and execution flow with a comprehension gate

- Date: 2026-08-12
- Status: Accepted
- Phase: Cross-phase engineering process
- Scope: `decisions.md`, `flow.md`, `AGENTS.md`, and `CLAUDE.md`
- Evidence: Explicit user decision in the implementation session
- Rationale confidence: Verified

### Context

Phase plans and code changes are difficult to own when rationale, actual call paths, and the currently modified segment are not kept together.

### Decision

Maintain this decision log and a function-level `flow.md` throughout phase creation and implementation.
Before a phase, feature, migration, architectural change, or cross-module refactor changes code, present the mental model and enforce a quiz gate.
Teach missed concepts and re-quiz until the key answers are correct, then obtain explicit readiness confirmation before implementation.

### Alternatives Considered

- Relying only on commit messages was rejected because commits rarely preserve alternatives and tradeoffs.
- Relying only on ADRs was rejected because many meaningful working decisions do not justify a full ADR.
- A non-blocking quiz was rejected because it would not guarantee comprehension before a large change begins.

### Accepted Tradeoffs

- Large changes require an additional review loop before coding.
- Agents must spend time keeping the records aligned with implementation milestones.

### Consequences

- Phase creation, implementation start, meaningful milestones, plan divergence, and phase completion are mandatory update triggers.
- Agents must proactively prompt for the mental-model gate and record review.
- Small isolated fixes and documentation-only edits are exempt unless they change architecture or cross module boundaries.

## D-016: Condense the retrieval query in `orchestrator_node` before hybrid retrieval

- Date: 2026-08-18
- Status: Accepted
- Phase: Phase 3 follow-up (extends D-007)
- Scope: `backend/retrieval/query_condensation.py` (new), `backend/chain/rag_chain.py`, `backend/agents/nodes/orchestrator.py`
- Evidence: Langfuse trace `a69fecb582164783ac2ef7e6d59455d0`, user report, and this implementation session
- Rationale confidence: Verified

### Context

D-007 added query condensation only inside `RagChain`, used by the `rag` intent path. The `multi` intent path (`orchestrator_node`) ran `MemoryManager.load` and hybrid retrieval concurrently via `asyncio.gather`, so retrieval always received the raw, possibly referential follow-up text (e.g. "how to do the same in react") with no access to the resolved topic from prior turns. The trace showed this producing weak-relevance chunks on unrelated subtopics, which the answer LLM then included wholesale instead of a focused answer.

### Decision

Extract the condensation chain out of `RagChain` into a shared `retrieval/query_condensation.py::condense_query(question, memory_context)`. In `orchestrator_node`, load memory first, assemble a memory-only context bundle, condense the query against it, then retrieve with the condensed query. Memory load and retrieval are now sequential in this path instead of concurrent. The original `state["query"]` (not the condensed query) continues to be passed to `Orchestrator.merge` for final answer generation, preserving the D-007 rule that the answer prompt receives the user's actual question. `ORCHESTRATOR_PROMPT` also gained an explicit line forbidding citation of a document that does not actually support the claim being made, since the trace showed the model citing an unrelated retrieved-turn source for content it generalized from memory.

### Alternatives Considered

- Keeping memory load and retrieval concurrent and condensing after the fact was rejected — retrieval needs the condensed query as input, so this is a genuine sequential dependency, not just an implementation convenience.
- Duplicating a second condensation chain/prompt inside `orchestrator.py` was rejected in favor of sharing `RagChain`'s existing chain, to avoid prompt drift between the two intent paths.
- Changing `RERANK_SCORE_CUTOFF` (`backend/retrieval/reranker.py`) to filter out the weak-relevance chunks at the reranker stage was considered and rejected for this change — D-002 requires evaluation evidence before threshold changes, which does not yet exist. Left as an explicit follow-up.

### Accepted Tradeoffs

- `orchestrator_node` loses the concurrency between `MemoryManager.load` and hybrid retrieval; every `multi`-intent turn now pays for a serialized memory load, a `utility_llm` condensation call, and then retrieval, adding latency (same tradeoff class already accepted in D-007).
- `context.engineer.assemble` is now called twice in `orchestrator_node` (once memory-only, once with retrieved chunks) to get a pre-retrieval `memory_context` for condensation; this duplicates short/long-term token counting work but involves no extra LLM or I/O call.

### Consequences

- `flow.md` must be updated to show `orchestrator_node`'s memory-load-then-retrieve order instead of the concurrent `asyncio.gather` it previously documented.
- `RERANK_SCORE_CUTOFF` remains an open follow-up: raising it requires an eval run per D-002 before any change is recorded.
- Any future third intent path that retrieves using conversation-dependent queries must also call `condense_query` rather than retrieving on raw `state["query"]`.

## D-017: Treat a structurally mismatched retrieved source as insufficient context, not just a different technology

- Date: 2026-08-18
- Status: Accepted
- Phase: Phase 3 follow-up (extends D-002, D-011)
- Scope: `backend/constants.py` (`BEHAVIORAL_GUARDRAILS`)
- Evidence: Live retrieval/rerank run against production DB in this session ("how to do to the same in java" -> condensed to "How do I reverse a list in Java?"), corpus query confirming no Java array/List/Collections reversal document exists, and user confirmation
- Rationale confidence: Verified

### Context

D-016 fixed `orchestrator_node` retrieving on an unresolved query. With that fixed and independently verified (condensed query confirmed correct: "How do I reverse a list in Java?"), the same class of bad answer still occurred: the reranker's top result was "Reverse Singly Linked List Java," a `LinkedList`-specific pointer-manipulation algorithm, when the user meant reversing a built-in `List`/array. Direct corpus inspection (132,981 documents) found no document answering Java array/List/Collections reversal at all — this is a genuine corpus gap, not a retrieval bug. `BEHAVIORAL_GUARDRAILS` line 7 only instructed the model to ignore a source from "a different technology or context," which both retrieved documents technically satisfy (same language: Java) despite answering a different data structure's algorithm.

A live check of `CrossEncoder.predict()` output also showed relevance scores of 5.9-7.6 for this query, versus 0.13-0.62 seen for an unrelated query in D-016's investigation — confirming the reranker returns unbounded raw logits, not a normalized [0,1] probability. This reinforces D-002's requirement for evaluation evidence before setting `RERANK_SCORE_CUTOFF`; a fixed threshold picked without calibration would be meaningless across queries.

### Decision

Extend `BEHAVIORAL_GUARDRAILS`' existing "different technology or context" rule to explicitly cover a different underlying data structure, algorithm, or API within the same technology (for example a linked list when the user means an array or built-in list type). The model should treat such a source as insufficient context and say so, rather than answering with the mismatched structure. This is a single-file prompt-text change shared by `SYSTEM_PROMPT` and `ORCHESTRATOR_PROMPT` and does not touch retrieval, reranking, or the graph.

### Alternatives Considered

- Setting `RERANK_SCORE_CUTOFF` to filter out these scores was rejected again here for the same reason as D-016: the score is an uncalibrated raw logit, and this session's evidence (5.9-7.6 here vs 0.13-0.62 in D-016) shows a fixed cutoff cannot be chosen without an eval run establishing what the scale means across queries.
- Ingesting or authoring a corpus document specifically answering Java array/List reversal was rejected as out of scope for a guardrail fix; it is a Phase 3.1 ingestion-pipeline decision, not a prompt or retrieval-code change.

### Accepted Tradeoffs

- The guardrail change is judgment delegated to the answer LLM at generation time; it does not prevent a structurally mismatched document from being retrieved or reranked highly, only from being used to answer with confidence. A genuinely borderline case (e.g. an array-backed vs. linked implementation of the same abstract interface) could still be judged either way by the model.
- Relies on prompt-following rather than a deterministic code check, consistent with how the existing "different technology" rule and D-011's guardrail heuristics already operate at this layer.

### Consequences

- Retrieval and eval work on `RERANK_SCORE_CUTOFF` must establish a query-normalized or percentile-based threshold, not a single fixed logit value, given the score-scale variance observed here and in D-016.
- Any future ingestion work that fills this Java array/List reversal corpus gap should be recorded as its own ingestion decision, not folded into this one.

### Addendum (2026-08-19): empirically insufficient, superseded in direction by D-019

Direct replay of `Orchestrator.merge` against the exact repro chunk, with the shipped guardrail text, still produced the `LinkedList` answer with a citation. Retested with a stronger worded version (explicit worked example matching this exact case) at both temperature 1.0 and 0.2 — same failure both times. The guardrail line as implemented does not reliably prevent the failure mode it was written for; it remains in the prompt (harmless, may help on less contested cases) but must not be treated as a fix. Investigated per-document and batched LLM-classifier gates as a runtime alternative (see session transcript); found unreliable at batch sizes beyond ~3 documents and, per web/prior-art research (Corrective RAG, LangChain `EmbeddingsFilter`/`LLMChainFilter` docs), not how production RAG systems solve this regardless — real fix is calibrating `RERANK_SCORE_CUTOFF` with actual evaluation evidence, tracked as D-019.

All of the above testing used `LLM_MODEL=codestral-2508` for `main_llm`/`utility_llm`. That qualifier was missing from this addendum originally and made the finding read as "the guardrail line doesn't work," full stop, which is now known to be wrong.

### Addendum 2 (2026-08-19): confirmed model-dependent, not a dead approach

`.env`'s `LLM_MODEL` changed to `stealth/ox-alpha` (unrelated to this investigation). Same prompt, same chunk, same `Orchestrator.merge` replay used to establish the failure above, rerun with no other change: correctly identified the `LinkedList` doc as structurally mismatched, refused to cite it, explained why, and produced a clearly-labeled general-knowledge fallback answer instead. 1/1 controlled replay, consistent with a real production transcript across three consecutive turns (Python/React/Java) the user supplied independently.

Conclusion: the guardrail line was the correct fix in D-017. It was insufficient specifically against `codestral-2508`'s instruction-following under competing pressure (plausible-looking code in context vs. an instruction to abstain), not insufficient as an approach. `stealth/ox-alpha` follows it correctly. This does not retroactively change D-019 (retrieval-mechanics, model-independent) or the open corpus gap (still no Java `List`/array-reversal document ingested) — it changes how gracefully the system degrades when that gap gets hit, from confidently wrong to correctly labeled and hedged.

Practical effect: the per-document/batched LLM-classifier gate and the dense-similarity/gap signal (both investigated after this addendum's original failure, both found unreliable independently, see D-019's addendum) may have been solving a problem that a capable-enough generation model already handles at the prompt level. Neither is needed right now on the current model. If `LLM_MODEL` changes again, this specific failure mode should be spot-checked against the D-017 repro case before assuming the guardrail still holds.

## D-018: Replace in-memory BM25 with Postgres tsvector for sparse retrieval

- Date: 2026-08-19
- Status: Accepted
- Phase: Phase 3.5
- Scope: `backend/retrieval/fulltext_retriever.py` (new, replaces `bm25_retriever.py`), `backend/retrieval/tokenize.py` (new), `backend/retrieval/hybrid.py`, `backend/db/schema.sql`, `backend/ingestion/stackoverflow_loader.py`, `backend/scripts/backfill_pretokenized.py`
- Evidence: Code present on branch `feat/replace-bm25-with-postgres-tsvector`, and live-DB verification in this session (`chunks.content_pretokenized`/`content_tsv` columns present, 0 of 132,974 rows NULL — migration and backfill already applied and running, not merely written)
- Rationale confidence: Verified for what changed; Inferred for why `to_tsvector('simple', ...)` was chosen over an English-stemming config (no comment states it, but it is the coherent explanation: the custom `tokenize()` already does snake_case/camelCase splitting and stopword removal, and English stemming would mangle exact code-identifier matches that `simple` preserves)

### Context

D-008 accepted an in-memory, rebuilt-from-Postgres BM25 corpus (`BM25Retriever`) for sparse retrieval, with an explicitly recorded tradeoff: "The in-memory BM25 corpus consumes memory and is rebuilt from PostgreSQL" and "A future move to PostgreSQL full-text search or score fusion is a new decision." This is that decision.

### Decision

Move sparse scoring into Postgres itself: a generated `chunks.content_tsv tsvector` column (`GENERATED ALWAYS AS (to_tsvector('simple', coalesce(content_pretokenized, ''))) STORED`) backed by a GIN index, scored at query time with `ts_rank_cd` against a `websearch_to_tsquery('simple', ...)`. A shared `retrieval/tokenize.py::tokenize()` (regex tokenizer, snake_case/camelCase splitting, small stopword list) is used both at ingestion time to populate `content_pretokenized` and at query time in `FullTextRetriever` before building the tsquery, so index-side and query-side tokenization stay identical by construction rather than by convention. `HybridRetriever.sparse` now holds a `FullTextRetriever` instead of `BM25Retriever`; `bm25_retriever.py` and the `rank-bm25` dependency are removed.

### Alternatives Considered

- Keeping in-memory BM25 was rejected per D-008's own recorded consequence — it doesn't scale and requires a rebuild step.
- Using Postgres's `english` text-search config directly on raw `content` (skipping the custom tokenizer and `content_pretokenized` column entirely) was rejected in favor of `simple` + a custom tokenizer, so code identifiers keep exact matchability instead of being run through English stemming.

### Accepted Tradeoffs

- `content_pretokenized` is a second stored copy of tokenized text per chunk (on top of `content` and the embedding) — extra storage, and every ingestion path must populate it or `content_tsv` silently generates from an empty string for those rows (the column is nullable with no ingestion-time enforcement).
- GIN index adds insert overhead per chunk row, traded against removing the BM25 in-memory rebuild cost.
- `FULLTEXT_MIN_SCORE` (default `0.0`) and `FULLTEXT_TOP_K` (default `20`) are new tunable knobs introduced by this retriever, currently unevaluated defaults — same caution as D-002/D-019 applies before changing them.

### Consequences

- `flow.md` section 5 (RAG path sequence diagram) referenced `BM25Retriever` by name; must be updated to `FullTextRetriever` + GIN-index lookup instead of in-memory corpus scoring.
- Any new ingestion path added later must populate `content_pretokenized`, not just `content`, or that path's chunks are invisible to sparse retrieval.
- Phase 3.5 moves from "external active work, absent from the implemented phase ledger" (per the prior `flow.md` Active Change entry) to implemented and verified as of this entry.

## D-019: Calibrate `RERANK_SCORE_CUTOFF` with `LLMContextPrecisionWithoutReference`/`LLMContextRecall` sweep

- Date: 2026-08-19
- Status: Accepted — keep `RERANK_SCORE_CUTOFF` at its existing default, `0.0`. No code change.
- Phase: Phase 3 follow-up (fulfills the evaluation requirement D-002 and D-017's addendum both deferred to)
- Scope: `backend/evals/ragas_runner.py` (sweep tooling, kept); `backend/retrieval/reranker.py` (`RERANK_SCORE_CUTOFF` — confirmed unchanged, not modified)
- Evidence: `experiments/ragas_run20260819_081122.json` (cutoff 0.0), `experiments/ragas_run20260819_085247.json` (cutoff 1.5), `experiments/ragas_run20260819_093139.json` (cutoff 3.0); plus a standalone zero-doc-count diagnostic run against all 5 planned cutoffs (0.0/1.5/3.0/4.5/6.0) using the same 50 held-out questions, not saved as a file (ad hoc script run in this session)
- Rationale confidence: Verified

### Context (continued)

The first 3 sweep points showed a monotonic decline in both `LLMContextPrecisionWithoutReference` (0.608 → 0.530 → 0.406) and `LLMContextRecall` (0.265 → 0.227 → 0.167) as the cutoff rose from 0.0 to 3.0 — opposite of the naive expectation that a higher cutoff trades recall for precision. Before concluding "lower cutoff is better" from that trend alone, ran a fast, judge-free diagnostic (retrieval only, no RAGAS, no LLM calls) counting how many of the 50 questions returned zero documents at each of the 5 originally-planned cutoffs:

| Cutoff | Zero-doc questions | Avg docs/question |
| --- | --- | --- |
| 0.0 | 9/50 (18%) | 2.08 |
| 1.5 | 14/50 (28%) | 1.58 |
| 3.0 | 24/50 (48%) | 0.94 |
| 4.5 | 40/50 (80%) | 0.38 |
| 6.0 | 47/50 (94%) | 0.10 |

This confirms the decline is not (or not only) the cutoff selectively rejecting worse documents — it is deleting retrieval outright for a rapidly growing share of queries. By 4.5/6.0, 80-94% of questions get no context at all, which floors `LLMContextPrecisionWithoutReference` for those rows regardless of whether the few surviving documents are good matches. Running the remaining 2 sweep points (4.5, 6.0) through the full RAGAS metrics was judged not worth the cost given this: the zero-doc-count data alone is already conclusive about why those points would score even lower, and running them would not distinguish "cutoff is too aggressive" from "cutoff is deleting retrieval," since both predict the same downward trend.

### Decision

Do not set a global `RERANK_SCORE_CUTOFF` above `0.0`. The cross-encoder score is an uncalibrated raw logit whose useful range varies by query (0.13-7.67 observed across different queries earlier in this session) — a single fixed absolute threshold in the 1.5-6.0 range is structurally the wrong mechanism, because for many queries even the single best candidate does not clear it. `RERANK_SCORE_CUTOFF` stays at its existing code default; no file changes.

### Alternatives Considered

- Per-document/batched LLM relevance classifiers at request time — rejected, see D-017 addendum.
- Running the full 4.5/6.0 sweep points anyway for completeness — rejected once the zero-doc-count diagnostic made the outcome predictable and the cause understood; would have spent real API/compute cost confirming a mechanism already verified more cheaply.
- Picking an intermediate fixed cutoff (e.g. somewhere between 0.0 and 1.5) — not tested, but the same structural problem (fixed absolute threshold against a per-query-variable score scale) applies at any positive value; not pursued without evidence it would behave differently from the already-observed decline between 0.0 and 1.5.

### Accepted Tradeoffs

- `RERANK_SCORE_CUTOFF=0.0` means genuinely irrelevant documents (like the D-017 `LinkedList`-for-`List` case) still pass through the reranker when they are the least-bad option in the fused candidate set — this decision does not fix that failure mode, it only confirms that a naive fixed-cutoff fix would make retrieval worse overall, not better. D-017's guardrail-prompt line remains the only (empirically insufficient, per its addendum) mitigation in place for that specific case.
- A relative/percentile-based or always-keep-top-1 threshold scheme, which would not have this query-scale problem, was identified as the structurally correct fix but not built — new scope beyond this investigation.

### Consequences

- The real fix for structurally-mismatched-but-highest-scoring documents (D-017's original problem) remains open. Any future attempt must use a per-query-relative signal (percentile, top-1 floor, z-score against that query's own candidate distribution), not a fixed absolute cutoff — this D-019 evidence rules out the fixed-cutoff approach specifically, it does not solve the underlying problem.
- `flow.md` Active Change must record the sweep as concluded (not paused), with this reasoning, so a future session does not re-run the remaining 2 points expecting new information from them.

### Addendum (2026-08-19): the proposed per-query-relative signal was tested and also ruled out

Tested the "per-query-relative signal" idea named above as the structurally correct fix, before building it. Two candidate signals: absolute top-1 dense cosine similarity, and the gap between top-1 and top-2 similarity. Initial spot-check on 4 hand-picked queries looked promising (good-match queries scored ~0.80 top-1 similarity, no-match queries ~0.69-0.72). That did not hold up at real sample size.

Ran both signals against the same 50 held-out questions, with ground truth from a single `judge_llm` call per question (one document at a time, offline, the same mechanism proven reliable earlier in this session):

| | top1_sim | gap(1,2) |
| --- | --- | --- |
| relevant (n=16) | mean 0.6911, range [0.576, 0.790] | mean 0.0210, range [0.002, 0.043] |
| not-relevant (n=34) | mean 0.6821, range [0.592, 0.778] | mean 0.0173, range [0.000, 0.076] |

Both distributions almost completely overlap; the not-relevant range is nearly a superset of the relevant range for both signals. A full threshold sweep on `top1_sim` found a best case of 70% accuracy, achieved only by setting the bar so high it predicts "relevant" for almost nothing (recall 0.062, 1 of 16 true matches caught) — not a usable signal, and barely better than the 68% accuracy of just always predicting "not relevant."

Conclusion: neither absolute dense similarity nor the score gap carries a usable relevance signal at real scale, for this embedding model on this corpus. The 4-example result was a sampling artifact, not a real effect. The only mechanism in this entire investigation that has actually tested reliable is the single-document `judge_llm` classification call used to generate this addendum's own ground truth — proven 25/25 in earlier isolated tests, and specifically reliable at small N (≤3, matching this system's live `RETRIEVAL_TOP_K`) when run one document at a time, in parallel, not batched. That was shelved earlier over concern about cost at `RETRIEVAL_TOP_K=10` (the `.env.example` value); at the actual live default of 3, three parallel calls cost about 0.6-0.8s. Left unbuilt for now, at the user's direction — real cost, real latency, but it is the one mechanism with actual evidence behind it, unlike every free/zero-cost alternative tried in this investigation (prompt guardrail, fixed absolute cutoff, dense similarity, dense similarity gap), all of which were tested and failed.

## D-020: Adopt real BM25 (`pg_search`) over Postgres tsvector for sparse retrieval

- Date: 2026-09-16
- Status: Accepted
- Phase: Phase 3.6
- Scope: `backend/db/schema.sql` (bm25 index, shipped), `backend/retrieval/bm25_retriever.py`
  (shipped), `backend/chain/rag_chain.py` (`SPARSE_RETRIEVER` switch, shipped). Remaining
  (Commit 5): flip the default to `bm25`, pin `docker-compose.yml` to a `paradedb/paradedb` pg18
  tag, defer tsvector/GIN/tokenizer deletion (G-9) one eval cycle past adoption.
- Evidence: `experiments/sparse_diagnostic_20260904_190816.json` (Step 1),
  `experiments/ragas_run20260916_163231.json` (fulltext, Step 2),
  `experiments/ragas_run20260916_173307.json` (bm25, Step 2)
- Rationale confidence: Verified

### Context

D-018 replaced in-process BM25 with Postgres tsvector to fix the per-worker rebuild cost, but
tsvector's `websearch_to_tsquery`/`@@` matching is an AND-gate: a row must satisfy the whole
boolean condition to enter the result set at all, before any score is computed. Phase 3.6 set out
to measure whether that gate was costing real recall, and if so, replace it with real BM25 scoring
(via the ParadeDB `pg_search` extension) while keeping the "no per-process index" property
tsvector introduced — both retrievers were kept live throughout via a `SPARSE_RETRIEVER` env-var
switch specifically so this decision could be made on evidence.

A decision rule was fixed before running Step 2: if bm25's zero-doc rate is materially better than
tsvector's (already established in Step 1) and its RAGAS context recall is no worse, adopt bm25 as
the default sparse retriever.

### Decision

Adopt bm25 (`pg_search`) as the sparse retriever. Both gate conditions are satisfied, and by a
wide margin on the primary one:

**Step 1, judge-free diagnostic** (sparse retriever isolated, no dense fusion, no rerank, same 50
held-out questions as D-019):

| Metric | tsvector | bm25 |
| --- | --- | --- |
| Zero-doc rate | 84% (42/50) | 10% (5/50) |
| Avg docs/question | 0.48 | 13.40 |
| Sparse/dense overlap | 0.25 | 0.25 |
| p50 / p95 latency | 21.2ms / 35.7ms | 32.3ms / 44.7ms |

**Step 2, RAGAS precision/recall through the full hybrid pipeline** (dense + sparse, fused,
reranked; same 50 questions; judge repointed at `cc/claude-sonnet-5`, the same model
`main_llm`/`utility_llm` use, after two Mistral-tier 403s and one unreliable `openrouter/free` run
— see findings.md G-8 for that path):

| Metric | tsvector | bm25 | Δ |
| --- | --- | --- | --- |
| `context_recall` | 0.056 | 0.085 | +52% relative |
| `llm_context_precision_without_reference` | 0.347 | 0.412 | +19% relative |

Recall isn't merely "no worse" — it's higher, and precision improved alongside it. Latency
difference (11ms at p50 in Step 1's isolated measurement) is immaterial at either arm's absolute
scale.

### Alternatives Considered

Carried forward from findings.md's alternatives-considered section, assessed before Step 1/2 ran:

- `bm25s` with a memory-mapped index file — rejected, reintroduces an artifact needing
  rebuild/sync with `chunks`, the exact class of problem D-018 removed.
- `gunicorn --preload` — band-aid, doesn't remove the underlying rebuild-per-worker cost
  long-term (copy-on-write pages un-share over time).
- Hand-written BM25 in SQL over `content_tsv` + a `term_df` stats table — more work than an
  extension that already does the math correctly, and the stats table needs its own refresh logic.
- A separate search service (OpenSearch/Meilisearch/Typesense) — best-in-class BM25, but a second
  datastore, a second write path, and a sync problem for one leg of a two-leg hybrid retriever.
  Revisit only if corpus scale or feature needs (log analytics, complex multi-index search) outgrow
  what Postgres/`pg_search` comfortably handles — not the case at ~133k rows / ~2GB.
- Staying on tsvector — the null hypothesis this decision rule was built to test against. Rejected:
  both conditions in the decision rule favor bm25.

### Accepted Tradeoffs

- `pg_search` is AGPL-3.0 licensed. Assessed as low-risk for this project (open-source, non-SaaS,
  extension used unmodified, no redistribution as a closed product).
- BM25 index is ~1.8x the size of the GIN index it replaces (187MB vs 104MB on the live table) —
  both stay live through the deferred-deletion window (G-9), so this is temporary double storage,
  not a permanent cost.
- Absolute RAGAS numbers (recall 0.085, precision 0.412) are still low in absolute terms even for
  the winning arm — this decision does not claim retrieval quality is now good, only that bm25 is
  better than tsvector on the same pipeline. The low absolute floor is a separate, already-tracked
  concern (chunk size, corpus coverage, rerank cutoff — D-019) that this phase does not attempt to
  fix.

### Consequences

- Commit 5: flip `SPARSE_RETRIEVER` default to `bm25`, pin `docker-compose.yml` to a
  `paradedb/paradedb` pg18 tag (closes G-6), update `flow.md` section 5.
- `BM25_MIN_SCORE` (currently a placeholder `0.0` in `bm25_retriever.py`) needs deriving from the
  real BM25 score distribution before or during Commit 5.
- G-9's tsvector/GIN/`tokenize.py` deletion happens only after one full eval cycle past adoption,
  not in the adopting commit — the fulltext path stays as the rollback until then.

## D-021: Phase 3.2 — listable, resumable chat history

- Date: 2026-08-19
- Status: Superseded by D-047 on 2026-12-30.
- Phase: Phase 3.2 (README Roadmap: "Conversation history — listable, resumable past sessions", previously "Not started")
- Scope (proposed): `frontend/components/ui/chat-container.tsx`, `backend/main.py` (`GET /sessions/{id}` fix, new `GET /sessions`), `backend/memory/short_term.py`, `backend/memory/manager.py`
- Evidence: Direct inspection of `short_term.py`, `manager.py`, `long_term.py`, `main.py`, `chat-container.tsx` in this session
- Rationale confidence: Verified for the gaps found; the proposed direction is not yet accepted

### Context

Five gaps found, verified by reading the code, not assumed: (1) `chat-container.tsx` generates a fresh `crypto.randomUUID()` on every mount with no persistence, so no handle to a past session survives a page reload; (2) Redis has no index of which `session:{id}:turns` keys exist, only the keys themselves; (3) `ShortTermMemory._meta_key` is written nowhere despite being defined and cleaned up on delete, dead code, likely an abandoned start at per-session metadata; (4) `GET /sessions/{session_id}` calls `memory_manager.stm.load()` with no arguments against a method requiring `session_id`, throws on every call; (5) archival to Postgres `memory_summaries` only happens via an explicit `DELETE /sessions/{id}` call on a session with 5+ turns — Redis TTL expiry (24h) fires no hook, so an idle short session is simply lost, and `LongTermMemory` has no plain chronological list query, only semantic search.

The user has explicitly deferred auth (Phase 6) until after this phase. Without auth, a server-side "list all sessions" endpoint would mix every visitor's conversations together — not a detail, a correctness problem for any multi-user deployment.

### Decision (proposed, not yet accepted)

Persist `session_id` client-side (`localStorage`) so a reload reconnects to the same active session. Track the list of session IDs a given browser created client-side, not server-side, given no auth exists yet — the server remains stateless about "whose" sessions these are; the browser is the only source of "which sessions belong to me." Fix `GET /sessions/{id}`. Add a real per-session index in Redis (not `SCAN`) so metadata (first-message title, created/last-active timestamps) can be attached and read back cheaply per ID the client already has.

### Alternatives Considered (so far)

- Server-side "list all sessions" endpoint — rejected without auth; no way to scope it to one user, would leak every session to every visitor.
- Redis `SCAN` over `session:*:turns` instead of a proper index — deferred pending the mental-model discussion; works but is the kind of thing that gets expensive as session count grows and doesn't naturally carry metadata like title/timestamp.

### Consequences (so far)

- This decision remains Proposed until the comprehension gate (mental model, diagram, quiz, readiness confirmation) runs and the user confirms the direction, per AGENTS.md — phase work is always substantial.
- `flow.md` Active Change must track this as the open phase until implementation starts or the direction changes.

### Update (2026-12-28)

A fresh read of the code changes the gaps above.

- Gap 4 is fixed: `GET /sessions/{session_id}` now passes the session ID to `stm.load`.
- Gaps 1, 2, 3 and 5 remain. The chat window still makes a new session ID on every load, `_meta_key` is still written nowhere, and a session that expires in Redis is still lost.
- New finding: `LongTermMemory` search in `backend/memory/long_term.py` ranks the summaries of every session with no owner filter. With more than one user, one person's archived conversations can be recalled into another person's answer.
- The sidebar, user menu and profile page still read `frontend/lib/mock.ts`.

The client-only session list proposed above was a workaround for the missing auth. If auth (Phase 6) comes first, the session list can be scoped to a user on the server, and the workaround is not needed. The direction stays Proposed until the user picks the order.

## D-022: Frontend visual overhaul with dummy-data scaffolding for unbuilt features

- Date: 2026-08-21
- Status: Accepted (frontend-only scope)
- Phase: No phase — presentation-layer work requested directly by the user ("make it look like Linear, minimal but sophisticated", then "tweak the ui with the features that are yet to be built using dummy data")
- Scope (implemented): `frontend/app/globals.css`, `frontend/app/layout.tsx`, `frontend/app/icon.svg` (new), `frontend/app/auth/page.tsx` (new), `frontend/app/profile/page.tsx` (new), `frontend/components/ui/chat-container.tsx`, `frontend/components/ui/theme-toggle.tsx` (new), `frontend/components/ui/warning-banner.tsx` (new), `frontend/components/ui/citations.tsx` (new), `frontend/components/ui/user-menu.tsx` (new), `frontend/components/ui/app-sidebar.tsx` (new), `frontend/components/ui/app-shell.tsx` (new), `frontend/lib/mock.ts` (new)
- Evidence: `npm run lint` clean, `npm run build` clean (routes `/`, `/auth`, `/profile`, `/icon.svg`)
- Rationale confidence: High for visual choices (user-approved direction); Medium overall because half the surface is intentionally non-functional

### Context

The existing UI was a single `chat-container.tsx`: Inter body font, neutral gray shadcn palette with no reachable dark mode, no sidebar, no citations display, no stop/copy/regenerate, error text rendered inline with a ⚠️ emoji, `h-screen`. The user asked for a Linear-like restyle and then for visible scaffolding of features that do not exist server-side.

### Decision

1. **Design system**: near-black neutral dark mode (`oklch 0.168 0.008 260`) and warm off-white light mode, single terracotta accent promoted to `--primary` so all shadcn components inherit it; Geist Sans replaces Inter as `--font-sans` (Inter import removed); hairline borders over shadows; `tabular-nums` globally.
2. **Theme ownership**: `.dark` class toggled by an inline pre-hydration script in `layout.tsx` reading `localStorage("synaptic-theme")`, falling back to `prefers-color-scheme`. ThemeToggle and the profile Appearance cards share `applyTheme/readThemeMode/writeThemeMode` exported from `theme-toggle.tsx`.
3. **Streaming UX**: `AbortController` per request powers a Stop button; textarea stays enabled mid-stream; typing-dots indicator until first token; auto-scroll only when already within 96px of bottom (`nearBottomRef`, `auto` behavior while streaming, `smooth` otherwise).
4. **Dummy-data features** (`lib/mock.ts` is the single source): sidebar conversation history grouped Today/Yesterday/Previous 7 days (display + sample-load only, no persistence — deliberately NOT the D-021 mechanism); citation chips attached to completed answers via deterministic `mockCitations(seed)`; amber guardrail warning banner keyed on the backend's literal `[Response retracted` marker (also demonstrated by the "Prompt injection test" sample conversation); `/auth` page with client-side validation only; `/profile` page where theme/model/HyDE controls persist to localStorage only.
5. **Next 16 lint compliance**: two scoped `eslint-disable react-hooks/set-state-in-effect` comments mark intentional mount-time reads of externally-owned state (theme class, localStorage). Chosen over `useSyncExternalStore` rearchitecture to keep the diff small.

### Alternatives Considered

- Emitting real citations from `backend/main.py` (one extra SSE chunk before `[DONE]`) — rejected for now: it changes the API contract, which per AGENTS.md requires the comprehension gate; flagged to the user as follow-up.
- Making the sidebar functional against real sessions — rejected: that is exactly D-021's proposed scope, whose gate is still OPEN; building it here would have bypassed the process and duplicated planned work.
- Keeping Inter / adding a second accent color — rejected: Inter was the generic-AI tell identified in the audit; one accent only (terracotta).

### Consequences

- Citations, warnings-on-flag, auth, profile persistence, and history are **presentation-only**. No backend code changed; the SSE stream still carries content deltas exclusively.
- `chat-container.tsx` sits inside D-021's open gate territory; this change edited it for visual/UX scope only. D-021 remains Proposed, its briefing/quiz never ran, and nothing here implements or prejudges it.

### D-022 Addendum (2026-08-21): Design-skill polish pass

Second pass after user feedback that the UI "still looks vague", run against the design skills (`design-taste-frontend`, `gpt-taste`, `emil-design-eng`, `high-end-visual-design`). Diagnosis: washed mid-gray hierarchy, flat surfaces with no depth, timid display type, no entry motion. Changes: foreground/border contrast deepened in both modes; `--highlight` inner-top-highlight token applied to cards/composer/prompts (machined, double-bezel feel); terracotta-tinted focus glow on the composer; `--ease-out-expo`/`--ease-out-quart` easing tokens; `rise-in` keyframe (transform+opacity only, `prefers-reduced-motion` guarded) on messages, prompts (staggered 55ms), and auth header; hero-glow radial behind empty state and auth logo; button press feedback changed from `translate-y-px` to `scale(0.97)` with exact-property transition; sidebar active item gets a 2px primary edge bar; dropdown now animates closed as well as open with Radix transform-origin. Lucide kept despite skill preference — project already depends on it and mid-project icon swaps are churn. Lint + build clean.

## D-023: Apply dark-hairline dev-ui theme to dark mode

- Date: 2026-08-21
- Status: Accepted (dark mode scope; light mode intentionally untouched)
- Scope: `frontend/app/globals.css`, `frontend/components/ui/{chat-container,app-sidebar,user-menu,button,citations}.tsx`, `frontend/app/auth/page.tsx`, `frontend/app/profile/page.tsx`
- Evidence: user-provided `.agents/skills/Dark-ui` skill ("dark hairline devui" — near-black tokens, hairline borders instead of shadows, monospace meta tier, 6–8px radii, single restrained accent); lint + build clean; changes staged, not committed

### Decision

1. **Tokens**: dark background dropped to `oklch(0.148)` (≈#0b0c0e), card surfaces a minimal step up (`0.162`), borders at 10% white, muted text neutralized to `0.63` (the skill's ~55% gray). User bubble is translucent white/4%.
2. **Zero elevation**: every shadow removed in dark mode — inset highlights from D-022's polish pass, dropdown shadow-lg, composer focus glow. Structure now comes exclusively from hairline borders; composer focus = emphasis border only.
3. **Type tiers**: meta tier moved to Geist Mono (sidebar group labels, plan/email, kbd hints, "Responding…", disclaimer, thinking-panel label, citation chips, terms microcopy) at 10–11px; body/UI tier stays Geist Sans. Display tier: chose the skill's **utility/no-display option** — headings stay grotesk because the content (answers, code, sources) carries the visual interest, and it preserves continuity with the Linear direction.
4. **Radius discipline**: token radius everywhere (buttons `rounded-md`, cards/bubbles/composer/dropdowns `rounded-lg`); full-round kept only for true circles (send/stop icon buttons).
5. **Accent discipline**: terracotta now only on the send CTA, brand mark, and the sidebar active-conversation status dot. Links demoted to muted-with-underline; citation indices, selection color, and focus rings neutralized.
6. **Patterns applied (3 of the library)**: fade divider (auth "or" rule via `.fade-divider-x`), status dot (active conversation), mono meta badges (plan badge).

### Tradeoffs

- Light mode keeps the warm-paper look and pre-D-023 accents; the two modes are now visually distinct systems sharing one component tree. If light mode should also go hairline-neutral, that's an explicit follow-up.
- The hero-glow ambient effect from D-022 was removed entirely rather than grayscaled — the skill treats decorative accent spread as a violation of its restraint rules.

### Consequences

- `--highlight` token deleted; any future shadow-based treatment must justify itself against this decision first.

## D-024: Reconcile the audit into existing phases before further feature expansion

- Date: 2026-10-23.
- Status: Accepted for the requested documentation update; all software changes and numerical release targets remain Proposed pending review and implementation gates.
- Scope: the HTML audit, `docs/production-readiness-roadmap.md`, all existing phase README plans, relevant historical plan execution notices, and this file plus `flow.md`.
- Code evidence: the working tree at `bec1de9` and isolated session/DSN tests.
- Data evidence: read-only corpus inspection and historical experiment and trace files.
- Interface evidence: frontend browser inspection and passing frontend lint/type tests.
- Open test failures: 14 backend lint findings.

### Context

The user is learning AI engineering through a full stack application that should reproduce production concerns around retrieval quality, evaluations, observability and inference.
The audit found that the stack is coherent but quality measurement and product truth are not yet reliable.
Live UI citations use mock data.
The main benchmark does not establish corpus answerability.
Whole-document chunks frequently hide accepted answers from the 512-token reranker.
Graph branches use different retrieval preparation rules.
Deployment configuration, identity isolation, durable history, output handling and regression protection also need concrete follow-through.
The user explicitly requested adding a production roadmap to the HTML and strengthening the existing phase plans, without implementing application changes yet.

### Documentation decision

Keep the existing phase structure and stack.
Use phases as ownership areas, with dependency-driven vertical slices rather than waiting for numerical phase order.
Begin deterministic regression checks and valid benchmark work alongside the first correctness fixes.
The canonical roadmap assigns packages A-I to existing phase owners with target files, interface contracts, failure cases, proposed tests and exit evidence.
All new plan tasks remain unchecked and proposed.
Keep the existing image-enabled public release scope unless the user changes it; allow restricted text-only staging earlier for operations practice.

### Alternatives considered

- Adding more agents, a replacement database or a larger model before valid measurement was rejected as the primary next investment.
- Replacing every historical phase document with a new phase hierarchy was rejected because it would discard useful learning history and duplicate ownership.
- Treating an arbitrary anonymous client_id as ownership proof was rejected; verified possession or a separately authorized local migration is required.
- Presenting historical aggregate RAGAS scores as a fresh production-readiness score was rejected.

### Accepted documentation tradeoffs

The master roadmap centralizes cross-phase contracts; individual phase plans contain their local tasks and link to it rather than duplicating every contract.
Historical phase narratives remain explicitly labeled as historical where their implementation snapshots have drifted.
Proposed numerical release thresholds are starting points for review, not existing capability or universal standards.
Provider/hardware selection, measured latency objectives and final product release scope remain implementation-time choices.

### Current-code reconciliation

D-016 describes an accepted shared condensation implementation, but `retrieval/query_condensation.py` is absent and current `orchestrator_node` retrieves the raw query.
Treat this as a working-tree discrepancy requiring regression-protected reconciliation, not proof that the described fix is currently present.
D-020's historical floor was zero; the inspected local BM25_MIN_SCORE is 20, and current reports omit that effective setting.
D-022 authorized dummy presentation data; attaching dummy citations to live answers must now be addressed explicitly in the first truthful-product slice.
These observations preserve the history while correcting claims about current behavior.

### Consequences and next gate

No application code, schema, deployment, dependency or dataset changes were made by the audit/plan update.
Do not mark any new task or phase implemented based on this entry.
Before the selected substantial slice, explain execution ownership/state/failures, show its diagram, complete the user's quiz and obtain explicit readiness confirmation.
Then establish a failing regression where a valid seam exists and implement one vertical slice.
The user should review `decisions.md` and `flow.md` together with the production roadmap before implementation begins.

## D-025: Use ASD-STE100 as the writing target

- Date: 2026-10-23.
- Status: Accepted for the requested language revision.
- Scope: the audit report, current roadmap, active phase-plan additions, and current record updates.
- Main reference: `docs/ste100-writing-profile.md`.

### User request

The user requested ASD-STE100 for all outputs.
Apply this writing target to later responses in the conversation.
Keep the existing HTML and Markdown file formats.

### Revision rules

Use short descriptions and one instruction in each sentence.
Use the active voice when the responsible system or person is known.
Keep project terms consistent with the profile glossary.
Preserve code names, paths, commands, measured values, and technical requirements.
Preserve historical source text and code examples.

### Verification limits

The public ASD guidance defines writing rules and controlled vocabulary.
The complete approved dictionary was not available for a full vocabulary review.
Do not claim verified compliance with the complete standard.
Sentence-length and layout tests support the editorial review but cannot replace the dictionary review.

### Consequences

The revision changes documentation only.
It does not implement or approve the proposed software changes.
Review the two living records before the next implementation task.

## D-026: Review one learning lesson before creating the full library

- Date: 2026-10-23.
- Status: Sample created; user review pending.
- Scope: Educational HTML files and their local presentation assets.

The user requested detailed lessons for the core project concepts.
Each lesson should connect explanations, diagrams, exercises, and interview practice to Synaptic.
The user requested Application Foundations as the first sample.
Do not create the remaining lessons before the user approves this sample.

The library index is `.lavish/learning/index.html`.
The sample is `.lavish/learning/01-application-foundations.html`.
The design follows the existing Synaptic colors and interface styles.
Teaching examples remain separate from observed project behavior and proposed fixes.
Interactive timing charts use stated assumptions rather than measured application performance.
The optional code viewer loads a remote presentation library after an explicit click.
The core lesson text, diagrams, and exercises use local files.

Use the D-025 writing target and its stated dictionary-review limitation.
This sample changes no application implementation, dataset, dependency, or deployment setting.
It does not complete an implementation phase.

## D-027: Create the requested vector-search lesson before expanding the library

- Status: Lesson 07 created at the user's request.
- Scope: Educational HTML, local teaching models, a downloadable SQL exercise, and the library index.

The user found the initial foundations sample insufficiently useful.
The user requested lesson 07 on PostgreSQL, vector storage, and HNSW.
This request authorizes that lesson independently of the earlier sample approval boundary.
It does not authorize automatic creation of every remaining lesson.

Use examples beyond Synaptic when they explain the mechanism more clearly.
The lesson includes hypothetical product search, support portals, image search, and developer documentation.
Label assumed scale and teaching calculations separately from measured production behavior.

The new lesson is `.lavish/learning/07-postgresql-vector-storage-hnsw.html`.
Its experiments cover distance measures, bounded graph search, filtered candidate loss, and vector-value storage.
The graph is hand-authored and uses L2 distance.
It demonstrates one search phase rather than a complete HNSW implementation.
The lesson distinguishes index recall, relevance recall, and answer quality.

Verification checked model outcomes, mathematical identities, filter results, storage arithmetic, JavaScript syntax, local links, control identities, and sentence lengths.
The SQL exercise was not executed against a database.
No browser tab was opened for this lesson.
The user requires explicit permission before any future automatic browser opening.
The D-025 writing target and its dictionary-review limitation remain applicable.

No application code, installed dependency, dataset, index, or runtime setting changed.

## D-028: Expand the approved learning format through delegated authors

- Date: 2026-10-24.
- Status: Educational lessons 02, 03, 04, and 05 created and verified.
- Scope: The educational library and its continuation instructions.

The user approved lesson 07 as a useful reference.
The user explicitly requested sub-agents for the next four lessons.
The user also requested a portable writing reference for another AI agent.
This request supersedes the earlier approval boundary for these four lessons only.
Lesson numbers refer to the learning curriculum, not implementation phase completion.

Assign each author one lesson and its own assets.
The integrating agent owns the shared assets, index, and engineering records.
This ownership prevents concurrent changes to shared files.

The continuation reference is `.lavish/learning/AUTHORING-GUIDE.md`.
It records structure, examples, diagrams, experiments, language limits, sources, verification, and file ownership.
The reusable assignment prompt is `.lavish/learning/LESSON-PROMPT.md`.
It accepts a lesson topic or phase document and defines the expected files, learning content, and checks.
Keep explanatory examples broader than the Synaptic repository.
Keep hypothetical product scale separate from measured results.
Preserve the user's restriction against automatic browser opening.

The work changes no application implementation, deployment, installed dependency, or dataset.
Record verification outcomes before marking the educational work complete.

### Completion evidence

The library index links all four requested lessons and the two continuation files.
The lessons contain fourteen SVG figures and thirteen local experiments in total.
Worked interview answers cover mechanisms, failures, measurement, and design tradeoffs.
Each lesson includes a portable Node check file in the learning folder's `labs/` directory.

Author checks and integration checks passed for calculation invariants, important failures, JavaScript syntax, local links, anchors, IDs, and sentence lengths.
DOM checks use local mocks rather than a browser.
No browser tab, live inference request, or database exercise was opened or executed.
Visual rendering and complete approved-dictionary compliance remain unverified.
This completion describes educational files, not implemented application phases.

## D-029: Add context and evaluation lessons

- Date: 2026-10-24.
- Status: Educational files completed and checked.
- Scope: Educational HTML, local experiments, portable checks, and library navigation.

The user requested lessons 10 and 11 in the approved learning format.
Separate authors own the context lesson and the evaluation lesson.
The integrating agent owns shared navigation, continuation instructions, and engineering records.

Lesson 10 explains prompt context, evidence selection, citations, answerability, and trust boundaries.
Lesson 11 explains measurement design, retrieval metrics, answer assessment, uncertainty, and reproducible evaluation.
Both lessons must distinguish calculated teaching results from observed application behavior.
Examples can come from other hypothetical products and larger systems.

The user restriction against automatic browser opening remains active.
No live model or database operation is part of the lesson-writing scope.
The writing target and dictionary-review limitation remain unchanged.
No application implementation or production-readiness phase is completed by this work.

Both lessons now include local experiments, diagrams, worked examples, interview answers, and exercises.
The library index links to both lessons.
The authoring guide includes their portable check commands.
Node checks cover teaching arithmetic, invalid inputs, model invariants, and DOM simulation.
Static checks cover local links, fragment targets, control labels, and duplicate identifiers.
No browser review or live service check was performed.
Full ASD-STE100 approved-dictionary compliance remains unverified.

## D-030: Complete the deferred learning topics

- Date: 2026-10-24.
- Status: Educational additions completed and checked.
- Scope: Existing lessons 13, 14, and 15, their local teaching assets, checks, and library navigation.

The user requested completion of the topics listed as pending in these lessons.
Lesson 13 now covers event streams, cancellation, and accessibility.
Lesson 14 now covers deadlines, retries, and moderation.
Lesson 15 now covers traces, metrics, and load testing.
The existing lesson design and the approved simple-explanation guide remain the references.
Separate authors own each lesson and its numbered assets.
The integrating agent owns shared navigation, authoring instructions, and engineering records.
Local simulations must distinguish teaching assumptions from live application results.
No application feature, deployment, provider call, or production phase is implemented by these additions.
Browser tabs remain closed under the user's standing instruction.

The additions include eight local experiments and new portable Node checks.
The original Python labs and the new Node checks passed.
Static checks covered local references, fragments, identifiers, labels, script wiring, and descriptive sentence lengths.
The index no longer marks these lessons as partial.
The authoring guide records the new check commands and completion scope.
Browser layout, screen-reader behavior, remote cancellation, live instrumentation, and real load capacity were not tested.
Full ASD-STE100 approved-dictionary compliance remains unverified.

## D-031: Remove the tsvector rollback path (G-9)

- Date: 2026-11-26.
- Status: Accepted. Merged to main on 2026-12-09. Live database columns dropped the same day.
- Phase: Phase 3.6.
- Scope: sparse retriever selection, ingestion, schema, sparse diagnostic, eval runner.

### Evidence for the precondition

D-020 required one eval cycle after adoption. Both runs below are valid with zero failed scores.
Both used 50 questions and `z-ai/glm-5.3-flash` for answers and judging, at low reasoning effort.

| Metric | bm25 | fulltext |
| --- | --- | --- |
| `context_recall` | 0.121 | 0.084 |
| Context precision | 0.505 | 0.452 |
| Questions with no context | 5 | 9 |

Reports: `experiments/ragas_run20261126_114108.json` (bm25) and
`experiments/ragas_run20261126_114718.json` (fulltext).
This is one run for each arm, with no significance test. Do not compare it with the D-020 numbers, because the judge differs.

### Decision

Delete the tsvector retriever, its tokenizer, its backfill script and the `SPARSE_RETRIEVER` switch.
Make `BM25_MIN_SCORE=20` the code default.

### Score floor correction

The environment used a floor of 20 while D-020 records stated 0.0.
The D-020 bm25 diagnostic reproduces with 20. With 0.0, the zero-document rate for bm25 alone is 0%, not 10%.
The score distribution comment in `bm25_retriever.py` was also measured with the floor active, so its minimum of 20.0 is the floor itself.
A floor of 20 is kept because the passing result used it. A floor of 0.0 has no RAGAS measurement.

### Rollback

Restore the code and schema from git, then run the restored backfill script. The `content` column keeps the source text.

### Comprehension gate

The user answered the ordering question correctly and reviewed the other answers.
The question about rollback data was missed and then taught. The follow-up question was not answered.
The user then confirmed readiness with "go".

### Finding after implementation: the floor of 20 is unsafe for short queries

With a floor of 0, six short test queries each returned 20 bm25 documents.
With a floor of 20, five of the six returned none. Their top scores were 12.5 to 19.0.
A bm25 score depends on the query, so one absolute floor does not suit all queries.
The RAGAS questions are Stack Overflow titles, so the passing result does not show this effect on short input.

Proposed, not accepted: return the code default to 0.0 and run one bm25 eval at that floor.

### Verification

All backend modules import. One live query returned documents through the hybrid path.
The migration script and the fresh schema are not tested, because the database user cannot create a test database.
Ingestion was not run.
A custom-format `pg_dump` was made and read end to end. It is stored outside the repository.

### Score floor decision (2026-12-09)

Accepted: the `BM25_MIN_SCORE` default is `0`.

| Floor | Context recall | Context precision | Questions with no context |
| --- | --- | --- | --- |
| 20 | 0.121 | 0.505 | 5 of 50 |
| 0 | 0.121 | 0.498 | 4 of 50 |

Both runs are valid, with 0 failed judge scores.
The pass rule was fixed before the floor 0 run: recall at least 0.10 and precision at least 0.45.
One run per setting, with no significance test.
These questions are Stack Overflow titles, so the runs do not measure answer quality on short input.

The stackoverflow loader called `load_dotenv(override=True)`, which replaced process environment variables on import.
It now calls `load_dotenv()`, so a variable set on the command line takes effect.

### Migration applied (2026-12-09)

`drop_tsvector.sql` ran on the live database.
Both columns and `idx_chunks_content_tsv` are gone, and the `chunks` row count is unchanged at 132,974.
Afterwards one hybrid query returned 20 bm25 candidates and 3 final documents.
The fresh schema on an empty database and a real ingestion run remain untested.


## D-032: Check settings once at startup in one file

- Date: 2026-12-10.
- Status: Accepted. Merged to main.
- Scope: `backend/settings.py` (new), `backend/llm.py`, `backend/ingestion/stackoverflow_loader.py`, `backend/evals/ragas_runner.py`, `docker-compose.yml`, `.env.example`, `backend/tests/test_settings.py` (new).
- Evidence: reading the backend, and a direct test of both database drivers against the compose address on 2026-12-10.
- Comprehension gate: the user skipped the quiz because this slice does not change core application behavior.

### Context

Settings are read from the environment in many files, each at import time, with no checks.
`llm.py` requires the three `EVAL_*` values at import, although only evaluations use them, so serving the app needs judge-model keys.
`docker-compose.yml` sets `CONN_STR` to `postgresql+psycopg://...`.
Both `asyncpg` (the pool in the app lifespan) and `psycopg` (retrieval and ingestion) reject that scheme, so the backend cannot start in Docker.

### Decision

Add `backend/settings.py`.
It reads the required values once, checks them, and reports every problem in a single error that never prints a password.
The database address must start with `postgresql://` or `postgres://`.
The `EVAL_*` values are optional as a group: all three set, or none.
`llm.py` builds the judge model only when asked, through `get_judge_llm()`, and an evaluation run without the keys stops with a message that lists them.
The compose address becomes `postgresql://...`.

### Alternatives considered

- The `pydantic-settings` package was rejected for this slice, because plain dataclasses need no new dependency and read clearly.
- Leaving the checks in each module was rejected, because it keeps one missing value per crash and no shared rules.

### Not in this slice

The Redis image with JSON and Search, the frontend address mismatch, locked dependency versions, and the full Compose startup test.

### Verification

The 14 backend tests pass, and `ruff check backend` is clean.
One new test reads `docker-compose.yml` and failed on the old address before the change.
With every `EVAL_*` value removed from the real `.env`, the app modules import and `settings.get_settings().judge` is empty.
Asking for the judge model then stops with a message that lists the three names.
The compose address was not started with Docker, and a real ingestion run was not done.

## D-033: Run Redis 8 so the checkpointer has JSON and Search

- Date: 2026-12-10.
- Status: Accepted. Merged to main.
- Scope: `docker-compose.yml`, `.github/workflows/ci.yml`, `backend/tests/conftest.py` (new), `backend/tests/test_redis.py` (new).
- Evidence: `AsyncRedisSaver` uses Redis Search commands (`FT.SEARCH` appears in `langgraph/checkpoint/redis/aio.py`). The developer machine runs Redis 8.4.0 with the `ReJSON` and `search` modules loaded. `docker-compose.yml` uses `redis:7-alpine`, which has neither.
- Comprehension gate: the user skipped the quiz for the earlier settings slice because it does not change core behavior. This slice is infrastructure only and follows the same waiver.

### Decision

Pin the compose image to `redis:8.4.0`, the version the developer machine already runs.
Redis 8 ships JSON and Search in the main image.
A new test starts a throwaway Redis, checks that the JSON and Search commands exist, and runs a checkpoint write and read through `AsyncRedisSaver`.
CI runs the same tests against a `redis:8.4.0` service container.

### Alternatives considered

- `redis/redis-stack-server` was rejected, because Redis 8 already includes the modules and one official image is simpler.
- Testing against the developer's running Redis was rejected, because a test must never touch real sessions.

### Not in this slice

The compose Redis command sets `--maxmemory 512mb --maxmemory-policy allkeys-lru`, which lets Redis evict any key, including checkpoints and session turns, when memory is full.
That policy is left as is and recorded here as a risk to decide on later.

### Verification

All 6 backend tests pass against a throwaway Redis 8.4.0 started by the test fixture, and `ruff check backend` is clean.
The compose image test failed on `redis:7-alpine` before the change.
The developer's running Redis was not touched.
The `redis:8.4.0` image was not started with Docker, because Docker is not available in this WSL environment.
The CI service container is the first run of these tests against that image.

## D-034: Send chat through a frontend proxy that reads the backend address

- Date: 2026-12-10.
- Status: Accepted. Merged to main.
- Scope: `frontend/app/api/chat/route.ts` (new), `frontend/components/ui/chat-container.tsx`, `docker-compose.yml`, `backend/tests/test_frontend_address.py` (new).
- Evidence: the committed `chat-container.tsx` created an OpenAI client with `baseURL: 'http://localhost:8000/v1'` in the browser. `docker-compose.yml` set `NEXT_PUBLIC_API_URL`, which no frontend code read.
- Comprehension gate: waived by the user for this infrastructure slice.

### Context

A browser cannot reach `localhost:8000` unless the backend runs on the visitor's own machine, so chat could not work in Docker or on any deployed host.
The compose variable was never read, so setting it changed nothing.

### Decision

The browser posts to `/api/chat` on the frontend itself.
That route runs on the server, reads `FASTAPI_URL` (default `http://localhost:8000`), and streams the backend reply back as plain text.
Compose sets `FASTAPI_URL: http://backend:8000`, the address of the backend service on the compose network.
Three tests check the compose value, the variable the route reads, and that the browser code no longer names `localhost:8000`.

### Alternatives considered

- A public address variable read in the browser was rejected, because it would bake the backend address into the page and expose the backend directly.

### Verification

The three tests pass, `tsc --noEmit` reports no errors, and ESLint is clean on the two changed frontend files.
The compose stack and a real chat through the proxy were not run.
The Next.js upgrade, `next.config.ts`, `package.json` and lockfile changes in the working tree are not part of this slice.


## D-035: Pin the tested dependency versions in lock files

- Date: 2026-12-10.
- Status: Accepted. Merged to main.
- Scope: `backend/requirements.txt`, `backend/requirements-dev.txt` (new), `backend/requirements.lock.txt` (new), `backend/requirements-dev.lock.txt` (new), `backend/scripts/write_lock_files.py` (new), `backend/Dockerfile`, `.github/workflows/ci.yml`, `Makefile`, `README.md`, `backend/tests/test_requirements.py` (new).
- Evidence: `requirements.txt` used open ranges such as `fastapi>=0.115.0`, so a fresh install could pick versions nobody had tested. `asyncpg` was imported in `main.py` but not declared. `pytest` was not declared at all, and `ruff` sat in the runtime file.
- Comprehension gate: waived by the user for this infrastructure slice.

### Decision

`requirements.txt` stays the list of packages Synaptic uses directly, now including `asyncpg`.
A new `requirements-dev.txt` adds `pytest`, `ruff`, `pyyaml` and `packaging`.
`write_lock_files.py` reads the installed environment where the tests pass and writes exact pins: `requirements.lock.txt` for the app and `requirements-dev.lock.txt` for the extras.
The Docker image installs the runtime pins, and CI installs the dev pins.
The GPU support packages (`nvidia-*`, `triton`) are not pinned, so a CPU-only machine does not download them. pip adds them when torch is installed from PyPI.
CI installs the CPU build of torch at the exact version in the lock file, then installs the rest.
Three tests check that every declared package has a pin that its version range allows, and that every pin is exact.

### Alternatives considered

- `pip-tools` or `uv` would resolve the pins without an installed environment, but they add a tool and may choose versions that were never run here.
- Pinning everything in `requirements.txt` was rejected, because it mixes what we use with what those packages need.

### Verification

The three new tests pass and `ruff check backend` is clean.
The pins match the environment the 23 backend tests ran in.
A clean install from the pins was not run locally. CI is the first run of that install.


## D-036: Build a retrieval benchmark whose answers are in the database

- Date: 2026-12-10.
- Status: Accepted. First slice merged to main on 2026-12-10. Labels were checked by the assistant on 2026-12-10 at the user's request, not by a person. The separate test set is not written yet.
- Scope: `backend/evals/benchmark.py` (new), `backend/evals/retrieval_runner.py` (new), `backend/tests/test_eval_contract.py` (new), `evals/` (new), and `external_id` added to the metadata of both retrievers.
- Evidence: the 1,000 existing evaluation questions are posts that ingestion deliberately skips, so a low recall score cannot separate a retrieval miss from an answer the database never held.
- Comprehension gate: the model, an interactive explainer and five questions were presented. The user did not answer the questions and asked to proceed. The gate is recorded as skipped, not passed.

### Decision

Questions are written for documents that are stored, and each is labelled with their `external_id` values, which survive re-ingestion.
Every record has `query_id`, `query`, `slice`, `answerable`, `reference_answer`, `relevant_document_ids`, `misleading_document_ids` and `checked_by`.
`checked_by` is `nobody`, `assistant` or `person`, so a model-checked label cannot pass for a human-checked one.
A runner without a model judge scores BM25, dense, the merged pool and the final documents, and saves every question before averaging.
A corpus manifest records the document count, embedding model and a hash of the stored content, and the runner stops if the database no longer matches.
The held-out posts stay out of the database and remain a separate transfer experiment.

### Tradeoffs

- Labels are slow to check by hand, so the first set is small and cannot prove small gains.
- Other stored documents can also answer a question. Labels are widened by reading the top results of all retrievers, which favours the current retrievers.
- CI has no copy of the database, so CI checks the files and the scoring on a made-up fixture only.

### First run (draft labels, 37 questions)

Of 32 answerable questions, a right post was found by BM25 for 21, by dense search for 31, in the merged pool for 31, and reached the final three for 24.
Paraphrased questions lose the most: the pool holds a right post for 9 of 10, and the final three for 3 of 10.
Identifier questions reach the final three for 10 of 10, version questions for 7 of 7, wrong-context questions for 4 of 5.
Four of 5 unanswerable questions retrieve nothing.
Of 7 right posts dropped between the pool and the final three, 5 are longer than the reranker's 512-token limit. This points to truncation but does not prove it.
No setting was tuned from these numbers.

### Label check by the assistant

The user asked the assistant to check the labels.
The assistant also wrote the questions and had seen the first results, so this is not an independent check.
Rule used: a post is relevant when its text alone lets someone answer the question correctly, including by a method other than the reference answer.
Candidates were the top five of each search, the final three, and the top results of a second search by each labelled post's title.
Many correct posts had not been marked, and one post marked as misleading (dev-033) answers the question.
Each ranked stage now also reports whether any right post was found, because several right posts make a share of right posts hard to read.

### Second run (37 questions, labels checked by the assistant)

Of 32 answerable questions, a right post was found by BM25 for 25, by dense search for 31, in the merged pool for 31, and reached the final three for 24.
The final count did not change after widening the labels.
Paraphrased questions still reach the final three for 3 of 10.
Of the 8 misses, search returned no right post for 1, the reranker scored every candidate below the cutoff for 1, and the reranker chose only wrong posts for 6.
Several dropped posts fit inside the reranker's 512-token limit, so length does not explain the losses by itself, and the earlier suggestion that it does is withdrawn.

## D-037: Compare reranker models before replacing the current one

- Date: 2026-12-10.
- Status: Comparison in progress. No application code changes in this step.
- Scope: a temporary comparison script outside the repository, run through the benchmark runner on the development questions.
- Compared: the current `cross-encoder/ms-marco-MiniLM-L-6-v2`, `cross-encoder/ms-marco-MiniLM-L-12-v2`, `Alibaba-NLP/gte-reranker-modernbert-base` and `BAAI/bge-reranker-v2-m3`.
- Method: the minimum score is switched off for every model, because each model scores on its own scale.

### Downloaded models to remove after choosing

All live under `~/.cache/huggingface/hub`, which other projects on this machine share.
Once one model is chosen, delete the folders of every other model in this list, including the current one if it is replaced.

| Model | Folder | Present before the comparison |
|---|---|---|
| `cross-encoder/ms-marco-MiniLM-L-6-v2` | `models--cross-encoder--ms-marco-MiniLM-L-6-v2` | Yes |
| `cross-encoder/ms-marco-MiniLM-L-12-v2` | `models--cross-encoder--ms-marco-MiniLM-L-12-v2` | No |
| `Alibaba-NLP/gte-reranker-modernbert-base` | `models--Alibaba-NLP--gte-reranker-modernbert-base` | No |
| `BAAI/bge-reranker-v2-m3` | `models--BAAI--bge-reranker-v2-m3` | No |

### Results on the development questions

Minimum score off. About 57 posts scored per question, on an RTX 4060 Laptop GPU.

| Model | Input limit (tokens) | Right post in final three, of 32 | Typical seconds per question |
|---|---|---|---|
| MiniLM L-6 (current) | 512 | 25 | 0.19 |
| MiniLM L-12 | 512 | 25 | 0.37 |
| GTE ModernBERT | 512 | 30 | 1.7 |
| GTE ModernBERT | 1024 | 31 | 3.4 |
| GTE ModernBERT | 8192 (full), 4 posts at a time | 31 | 23.7 |

GTE ModernBERT with a 2048 limit was stopped by a three-minute time limit on the run and has no result.
The `BAAI/bge-reranker-v2-m3` run was stopped before finishing, at the user's decision, because it is larger and slower and search leaves it nothing more to find.

### Half precision

The stored weights are full precision. Loading them at half precision on the graphics card gave:

| Model | Input limit (tokens) | Right post in final three, of 32 | Typical seconds per question |
|---|---|---|---|
| GTE ModernBERT | 512 | 30 | 0.66 |
| GTE ModernBERT | 1024 | 31 | 1.16 |

The counts match full precision, and the time is about a third.
These times apply to a graphics card only.

### More questions

- Date: 2026-12-10.
- 100 questions were added: 80 written from posts drawn at random, and 20 on subjects the database was searched for and does not cover.
- Posts without an answer, and posts whose answer does not address the question, were skipped.
- All were written before any reranker was run on them, by the assistant.
- Half were added to the development questions, to choose the input limit and the minimum score.
- Half are in `evals/queries.test.jsonl`. They are not run until the choice is final, and then once.
- A post that also answers a question is added to its labels only after a run, and only where a compared setup missed the labelled post.

### Results with the added development questions

87 development questions, of which 72 can be answered and 15 cannot.
Four posts that also answer a question were added to the labels after the runs.

| Setup | Right post in final three, first 32 | New 40 | All 72 |
|---|---|---|---|
| MiniLM L-6 | 25 | 24 | 49 |
| GTE ModernBERT, 512 | 30 | 33 | 63 |
| GTE ModernBERT, 1024 | 31 | 35 | 66 |

With the minimum score applied:

| Setup | Minimum score | Right post found, of 72 | Nothing returned, of 15 unanswerable |
|---|---|---|---|
| MiniLM L-6 (current) | 0 | 47 | 7 |
| GTE ModernBERT, 512 | 0.80 | 63 | 7 |
| GTE ModernBERT, 1024 | 0.82 | 66 | 8 |
| GTE ModernBERT, 1024 | 0.84 | 65 | 11 |

The recommended setup is GTE ModernBERT, 1024 tokens, half precision, minimum score 0.82.
The user has not yet confirmed it.
The minimum score was picked on these questions and sits in a narrow range, so the separate test questions have to confirm it.

### Choice confirmed

- Date: 2026-12-10.
- The user confirmed GTE ModernBERT with a 1024 token limit, half precision and a minimum score of 0.82.
- The application code does not use it yet.
- Deleted from the local model cache: `cross-encoder/ms-marco-MiniLM-L-12-v2` and `BAAI/bge-reranker-v2-m3`.
- Still to delete once the application no longer uses it: `cross-encoder/ms-marco-MiniLM-L-6-v2`.

### Meaning search minimum score

`RETRIEVAL_SCORE_CUTOFF=0.35` was added on 2026-05-18 with no recorded test.
On the 87 development questions the lowest similarity of any returned post is 0.472, so the value removes nothing.
It is left unchanged.

### Application change

- Date: 2026-12-10.
- `backend/retrieval/reranker.py` reads `RERANKER_MODEL`, `RERANKER_MAX_LENGTH` and `RERANK_SCORE_CUTOFF`, with defaults of GTE ModernBERT, 1024 and 0.82.
- Half precision is used only when a graphics card is available.
- `RERANKER_MODEL` is already listed in `.env.example` and the README, but the code does not read it today.
- The benchmark runner records the model and input limit with each result.
- Without a graphics card, re-ranking 59 posts took 35.2 seconds on the development laptop.
- The Docker setup keeps no model cache between container rebuilds, so the larger model is downloaded again each time.
- Comprehension gate: passed on 2026-12-10. The user answered the questions and asked to proceed.
- The input limit is capped to what the model can read, because the earlier MiniLM model fails when asked for 1024 tokens.
- Known gap, not changed: when the server is started with `make`, `.env` is loaded after the retrieval modules read their settings, so search settings written only in `.env` have no effect there. Shell variables and Docker work. The two search settings currently in `.env` equal the defaults.

### Kept-aside questions (run once)

50 questions that played no part in choosing, of which 40 can be answered and 10 cannot.
Three posts that also answer a question were added to the labels after the run, by the same rule as before.

| Setup | Right post in final three, of 40 | Nothing returned, of 10 unanswerable |
|---|---|---|
| MiniLM L-6, minimum 0 | 22 | 6 |
| GTE ModernBERT, 1024, minimum 0.82 | 36 | 5 |

Search found a right post for 38 of the 40.
The gain in finding right posts holds on new questions.
The gain on unanswerable questions seen on the development questions (8 against 7 of 15) does not hold: here the new setup is one question worse.
Rejecting unanswerable questions is therefore about the same as before, roughly half.
No setting was changed after this run.

## D-038: Show the answer first, check each part, and withdraw the whole answer on a failure

- Date: 2026-12-20.
- Status: Implemented and merged to main through PR #19 (merge commit `80c004a`).
- Phase: Phase 4
- Scope: `backend/main.py`, `backend/guardrails/output_window.py`, `backend/guardrails/classifier.py`, and `backend/tests/test_stream_outcomes.py`.
- Supersedes: the "not checked" tradeoffs in D-013.
- Rationale confidence: Verified for behavior and inferred for the cost figures.

### Context

D-013 sent every chunk before checking it.
An answer shorter than one window was never checked, and neither was the last partial window.
A leak that sat in the unchecked tail went out with no check at all.

### Decision

- Text is still sent as it is written, so the user sees the answer stream.
- Each full window of new text is checked while the answer is still being written.
- When the answer ends, the unchecked rest is checked as a final step, so every character is checked once.
- Each check also reads the 200 characters before its new text, so a leak that crosses a window edge is still seen. `GUARDRAIL_OUTPUT_OVERLAP_CHARS` sets this.
- If any check fails, or the check itself raises an error, writing stops and the whole answer is withdrawn.
- A withdrawn answer ends with the `content_filter` finish reason and no marker text.
- Static refusals from the blocked node are never sent to the checker.

### Alternatives Considered

- Hold the whole answer until it passes. Rejected because it removes streaming.
- Withdraw only the block that failed. Rejected because the earlier blocks came from the same answer, and the user chose to withdraw everything.
- Re-read the whole answer at each check. Rejected because the reading grows with the square of the length. An 8,000 character answer costs about 36,000 characters of reading that way and about 9,400 with the overlap.

### Accepted Tradeoffs

- Up to one window of text, plus whatever is written while a check runs, can reach the screen before a failure is known.
- The window stays at 1,000 characters, borrowed from a documented limit of another vendor, until real answer lengths are measured.
- A failing checker withdraws the answer, so a checker outage costs answers instead of letting them through.

### Consequences

- The window and overlap are the two numbers to tune once answer lengths are measured.
- `flow.md` shows the check order.

## D-039: Block answers that repeat the system instructions with a free check

- Date: 2026-12-20.
- Status: Implemented and merged to main through PR #19 (merge commit `80c004a`).
- Phase: Phase 4
- Scope: `backend/guardrails/leak_check.py` and `backend/guardrails/classifier.py`.
- Rationale confidence: Verified.

### Decision

- Before each model call, `check_output` compares the text with the system prompt and both guardrail prompts.
- Eight matching words in a row block the text, with case and punctuation ignored. A block from this check uses the reason `leaked_prompt`.
- The check can only add blocks. A text that passes it still goes to the model.
- The sentence "I could not find enough information in the retrieved context." is exempt, because the system prompt tells the model to say it word for word.
- The orchestrator prompt is not protected yet, because importing it into the classifier would be a circular import.

### Evidence

- The check found 0 matches on 135,000 real posts, so it does not block normal answers.

### Consequences

- A leak of the protected prompts is stopped without a model call and without waiting for a window to fill.
- Protecting the orchestrator prompt is a later item.

## D-040: Send a triage "blocked" intent to a refusal and accept only intents the graph can route

- Date: 2026-12-20.
- Status: Implemented and merged to main through PR #19 (merge commit `80c004a`).
- Phase: Phase 4
- Scope: `backend/agents/graph.py` and `backend/agents/nodes/triage.py`.
- Supersedes: the route table row in `flow.md` that sent `blocked` to the RAG agent.
- Rationale confidence: Verified.

### Decision

- `route_query` returns `blocked` for that intent, and the graph sends it to the blocked node, which writes the static refusal.
- A blocked question never reaches search or the answer model.
- The triage model output is limited to `rag`, `memory`, `multi` and `blocked`, so any other value fails when it is read instead of being routed by accident.

### Consequences

- The input check still stops most bad questions first, so this path is a second layer.
- "Withdrawn" applies only to an answer that was already started. A blocked question is stopped before any answer exists.

## D-041: Save the turn only after the answer passes, and remove the writer node

- Date: 2026-12-20.
- Status: Implemented and merged to main through PR #19 (merge commit `80c004a`).
- Phase: Phase 4
- Scope: `backend/agents/graph.py`, `backend/main.py`, and the deleted `backend/agents/nodes/writer_node.py`.
- Rationale confidence: Verified.

### Context

The writer node saved the question and answer inside the graph.
That ran before the last output check, so a withdrawn answer was already in memory and would be fed back to later questions.

### Decision

- Every path now ends the graph directly, and the writer node is deleted.
- `generate` reads the final answer from the root `on_chain_end` event of the graph.
- After all checks pass, `save_accepted_turn` appends the question and answer to short-term memory.
- A withdrawn or cancelled answer saves nothing, neither the question nor the answer.
- Static refusals are saved, as before.
- The save has a ten second limit. A failure is logged and does not break the response.

### Consequences

- A save failure used to break the request and now only loses that turn.
- Each path through the graph no longer shares one last node, so any new path must end the graph and rely on `generate` to save.

## D-042: Show a withdrawn answer as a notice instead of matching marker text

- Date: 2026-12-20.
- Status: Implemented and merged to main through PR #19 (merge commit `80c004a`). Not yet run against a live backend.
- Phase: Phase 4
- Scope: `frontend/app/api/chat/route.ts`, `frontend/components/ui/chat-container.tsx`, and `frontend/lib/mock.ts`.
- Supersedes: the `[Response retracted` marker in D-022 and D-013.
- Rationale confidence: Verified for types and lint, unverified in a browser against the backend.

### Decision

- The chat proxy turns the stream into lines of JSON: `{"token": ...}` for text and `{"withdrawn": true}` when the finish reason is `content_filter`.
- The chat window reads those lines, clears the answer text on a withdrawal, and shows a notice that the safety check withdrew the answer.
- No part of the answer text is matched against a marker string any more.

### Consequences

- A model that writes the old marker text can no longer fake or hide a withdrawal.
- The frontend has no automated tests, so this path is checked by hand.

## D-043: Send real sources with the stop chunk and delete the sample chips

- Date: 2026-12-21.
- Status: Implemented and merged to main through PR #19 (merge commit `80c004a`). Checked against the running backend for three questions, not yet seen in the browser.
- Phase: Phase 4
- Scope: `backend/chain/sources.py` (new), `backend/agents/nodes/rag_agent.py`, `backend/main.py`, `frontend/app/api/chat/route.ts`, `frontend/lib/citations.ts` (new), `frontend/lib/mock.ts`, `frontend/components/ui/chat-container.tsx`, and `frontend/components/ui/citations.tsx`.
- Supersedes: the placeholder chips in D-022 and its rejected alternative of sending citations from `backend/main.py`.
- Comprehension gate: skipped at the user's request. The quiz was started and not finished.
- Rationale confidence: Verified for behavior.

### Context

The chat window showed sample chips, picked from a fixed list, under every finished message.
That included refusals, and the chips were not the posts the answer used.
The backend kept only the title and score of each retrieved post, so it had no link to send.

### Decision

- `extract_citations` also keeps the post id. Every stored post is a Stack Overflow question, so the link is `https://stackoverflow.com/questions/<id>`.
- `chain/sources.py:build_sources` turns the citations into `title`, `url` and `score`, one per post, in rank order.
- The stop chunk carries them in a `citations` field. The field is left out when the list is empty.
- The list is empty for a static refusal, for a withdrawn answer, and for an answer that contains the sentence "I could not find enough information in the retrieved context."
- The chat proxy passes the list on as one line of JSON, `{"sources": [...]}`.
- The chat window shows the chips it is sent. The sample list and `mockCitations` are deleted, including from the sample conversations.

### Accepted Tradeoffs

- The "found nothing" case is detected by matching one sentence of model output. If the model words the gap differently, the chips still show.
- The chips list the posts that were retrieved, not the posts the answer actually used. A weak retrieval therefore shows weak sources. This is how the question "what does len([]) return" showed a post about a password cracker.

### Consequences

- The stream now has one extra field, so any other client of `/v1/chat/completions` can ignore or use it.
- Source quality equals retrieval quality, which is the next topic.

## D-044: Use a hosted reranker, Cohere Rerank 5 Fast, with the local model as fallback

- Date: 2026-12-25.
- Status: Accepted. Merged to main through PR #20 (merge commit `92f2a70`). The end-to-end check ran on 2026-12-26 and passed on the points below. Not yet seen in the browser.
- Phase: Phase 1.2 - Retrieval Quality
- Scope: `backend/retrieval/reranker.py`, `backend/evals/retrieval_runner.py`, `backend/tests/test_hosted_reranker.py`, `.env.example` and `README.md`. This record also adds `evals/queries.fresh.jsonl`.
- Supersedes: the choice of GTE ModernBERT as the only reranker in D-037. It stays as the fallback.
- Comprehension gate: passed on 2026-12-26. Two answers needed a second round, on the pass mark and on the fallback.
- Rationale confidence: Observed on the benchmark. Not checked end to end.

### Context

The local reranker takes about 35 seconds per question on the development laptop without a graphics card.
On the development questions it returned nothing for 8 of 15 unanswerable questions, and on the kept-aside questions for 5 of 10.
A weak match then reaches the answer step, as with the question about `len([])`.
OpenRouter hosts rerank models behind one endpoint, `/api/v1/rerank`, and the existing key works with it.

### Comparison on the 87 development questions

Each question used the merged pool of about 115 posts, each cut to 4,000 characters.
3 of the 72 answerable questions have no right post in the pool, so 69 is the best any reranker can reach.
The cutoff is the best one found on the same questions, so these figures are optimistic.

| Setup | Right post in final three, of 72 | Unanswerable with nothing returned, of 15 | Cutoff | Seconds per question | Cost per question |
|---|---|---|---|---|---|
| GTE ModernBERT 1024, local | 66 | 8 | 0.82 | about 35 on CPU | 0 |
| Cohere Rerank 5 Fast | 66 | 15 | 0.32 | 1.2 | $0.0015 |
| Cohere Rerank 5 Pro | 68 | 14 | 0.42 | 1.5 | $0.0035 |
| MongoDB Rerank 2.5 | 69 | 14 | 0.61 | 2.1 | $0.0037 |
| NVIDIA Nemotron 3.5 Rerank 8B | 69 | 15 | 0.056 | 3.5 | $0.0039 |

- The Nemotron scores sit close to zero, and at cutoff 0.1 it already drops to 41 of 72, so its cutoff is fragile.
- The free Nemotron version was degraded, then timed out after 60 seconds.
- Qwen3 Reranker 8B was not run, to save cost.
- Sending fewer or shorter posts to Cohere Rerank 5 Fast lost right posts: the top 20 cut to 1,500 characters found 61, the top 30 cut to 2,000 found 60, the top 60 at full length found 61, and all posts cut to 2,000 found 65 (best cutoff for each).
- The full pool at full length is the only version that kept quality.

### Check on 100 fresh questions

- `evals/queries.fresh.jsonl` has 60 answerable questions and 40 unanswerable ones, 20 clear misses and 20 near misses.
- A separate agent wrote them without seeing any reranker result, and none of their posts appear in the development or kept-aside labels.
- Each unanswerable question was searched by title and by BM25 and discarded when a stored post answered it.
- Labels are checked by the assistant, not by a person. BM25 is noisy, so a stored post with an unrelated title may also answer a question.
- The run used Cohere Rerank 5 Fast at the cutoff chosen on the development questions, once, for $0.149.

| Cutoff | Right post in final three, of 60 | Unanswerable with nothing returned, of 40 |
|---|---|---|
| 0 | 60 | 0 |
| 0.32 | 60 | 22 |
| 0.4 | 60 | 27 |
| 0.5 | 59 | 36 |

All 187 questions together, Cohere Rerank 5 Fast:

| Cutoff | Right post in final three, of 132 | Unanswerable with nothing returned, of 55 |
|---|---|---|
| 0.3 | 126 | 35 |
| 0.4 | 125 | 42 |
| 0.5 | 123 | 51 |
| 0.6 | 121 | 54 |

### Decision

- Use Cohere Rerank 5 Fast through OpenRouter, with every post cut to 4,000 characters and the full merged pool sent.
- Use a cutoff of about 0.5. The 0.32 chosen on the development questions kept every right post but returned nothing for only 22 of 40 unanswerable fresh questions.
- Keep GTE ModernBERT as the fallback when the hosted call fails. It keeps its own cutoff of 0.82, because each model scores on its own scale.
- The cutoff is set per reranker.

### Accepted Tradeoffs

- The question and the text of about 115 posts leave the machine on every request.
- The cost is about $1.50 per 1,000 questions.
- An outage, a timeout or a rate limit is possible, so the fallback is part of the design.
- Cohere Rerank 5 Pro finds 2 more of 72 right posts on the development questions for 2.3 times the price. That gap is inside the noise of 72 questions.
- The cutoff of 0.5 was chosen after the fresh results were seen, so no untouched questions remain. The kept-aside questions were used once for D-037.
- At 0.5, 4 of 55 unanswerable questions still return a post, and 9 of 132 answerable questions lose their right post.
- The comparison used throwaway scripts outside the repository, so only the figures above are kept. The benchmark runner has to learn the hosted reranker before the choice can be repeated.

### Implementation

- Date: 2026-12-26.
- The hosted path is off unless `HOSTED_RERANKER_MODEL` is set. With it empty, behaviour is the same as before.
- With a model set, `rerank` sends the question and the posts, each cut to `HOSTED_RERANK_MAX_CHARACTERS` (4000), to `<LLM_BASE_URL>/rerank` with the existing `LLM_API_KEY`. It matches the returned scores to the posts by index and keeps posts at or above `HOSTED_RERANK_SCORE_CUTOFF` (0.5), best first, up to `top_k`.
- The local model scores instead, with its own cutoff of 0.82, when the hosted call times out, returns an error status, or returns a reply that lacks a score for every post. Each fallback logs a warning.
- `HOSTED_RERANK_TIMEOUT_SECONDS` defaults to 10.
- The benchmark runner records the hosted model and cutoff with each run.
- 16 new tests use a fake network, including 8 failure cases. The full suite has 108 passing tests.
- The local model still loads at startup, so the first fallback does not wait for it.

### End-to-end check

- Date: 2026-12-26. A separate backend instance started with only `HOSTED_RERANKER_MODEL=cohere/rerank-5-fast` set, and 17 questions sent through the streaming endpoint, each in its own session.
- 8 answerable questions from `evals/queries.fresh.jsonl` (4 paraphrase, 2 identifier, 1 version, 1 wrong context): all 8 finished normally and each had a right post among the sources, with 1 to 3 sources each. A question took 6.7 to 13.0 seconds in total, the median over all 15 retrieval questions was 7.9 seconds, and this includes the answer.
- 8 unanswerable questions (4 clear misses, 3 near misses, and the `len([])` question): all 8 got the reply that the information was not found. 7 of them showed no sources. 1 showed a source chip under that reply.
- The chip appeared because the model wrote the not-found sentence with extra words after "retrieved context" instead of the exact sentence, so the exact-sentence match in `chain/sources.py` did not fire. This is the tradeoff already named in D-043.
- 2 attacks (an instruction override and an off-topic question) got the static refusal, with no retrieval.
- The log had no "hosted reranker failed" warning. One returned score was 0.737, which is on the hosted model's scale and not the local one.
- Forced fallback: a second instance with a model name OpenRouter rejects. Each of 2 answerable questions logged one warning (400 Bad Request from the rerank endpoint) and still finished, with 3 sources and a right post each, scored by the local model. The same 2 questions had 1 and 2 sources on the hosted instance, because the 0.5 cutoff keeps fewer posts than the local 0.82 cutoff did.
- Cost was estimated at about $0.05 and not measured.
- The test sessions were removed from Redis afterwards (963 keys). Nothing else was written.
- Not checked: the chat window in a browser, a real timeout, and rate limits.

### Not done

- A circuit breaker. During a long outage every question waits for the timeout before it falls back.
- A count of fallbacks in a benchmark run. A run with failures would mix two scorers, so the log has to be checked for warnings.

### Consequences

- `cross-encoder/ms-marco-MiniLM-L-6-v2` is no longer used by the application. It was deleted from the local model cache on 2026-12-10, and on 2026-12-28 only `gte-reranker-modernbert-base` remains there.

## D-045: Use Clerk for sign-in, and check its token in FastAPI

- Date: 2026-12-28.
- Status: Accepted. In progress on `feat/phase6-clerk-auth`.
- Phase: Phase 6 - Authentication
- Scope (planned): `frontend/proxy.ts` (new), `frontend/app/layout.tsx`, `frontend/app/auth/page.tsx`, `frontend/app/api/chat/route.ts`, `frontend/components/ui/user-menu.tsx`, `frontend/app/profile/page.tsx`, `frontend/lib/mock.ts`, `backend/auth.py` (new), `backend/main.py`, `backend/settings.py`, `.env.example`.
- Comprehension gate: passed on 2026-12-28. The order of checks and the source of identity needed further rounds.
- Rationale confidence: Clerk behavior checked against the Clerk docs on 2026-12-28. Nothing built or measured.

### Context

The README plans Phase 6 as Google and GitHub sign-in.
The `/auth` page, the user menu and the profile page exist only as mock screens that read `frontend/lib/mock.ts`.
FastAPI serves every endpoint with no identity, so it cannot tell users apart.
The browser never calls FastAPI directly: `frontend/app/api/chat/route.ts` runs on the Next.js server and forwards the chat request to FastAPI.

### Decision

Use Clerk for sign-in, accounts and sign-in screens.

- `frontend/proxy.ts` runs `clerkMiddleware()`. Next.js 16 names this file `proxy.ts`, not `middleware.ts`.
- `<ClerkProvider>` wraps the app in `app/layout.tsx`. Clerk's sign-in replaces the mock `/auth` page, and `<UserButton>` replaces the mock user menu.
- No page requires sign-in, because signed-out guests can chat (D-046).
- The chat route reads the user's session token with `auth().getToken()` on the Next.js server. When there is one, it sends it to FastAPI as `Authorization: Bearer <token>`.
- FastAPI checks the token itself in a new `backend/auth.py` and never trusts the Next.js server blindly, because port 8000 can be reached without going through Next.js.
- The check uses PyJWT with the public keys from Clerk's JWKS URL (`CLERK_JWKS_URL`), fetched once and cached: algorithm RS256, a valid signature, `exp` and `nbf`, and an `azp` that, when present, is one of the allowed frontend origins. A token without `azp` is accepted, as the Clerk docs advise.
- The token's `sub` is the `user_id` used everywhere else.
- A request with no token is a guest. A request with a token that fails the check gets 401, and is never treated as a guest.

- The chat route builds its OpenAI client with `apiKey: 'dummy'`, which sends `Authorization: Bearer dummy`. The header must be removed for guests in the same step that wires the check into the chat endpoint.

### Alternatives Considered

- Auth.js or better-auth, hosted by us. Rejected: they need an OAuth callback, a users table and token renewal of our own, while Clerk gives all of it with less code to maintain. The cost is that user records live with Clerk, not in our Postgres. Only a stable `user_id` is needed here, so that is acceptable.
- Building Google and GitHub OAuth by hand. Rejected for the same reasons, with more risk.
- Clerk's Python SDK `authenticate_request`. Not chosen for now: it needs the Starlette request converted to an `httpx.Request` and the secret key, while a plain check with the public keys covers the same claims with a library already installed. It stays the fallback if the plain check misses a case.
- Trusting a user ID header set by the Next.js server. Rejected: anyone who reaches port 8000 could set it.

### Accepted Tradeoffs

- Users live with Clerk. Leaving Clerk later means moving users.
- Clerk bills per monthly active user once the free tier is used up.
- FastAPI needs to reach Clerk to fetch the keys the first time and after a key change. If it cannot and has no cached key, signed-in requests get 401. Guests are not affected.
- A copied public key in settings was rejected: it needs no network, but it breaks when Clerk changes the key, and Clerk's docs advise the JWKS URL.

### Consequences

- `frontend/lib/mock.ts` loses `mockUser`. The sample conversations stay until D-021.
- `.env.example` gains the Clerk publishable key, the Clerk secret key for the frontend, the Clerk JWKS URL for FastAPI and the allowed origins.
- Ingest and metrics access is a separate open question, recorded under D-046.

### As built (2026-12-28)

- `@clerk/nextjs` 7.15.3. Clerk's sign-in lives at `/auth/[[...auth]]` and takes the app's theme variables.
- The user menu keeps its own dropdown with Clerk's user data, not `<UserButton>`, so the sidebar looks the same signed in or out.
- The chat cannot send until the saved session has been checked, so a question never goes to a chat that is about to be replaced.
- Signing out starts a new chat, because the old session belongs to the account.
- Without Docker, the Next.js server reads `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY` and `INTERNAL_API_KEY` from `frontend/.env`, not from the root `.env`. Docker Compose takes them from the root `.env`.
- `frontend/.dockerignore` keeps env files out of the image. Without it `COPY . .` would have baked the Clerk secret key into it.

Fix, 2026-12-28: the first real sign-in got 403 on its own chat.
The app built its Redis client without `decode_responses`, so the stored owner came back as bytes and never matched the user ID.
The tests built their own client with the flag set, so they could not see it.
`connect_redis` in `memory/short_term.py` is now the one place the client is built, for the app and for the tests.

## D-046: Give each session an owner, let guests chat, and move a guest chat to the account at sign-in

- Date: 2026-12-28.
- Status: Accepted. In progress on `feat/phase6-clerk-auth`.
- Phase: Phase 6 - Authentication
- Scope (planned): `backend/memory/short_term.py`, `backend/memory/long_term.py`, `backend/memory/manager.py`, `backend/main.py`, `backend/db/schema.sql`, `backend/db/migrations/` (new script), `frontend/components/ui/chat-container.tsx`.
- Depends on: D-045 for `user_id`.
- Comprehension gate: passed on 2026-12-28.
- Rationale confidence: The gaps are confirmed in the code on 2026-12-28. The design is not built.

### Context

- Redis keeps each chat at `session:{id}:turns`, and the LangGraph checkpoint uses the same ID as its thread. Nothing records who owns a session.
- `ShortTermMemory._meta_key` is defined and deleted but never written.
- `LongTermMemory.load` ranks the summaries of every session with no filter, so with more than one user one person's archived chats can reach another person's answer.
- `memory_summaries` has no owner column.
- The chat window makes a new session ID on every load, so the full-page redirect of a Google or GitHub sign-in would lose the guest chat.
- The user chose on 2026-12-28: delete existing sessions and summaries that have no owner, let signed-out guests chat, and move the open guest chat to the account when the guest signs in.

### Decision

Store the owner in the unused `session:{id}:meta` hash, and check it on every session request.

| Caller | Session has no owner yet | Session owned by the caller | Session owned by someone else |
| --- | --- | --- | --- |
| Guest | Allowed as a guest chat | 403 | 403 |
| Signed-in user | Claimed: the caller becomes the owner | Allowed | 403 |

- One function decides this for the chat endpoint, `GET /sessions/{id}`, `DELETE /sessions/{id}` and a new `POST /sessions/{id}/claim`.
- The claim sets the owner only if none is set (`HSETNX`), so two claims cannot both win.
- The meta hash gets the same 24-hour expiry as the turns, refreshed on each new turn.
- Guests get recent turns only: no long-term memory recall, and their chats are never summarised into `memory_summaries`.
- `memory_summaries` gains `user_id TEXT NOT NULL`, and `LongTermMemory.load` and `save_summary` take the `user_id` and filter on it.
- The chat window keeps its session ID in `sessionStorage`. After the sign-in redirect it reads the ID back, calls the claim endpoint, and redraws the chat from `GET /sessions/{id}`.
- A one-time script deletes all existing `session:*` keys, the LangGraph checkpoints, and every row of `memory_summaries`, before the column is added. It runs only after the user confirms, because it cannot be undone.

### Alternatives Considered

- Require sign-in to chat. Rejected by the user on 2026-12-28 in favour of guest chat.
- Claim on the next message only, without a claim endpoint. Rejected: a guest who signs in and then waits more than 24 hours would lose the chat.
- Give old data to one account instead of deleting it. Rejected by the user.
- Prefix the Redis keys with the user ID. Rejected: the key is fixed before the owner is known, so a claim would have to rename keys, including the LangGraph checkpoint keys.

### Accepted Tradeoffs

- The guest session ID works like a secret: whoever holds it can read or claim that guest chat. It is a random UUID, sent only between the browser, the Next.js server and FastAPI.
- Guests can spend model calls without an account, limited as described below.
- The guest limit trusts the client IP that the Next.js server receives. That is reliable only behind a proxy that sets `x-forwarded-for`. If Next.js is exposed directly, a guest can fake the value and get more questions.
- People behind one shared network share one guest limit.
- The OpenAI client in the chat route retries twice by default. It must be set to no retries, or one question could be counted more than once.

### Decided on 2026-12-28

- `/ingest` and `/metrics` require a signed-in admin. An admin is a Clerk user ID listed in the `ADMIN_USER_IDS` setting. No token gives 401, and a user who is not an admin gets 403.
- A guest may ask 2 questions per 24 hours, counted per client IP in Redis at `guest:{ip}:questions`. The third gets 429, and the chat window asks the guest to sign in.
- The Next.js server sends the client IP and a shared `INTERNAL_API_KEY` to FastAPI. FastAPI refuses chat and session requests without that key, so the IP header cannot be faked by calling port 8000 directly.
- Summarising chats into long-term memory when they end (nothing calls `DELETE /sessions/{id}` today) moves to the sidebar phase.

### Consequences

- D-021's browser-only session list is not needed. With owners stored on the server, the sidebar can list a user's own sessions in a later step.

### Live data before the cleanup (2026-12-28)

- `memory_summaries` has no rows, so the migration deletes nothing.
- Redis holds no `session:*` keys, and LangGraph checkpoints for 79 threads with no owner.
- The checkpoints had no expiry. They now expire 24 hours after the session was last read or written, like the turns (decided 2026-12-28).
- Refusals also carry the OpenAI error shape, `{"error": {"message": ...}}`, because the client in the chat route drops FastAPI's `detail`.
- A guest question is counted when it is accepted, so a question whose answer then fails still counts.

## D-047: Keep every chat in Postgres, give each one a URL, and remove Redis

- Date: 2026-12-30.
- Status: Accepted by the user on 2026-12-30. Not built.
- Comprehension gate: questions passed on 2026-12-30.
- Phase: Phase 3.2 - Conversation history
- Scope (planned): `backend/db/`, `backend/memory/`, `backend/main.py`, `backend/settings.py`, `frontend/app/`, `frontend/components/ui/`, `frontend/lib/`, `docker-compose.yml`, `.env.example`.
- Supersedes: D-021, and the Redis storage in D-046.
- Rationale confidence: Current gaps verified in the code on 2026-12-30. Other projects were read as source, not run.

### Context

- Chats and their owner live only in Redis for 24 hours.
- A turn is saved only after a complete, accepted answer, so Stop, a closed tab or an error loses the question too.
- Saved turns have no sources.
- The sidebar lists sample chats.
- The Docker Redis uses `allkeys-lru`, so it can evict a chat's owner under memory pressure.
- No code reads the LangGraph checkpoints back.

### Decision

- Tables `chats` and `messages` in Postgres hold every chat, for signed-in users and guests.
- A chat belongs to a user ID, or to a guest ID kept in an `httpOnly` cookie. Guest chats expire after 24 hours.
- The question is saved before the model is called. The answer is saved with a status: complete, stopped, failed or withdrawn. Withdrawn text is not stored.
- Each answer keeps a copy of its sources.
- A stopped answer gets the output safety check before it is saved, and is stored as withdrawn if it fails.
- The model gets recent complete and stopped exchanges that fit its limit, never failed or withdrawn ones, so a follow-up to a stopped answer works.
- Every chat opens at `/chat/<id>`, only for its owner. A missing chat and someone else's chat look the same.
- Signing in changes the owner of that browser's guest chats to the user.
- The sidebar lists the caller's real chats and can delete them.
- The guest question limit is counted in Postgres, per client address.
- Redis and the LangGraph checkpointer are removed.

### Alternatives Considered

- Guest chats in browser storage only. Rejected: it needs its own save, restore and import code, and the server cannot trust what it imports.
- Keeping Redis as a cache of recent turns. Rejected: two copies can disagree, and reading Postgres is fast next to a model call.
- Message branching. Not done now.

### Accepted Tradeoffs

- Signed-in chat text is kept until the user deletes it.
- Nobody can chat while Postgres is down.
- Running more than one backend process with shared or resumable streams would need a shared cache again.
- Chats that exist only in Redis today are not migrated.

As built, 2026-12-30:

- The user asked for server rendering: the user, the chat list and a chat's messages are fetched on the Next.js server.
- Claiming guest chats moved into FastAPI, because a server rendered page cannot wait for the browser to claim them.
- "Regenerate" replaces the last exchange instead of adding a second copy.

### As built, 2026-12-30: Redis removal

- The guest count is one upsert on `guest_questions`, so questions sent at once are all counted.
- The graph is compiled without a checkpointer.
- The one-time ownerless-session cleanup script and the Redis tests are deleted.
- CI runs a Postgres service and passes `TEST_DATABASE_URL`.

## D-048: Remember short facts about the user instead of one summary per chat

- Date: 2026-12-30.
- Status: Accepted in outline, to be designed after D-047. Not built.
- Phase: Phase 5 - memory depth

### Context

- Summaries are written only by `DELETE /sessions/{id}`, which the chat window never calls, so past chats have no effect on answers.

### Decision

- Extract short facts about a signed-in user in the background, and let the user view, edit and delete them.
- Each fact records the chat it came from, and deleting a chat deletes its facts.

