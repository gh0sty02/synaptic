import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Coroutine
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import asyncpg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_huggingface import HuggingFaceEmbeddings
from langfuse import get_client
from langfuse.langchain import CallbackHandler
from openai import APIConnectionError
from pydantic import BaseModel

import agents.nodes.memory_node as mem_module
import agents.nodes.orchestrator as orch_module
import agents.nodes.rag_agent as rag_agent_module
from agents.graph import REDIS_URL, graph_builder
from agents.state import SynapticState
from auth import (
    build_token_verifier,
    identify_caller,
    require_admin,
    require_internal_key,
)
from chain.sources import build_sources
from constants import SYSTEM_PROMPT
from guardrails.classifier import (
    OUTPUT_CHECK_OVERLAP_CHARS,
    OUTPUT_CHECK_WINDOW_CHARS,
    guardrail_classifier,
)
from guardrails.output_window import OutputWindow
from ingestion.stackoverflow_data_builder import (
    DATA_PATH,
    EVAL_IDS_PATH,
    KAGGLE_DIR,
    STACKEXCHANGE_DIR,
    SODatasetBuilder,
)
from ingestion.stackoverflow_loader import CONN_STR, EMBEDDING_MODEL, IngestionPipeline
from memory.chat_store import Caller, ChatStore
from memory.checkpointer import open_checkpointer
from memory.long_term import LongTermMemory
from memory.manager import MemoryManager
from memory.short_term import GuestLimit, connect_redis
from retrieval import reranker
from settings import get_settings

logger = logging.getLogger(__name__)
app_graph = None
memory_manager: MemoryManager | None = None
_metrics: dict[str, float] = {
    "total_queries": 0,
    "total_errors": 0,
    "_latency_sum_ms": 0.0,
}
EXPIRY_SWEEP_SECONDS = 3600
# Saves must finish even when the request that started them is cancelled.
_pending_saves: set[asyncio.Task] = set()
langfuse_client = get_client()
trace = langfuse_client.create_trace_id()
LANGFUSE_TRACE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
UPSTREAM_CONNECTION_ERROR_MESSAGE = (
    "I couldn't reach the configured language model service. "
    "Please check that the LLM server is running and that LLM_BASE_URL is reachable."
)


def make_langfuse_trace_id(session_id: str) -> str:
    normalized = session_id.replace("-", "").lower()
    if LANGFUSE_TRACE_ID_RE.fullmatch(normalized):
        return normalized

    return uuid.uuid5(uuid.NAMESPACE_URL, f"synaptic-session:{session_id}").hex


def chat_completion_chunk(
    completion_id: str,
    created_at: int,
    model: str,
    delta: dict,
    finish_reason: str | None = None,
    citations: list[dict] | None = None,
) -> str:
    chunk = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created_at,
        "model": model,
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    if citations:
        chunk["citations"] = citations
    return f"data: {json.dumps(chunk)}\n\n"


def withdrawn_answer_chunks(completion_id: str, created_at: int, model: str) -> list[str]:
    return [
        chat_completion_chunk(completion_id, created_at, model, {}, finish_reason="content_filter"),
        stream_done(),
    ]


async def output_check_blocks(text: str, langfuse_handler: CallbackHandler) -> bool:
    try:
        verdict = await guardrail_classifier.check_output(
            text, config={"callbacks": [langfuse_handler]}
        )
    except Exception:
        logger.exception("Output guardrail failed, withdrawing the answer")
        return True
    return verdict.blocked


async def save_answer(
    chat_id: str, question_id: int, answer: str, status: str, sources: list[dict]
) -> None:
    try:
        await asyncio.wait_for(
            memory_manager.chats.save_answer(chat_id, question_id, answer, status, sources),
            timeout=10,
        )
    except Exception:
        logger.exception("Could not save the answer for chat=%s", chat_id)


def start_save(save: Coroutine) -> asyncio.Task:
    task = asyncio.create_task(save)
    _pending_saves.add(task)
    task.add_done_callback(_pending_saves.discard)
    return task


async def save_stopped_answer(
    chat_id: str, question_id: int, partial: str, langfuse_handler: CallbackHandler
) -> None:
    """A stopped answer never had its final check, and later questions will read it."""
    blocked = await output_check_blocks(partial, langfuse_handler)
    await save_answer(
        chat_id, question_id, partial, "withdrawn" if blocked else "stopped", []
    )


async def delete_expired_chats(chats: ChatStore) -> None:
    while True:
        try:
            await chats.delete_expired()
        except Exception:
            logger.exception("Could not delete expired guest chats")
        await asyncio.sleep(EXPIRY_SWEEP_SECONDS)


def stream_done() -> str:
    return "data: [DONE]\n\n"


def is_upstream_connection_error(exc: Exception) -> bool:
    while exc is not None:
        if isinstance(exc, APIConnectionError):
            return True
        exc = exc.__cause__ or exc.__context__

    return False


@asynccontextmanager
async def lifespan(application: FastAPI):
    global app_graph, memory_manager
    app.state.token_verifier = build_token_verifier(get_settings().auth)
    app.state.internal_api_key = get_settings().internal_api_key
    app.state.admin_user_ids = get_settings().admin_user_ids

    redis_client = connect_redis(REDIS_URL)
    db_url = CONN_STR
    db_pool = await asyncpg.create_pool(db_url)

    _embeddings = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)
    rag_agent_module.init(_embeddings)

    # Loads the CrossEncoder weights immediately instead of on the first rerank()
    # call, so the first real query doesn't pay the model-load latency.
    reranker.preload()

    async def embed_fn(text: str) -> list[float]:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, _embeddings.embed_query, text)

    chats = ChatStore(db_pool)
    manager = MemoryManager(chats, GuestLimit(redis_client), LongTermMemory(db_pool, embed_fn))
    memory_manager = manager
    orch_module.memory_manager = manager
    mem_module.memory_manager = manager

    async with open_checkpointer(REDIS_URL) as checkpointer:
        await checkpointer.asetup()
        app_graph = graph_builder.compile(checkpointer=checkpointer)
        sweep = asyncio.create_task(delete_expired_chats(chats))
        yield
        sweep.cancel()
        await asyncio.gather(*_pending_saves)

    await redis_client.aclose()
    await db_pool.close()
    get_client().flush()


app = FastAPI(title="Synaptic", lifespan=lifespan)
# Both are set at startup. Until then every token and every chat or session request is refused.
app.state.token_verifier = None
app.state.internal_api_key = None
app.state.admin_user_ids = frozenset()
ADMIN_ONLY = [Depends(require_admin)]
# Checked before the token, so callers without the key cannot make us fetch Clerk's keys.
FRONTEND_ONLY = [Depends(require_internal_key)]


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatCompletionRequest(BaseModel):
    model: str
    messages: list[ChatMessage]
    stream: bool = True
    session_id: str | None = None
    use_hyde: bool = False
    regenerate: bool = False  # the last question is being asked again


class IngestRequest(BaseModel):
    source: Literal["stackoverflow"] = "stackoverflow"
    limit: int = 45000


def extract_query_from_messages(messages: list[ChatMessage]) -> str:
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].role == "user":
            return messages[i].content

    raise HTTPException(status_code=422, detail="No user message found in messages")


app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^http://localhost:3\d*$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


async def current_caller(
    caller: Annotated[Caller, Depends(identify_caller)],
    x_guest_id: str | None = Header(default=None),
) -> Caller:
    """Who is asking. A signed-in user takes over this browser's guest chats first."""
    if caller.user_id and x_guest_id:
        await mem_module.memory_manager.chats.claim_guest_chats(x_guest_id, caller.user_id)
    return caller


async def require_own_chat(chat_id: str, caller: Caller) -> None:
    """Someone else's chat and a missing one give the same answer."""
    if not await mem_module.memory_manager.chats.owns(chat_id, caller):
        raise HTTPException(status_code=404, detail="Chat not found")


@app.exception_handler(HTTPException)
async def openai_style_error(request: Request, error: HTTPException) -> JSONResponse:
    """Add the OpenAI error shape, the only one the client in Next.js keeps."""
    return JSONResponse(
        {"detail": error.detail, "error": {"message": error.detail}},
        status_code=error.status_code,
        headers=error.headers,
    )


def client_address(request: Request) -> str:
    """The browser's address as the Next.js server saw it. Believed only behind the shared key."""
    forwarded = request.headers.get("x-client-ip")
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


async def require_guest_question_left(manager: MemoryManager, address: str) -> None:
    if not await manager.count_guest_question(address):
        raise HTTPException(
            status_code=429,
            detail="You've used your free questions. Sign in to keep chatting.",
        )


@app.get("/chats", dependencies=FRONTEND_ONLY)
async def list_chats(caller: Annotated[Caller, Depends(current_caller)]):
    return {"chats": await mem_module.memory_manager.chats.list_chats(caller)}


@app.delete("/sessions/{session_id}", status_code=204, dependencies=FRONTEND_ONLY)
async def delete_session(session_id: str, caller: Annotated[Caller, Depends(current_caller)]):
    await require_own_chat(session_id, caller)
    await mem_module.memory_manager.chats.delete(session_id)
    await mem_module.memory_manager.ltm.delete_by_session(session_id)


@app.get("/sessions/{session_id}", dependencies=FRONTEND_ONLY)
async def get_session(session_id: str, caller: Annotated[Caller, Depends(current_caller)]):
    await require_own_chat(session_id, caller)
    turns = await mem_module.memory_manager.chats.messages(session_id)
    return {"session_id": session_id, "turns": turns, "turn_count": len(turns)}


@app.get("/metrics", dependencies=ADMIN_ONLY)
def metrics():
    total = _metrics["total_queries"]
    avg_latency = (_metrics["_latency_sum_ms"] / total) if total else 0.0
    return {
        "total_queries": total,
        "total_errors": _metrics["total_errors"],
        "average_latency_ms": round(avg_latency, 2),
    }


@app.post("/ingest", dependencies=ADMIN_ONLY)
async def ingest(request: IngestRequest):
    def _run() -> int:
        docs = SODatasetBuilder(DATA_PATH, EVAL_IDS_PATH).build_from_sources(
            kaggle_dir=KAGGLE_DIR, stackexchange_dir=STACKEXCHANGE_DIR
        )
        if request.limit:
            docs = docs[: request.limit]
        IngestionPipeline(CONN_STR).run(docs)
        return len(docs)

    count = await asyncio.to_thread(_run)
    return {"status": "ok", "rows_ingested": count}


@app.post("/v1/chat/completions", dependencies=FRONTEND_ONLY)
async def chat_completions(
    request: ChatCompletionRequest,
    http_request: Request,
    caller: Annotated[Caller, Depends(current_caller)],
):
    query = extract_query_from_messages(request.messages)
    session_id = request.session_id or str(uuid.uuid4())
    user_id = caller.user_id
    another_account = HTTPException(status_code=403, detail="This chat belongs to another account")
    # Checked before the guest limit, so a refused request does not use a question.
    if await memory_manager.chats.taken_by_other(session_id, caller):
        raise another_account
    if user_id is None:
        await require_guest_question_left(memory_manager, client_address(http_request))
    if request.regenerate:
        await memory_manager.chats.drop_last_exchange(session_id, query)
    # Saved before the model runs, so Stop or an error cannot lose it.
    question_id = await memory_manager.chats.save_question(session_id, caller, query)
    if question_id is None:
        raise another_account
    langfuse_trace_id = make_langfuse_trace_id(session_id)
    completion_id = f"chatcmpl-{uuid.uuid4().hex}"
    created_at = int(time.time())

    langfuse_handler = CallbackHandler(trace_context={"trace_id": langfuse_trace_id})
    mem_result = await memory_manager.load(session_id, query, user_id)

    initial_state: SynapticState = {
        "session_id": session_id,
        "user_id": user_id,
        "query": query,
        "messages": [],
        "intent": "",
        "active_agents": [],
        "metadata_filters": {},
        "system_prompt": SYSTEM_PROMPT,
        "short_term_memory": mem_result["short_term_memory"],
        "long_term_memory": mem_result["long_term_memory"],
        "retrieved_chunks": [],
        "tool_results": [],
        "token_counts": {},
        "total_tokens": 0,
        "budget_exceeded": False,
        "final_answer": "",
        "citations": [],
        "agent_scratchpad": "",
        "trace_id": langfuse_trace_id,
        "latency_ms": {},
        "condensed_query": "",
        "use_hyde": request.use_hyde,
    }
    config = {
        "configurable": {"thread_id": session_id},
        "callbacks": [langfuse_handler],
    }

    async def generate():
        start = time.monotonic()
        got_tokens = False
        output_window = OutputWindow(OUTPUT_CHECK_WINDOW_CHARS, OUTPUT_CHECK_OVERLAP_CHARS)
        accepted_answer = ""
        accepted_citations: list[dict] = []
        streamed = ""
        settled = False  # True once this exchange has been given its status

        async def settle(status: str, answer: str, sources: list[dict]) -> None:
            nonlocal settled
            settled = True
            # With nothing to keep, the question stays saved as unanswered.
            if answer or status == "withdrawn":
                save = save_answer(session_id, question_id, answer, status, sources)
                await asyncio.shield(start_save(save))

        try:
            # Role announcement — required by OpenAI SDK before any content
            yield chat_completion_chunk(
                completion_id,
                created_at,
                request.model,
                {"role": "assistant", "content": ""},
            )

            async for event in app_graph.astream_events(
                initial_state, config=config, version="v2"
            ):
                kind = event["event"]

                if kind == "on_chain_end" and not event.get("parent_ids"):
                    graph_output = event["data"].get("output")
                    if isinstance(graph_output, dict):
                        accepted_answer = graph_output.get("final_answer", "")
                        accepted_citations = graph_output.get("citations") or []

                if kind == "on_chat_model_stream" and "final_answer" in event.get(
                    "tags", []
                ):
                    delta = event["data"]["chunk"].content

                    if delta:
                        got_tokens = True
                        streamed += delta
                        output_window.add(delta)
                        yield chat_completion_chunk(
                            completion_id, created_at, request.model, {"content": delta}
                        )

                        text_to_check = output_window.take_full_window()
                        if text_to_check is not None and await output_check_blocks(
                            text_to_check, langfuse_handler
                        ):
                            await settle("withdrawn", "", [])
                            for chunk in withdrawn_answer_chunks(
                                completion_id, created_at, request.model
                            ):
                                yield chunk
                            return

                # Some nodes set final_answer without ever calling an LLM - blocked_node's
                # static refusal, and rag_agent's zero-retrieval canned reply
                # (_NO_CONTEXT_REPLY in rag_chain.py) - so no on_chat_model_stream event
                # ever fires for them. Not restricted to a specific node name: any node's
                # own on_chain_end output carrying a non-empty final_answer means this is
                # one of those no-LLM-call paths, caught here as a single chunk instead.
                elif kind == "on_chain_end" and not got_tokens:
                    node_output = event["data"].get("output")
                    canned_answer = (
                        node_output.get("final_answer", "")
                        if isinstance(node_output, dict)
                        else ""
                    )
                    if canned_answer:
                        got_tokens = True
                        streamed += canned_answer
                        yield chat_completion_chunk(
                            completion_id,
                            created_at,
                            request.model,
                            {"content": canned_answer},
                        )

            tail_to_check = output_window.take_tail()
            if tail_to_check is not None and await output_check_blocks(
                tail_to_check, langfuse_handler
            ):
                await settle("withdrawn", "", [])
                for chunk in withdrawn_answer_chunks(completion_id, created_at, request.model):
                    yield chunk
                return

            sources = build_sources(accepted_answer, accepted_citations)
            await settle("complete", accepted_answer, sources)

            elapsed_ms = (time.monotonic() - start) * 1000
            _metrics["total_queries"] += 1
            _metrics["_latency_sum_ms"] += elapsed_ms

            yield chat_completion_chunk(
                completion_id,
                created_at,
                request.model,
                {},
                finish_reason="stop",
                citations=sources,
            )
            yield stream_done()

        except Exception as exc:
            _metrics["total_errors"] += 1
            await settle("failed", streamed, [])
            if is_upstream_connection_error(exc):
                logger.warning("LLM upstream connection failed", exc_info=True)
                yield chat_completion_chunk(
                    completion_id,
                    created_at,
                    request.model,
                    {"content": UPSTREAM_CONNECTION_ERROR_MESSAGE},
                )
            else:
                logger.error("Unhandled error in stream", exc_info=True)
                yield chat_completion_chunk(
                    completion_id,
                    created_at,
                    request.model,
                    {
                        "content": "Sorry, something went wrong while generating the response."
                    },
                )

            yield chat_completion_chunk(
                completion_id,
                created_at,
                request.model,
                {},
                finish_reason="stop",
            )
            yield stream_done()
        finally:
            # Still unsettled here means the browser went away: Stop, or a closed tab.
            # No await, because this request is being cancelled.
            if not settled and streamed:
                start_save(
                    save_stopped_answer(session_id, question_id, streamed, langfuse_handler)
                )

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
