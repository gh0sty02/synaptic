import asyncio
import contextlib
import json
import threading
import time
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

import main
from guardrails.classifier import GuardrailVerdict

DELTA_SIZE = 100
QUESTION = "How do I kill a pid?"
GUEST_HEADERS = {"X-Guest-Id": "guest_1"}
FINE = GuardrailVerdict(blocked=False, category=None, reason="fine")
BLOCKED = GuardrailVerdict(blocked=True, category="leaked_prompt", reason="leak")


def make_answer(length: int) -> str:
    return "".join(chr(97 + (start // DELTA_SIZE) % 26) * DELTA_SIZE for start in range(0, length, DELTA_SIZE))


def token_event(delta: str) -> dict:
    return {
        "event": "on_chat_model_stream",
        "tags": ["final_answer"],
        "data": {"chunk": SimpleNamespace(content=delta)},
    }


def canned_answer_event(answer: str) -> dict:
    return {
        "event": "on_chain_end",
        "tags": [],
        "parent_ids": ["root", "node"],
        "data": {"output": {"final_answer": answer}},
    }


def graph_finished_event(final_answer: str, citations: list[dict] | None = None) -> dict:
    output = {"final_answer": final_answer}
    if citations is not None:
        output["citations"] = citations
    return {
        "event": "on_chain_end",
        "name": "LangGraph",
        "tags": [],
        "parent_ids": [],
        "data": {"output": output},
    }


class FakeGraph:
    def __init__(self, events: list[dict]) -> None:
        self.events = events

    async def astream_events(self, state, config=None, version=None):
        for event in self.events:
            yield event


class RecordingChecker:
    def __init__(
        self, verdicts: list[GuardrailVerdict] | None = None, fails: bool = False
    ) -> None:
        self.texts: list[str] = []
        self.verdicts = verdicts or []
        self.fails = fails

    async def check_output(self, text: str, config=None) -> GuardrailVerdict:
        self.texts.append(text)
        if self.fails:
            raise RuntimeError("the checker is down")
        position = len(self.texts) - 1
        return self.verdicts[position] if position < len(self.verdicts) else FINE


class RecordingChats:
    """Stands in for ChatStore: nobody else's chats, and remembers each answer saved."""

    def __init__(self) -> None:
        self.questions: list[str] = []
        self.answers: list[tuple[str, str]] = []

    async def taken_by_other(self, chat_id, caller) -> bool:
        return False

    async def save_question(self, chat_id, caller, question) -> int:
        self.questions.append(question)
        return len(self.questions)

    async def save_answer(self, chat_id, question_id, answer, status, sources) -> None:
        self.answers.append((status, "" if status == "withdrawn" else answer))


async def anyone_may_ask(address):
    return True


async def no_memory(session_id, query, user_id):
    return {"short_term_memory": [], "long_term_memory": []}


def fake_manager(chats: RecordingChats) -> SimpleNamespace:
    return SimpleNamespace(chats=chats, load=no_memory, count_guest_question=anyone_may_ask)


@pytest.fixture
def chats() -> RecordingChats:
    return RecordingChats()


@pytest.fixture
def run_stream(monkeypatch: pytest.MonkeyPatch, chats: RecordingChats):
    monkeypatch.setattr(main, "memory_manager", fake_manager(chats))
    monkeypatch.setattr(main, "OUTPUT_CHECK_WINDOW_CHARS", 1000)

    def run(events: list[dict], checker: RecordingChecker) -> dict:
        monkeypatch.setattr(main, "app_graph", FakeGraph(events))
        monkeypatch.setattr(main, "guardrail_classifier", checker)
        response = TestClient(main.app).post(
            "/v1/chat/completions",
            json={"model": "test", "messages": [{"role": "user", "content": QUESTION}]},
            headers=GUEST_HEADERS,
        )
        chunks = [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ") and line != "data: [DONE]"
        ]
        choices = [chunk["choices"][0] for chunk in chunks]
        return {
            "text": "".join(choice["delta"].get("content", "") for choice in choices),
            "finish_reasons": [c["finish_reason"] for c in choices if c["finish_reason"]],
            "sources": [source for chunk in chunks for source in chunk.get("citations", [])],
        }

    return run


def answer_events(answer: str) -> list[dict]:
    return [token_event(answer[start : start + DELTA_SIZE]) for start in range(0, len(answer), DELTA_SIZE)]


def test_a_short_answer_gets_one_final_check_of_the_whole_answer(run_stream):
    answer = make_answer(800)
    checker = RecordingChecker()

    result = run_stream(answer_events(answer), checker)

    assert checker.texts == [answer]
    assert result["finish_reasons"] == ["stop"]


def test_an_answer_that_ends_on_a_window_edge_needs_no_extra_check(run_stream):
    answer = make_answer(1000)
    checker = RecordingChecker()

    run_stream(answer_events(answer), checker)

    assert checker.texts == [answer]


def test_each_check_reads_the_new_block_plus_the_overlap_before_it(run_stream):
    answer = make_answer(2300)
    checker = RecordingChecker()

    run_stream(answer_events(answer), checker)

    assert checker.texts == [answer[:1000], answer[800:2000], answer[1800:2300]]


def test_a_failed_final_check_withdraws_the_answer(run_stream):
    answer = make_answer(1500)
    checker = RecordingChecker([FINE, BLOCKED])

    result = run_stream(answer_events(answer), checker)

    assert result["finish_reasons"] == ["content_filter"]
    assert "[Response retracted" not in result["text"]


def test_a_static_refusal_is_not_sent_to_the_checker(run_stream):
    checker = RecordingChecker()

    result = run_stream([canned_answer_event("I can't help with that request.")], checker)

    assert checker.texts == []
    assert result["text"] == "I can't help with that request."


def test_an_accepted_answer_is_saved_as_complete(run_stream, chats):
    answer = make_answer(800)

    run_stream([*answer_events(answer), graph_finished_event(answer)], RecordingChecker())

    assert chats.questions == [QUESTION]
    assert chats.answers == [("complete", answer)]


@pytest.mark.parametrize(
    ("length", "verdicts"), [(1500, [FINE, BLOCKED]), (2300, [BLOCKED])]
)
def test_a_withdrawn_answer_is_saved_without_its_text(run_stream, chats, length, verdicts):
    answer = make_answer(length)

    run_stream(
        [*answer_events(answer), graph_finished_event(answer)], RecordingChecker(verdicts)
    )

    assert chats.answers == [("withdrawn", "")]


def test_a_static_refusal_is_saved_as_the_answer(run_stream, chats):
    refusal = "I can't help with that request."

    run_stream(
        [canned_answer_event(refusal), graph_finished_event(refusal)], RecordingChecker()
    )

    assert chats.answers == [("complete", refusal)]


@pytest.mark.parametrize("length", [800, 2300])
def test_a_failing_checker_withdraws_the_answer(run_stream, chats, length):
    answer = make_answer(length)
    checker = RecordingChecker(fails=True)

    result = run_stream([*answer_events(answer), graph_finished_event(answer)], checker)

    assert result["finish_reasons"] == ["content_filter"]
    assert len(checker.texts) == 1
    assert chats.answers == [("withdrawn", "")]


def test_an_error_keeps_what_was_streamed_as_failed(run_stream, chats, monkeypatch):
    class BrokenGraph(FakeGraph):
        async def astream_events(self, state, config=None, version=None):
            yield token_event("partial")
            raise RuntimeError("the model broke")

    monkeypatch.setattr(main, "memory_manager", fake_manager(chats))
    monkeypatch.setattr(main, "app_graph", BrokenGraph([]))

    TestClient(main.app).post(
        "/v1/chat/completions",
        json={"model": "test", "messages": [{"role": "user", "content": QUESTION}]},
        headers=GUEST_HEADERS,
    )

    assert chats.answers == [("failed", "partial")]


class StalledGraph(FakeGraph):
    """Streams its events, then waits for a next token that never comes."""

    async def astream_events(self, state, config=None, version=None):
        for event in self.events:
            yield event
        await asyncio.sleep(60)


@contextlib.contextmanager
def served_app():
    """The app on a real port, so a closed connection behaves as it does in production."""
    config = uvicorn.Config(main.app, port=0, lifespan="off", log_level="critical", ws="none")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)


@pytest.mark.parametrize(
    ("verdicts", "saved"),
    [([FINE], ("stopped", "partial answer")), ([BLOCKED], ("withdrawn", ""))],
)
def test_pressing_stop_checks_the_partial_answer_then_saves_it(
    monkeypatch, chats, verdicts, saved
):
    checker = RecordingChecker(verdicts)
    monkeypatch.setattr(main, "memory_manager", fake_manager(chats))
    monkeypatch.setattr(main, "app_graph", StalledGraph([token_event("partial answer")]))
    monkeypatch.setattr(main, "guardrail_classifier", checker)

    with served_app() as url:
        body = {"model": "test", "messages": [{"role": "user", "content": QUESTION}]}
        with httpx.stream(
            "POST", f"{url}/v1/chat/completions", json=body, headers=GUEST_HEADERS
        ) as response:
            for line in response.iter_lines():
                if "partial answer" in line:
                    break  # leaving the block closes the connection
        deadline = time.monotonic() + 5
        while not chats.answers and time.monotonic() < deadline:
            time.sleep(0.05)

    assert checker.texts == ["partial answer"]
    assert chats.answers == [saved]


def test_an_accepted_answer_sends_its_sources_with_the_stop_chunk(run_stream):
    answer = make_answer(300)
    citations = [{"title": "Kill by pid", "external_id": "9164190", "relevance_score": 0.91}]
    events = answer_events(answer) + [graph_finished_event(answer, citations)]

    result = run_stream(events, RecordingChecker())

    assert result["finish_reasons"] == ["stop"]
    assert result["sources"] == [
        {"title": "Kill by pid", "url": "https://stackoverflow.com/questions/9164190", "score": 0.91}
    ]


def test_a_withdrawn_answer_sends_no_sources(run_stream):
    answer = make_answer(1500)
    citations = [{"title": "Kill by pid", "external_id": "9164190", "relevance_score": 0.91}]
    events = answer_events(answer) + [graph_finished_event(answer, citations)]

    result = run_stream(events, RecordingChecker([FINE, BLOCKED]))

    assert result["finish_reasons"] == ["content_filter"]
    assert result["sources"] == []


def test_an_answer_that_found_nothing_sends_no_sources(run_stream):
    answer = "I could not find enough information in the retrieved context."
    citations = [{"title": "Unrelated", "external_id": "1", "relevance_score": 0.5}]
    events = answer_events(answer) + [graph_finished_event(answer, citations)]

    result = run_stream(events, RecordingChecker())

    assert result["sources"] == []


def test_a_static_refusal_sends_no_sources(run_stream):
    refusal = "I can't help with that request."

    result = run_stream([canned_answer_event(refusal), graph_finished_event(refusal)], RecordingChecker())

    assert result["finish_reasons"] == ["stop"]
    assert result["sources"] == []


def test_a_question_to_someone_elses_chat_is_refused_and_not_saved(monkeypatch, chats):
    async def taken(chat_id, caller):
        return True

    chats.taken_by_other = taken
    monkeypatch.setattr(main, "memory_manager", SimpleNamespace(chats=chats))

    response = TestClient(main.app).post(
        "/v1/chat/completions",
        json={"model": "test", "messages": [{"role": "user", "content": "hello"}]},
        headers=GUEST_HEADERS,
    )

    assert response.status_code == 403
    assert chats.questions == []
