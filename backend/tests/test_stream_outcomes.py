import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
from guardrails.classifier import GuardrailVerdict

DELTA_SIZE = 100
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


async def anyone(session_id, user_id):
    return True


async def anyone_may_ask(address):
    return True


@pytest.fixture
def saved_turns() -> list[tuple[str, str]]:
    return []


@pytest.fixture
def run_stream(monkeypatch: pytest.MonkeyPatch, saved_turns: list[tuple[str, str]]):
    async def load(session_id, query, user_id):
        return {"short_term_memory": [], "long_term_memory": []}

    async def append_turn(session_id, human_msg, ai_msg):
        saved_turns.append((human_msg, ai_msg))

    monkeypatch.setattr(
        main, "memory_manager", SimpleNamespace(load=load, append_turn=append_turn, may_use_session=anyone, count_guest_question=anyone_may_ask)
    )
    monkeypatch.setattr(main, "OUTPUT_CHECK_WINDOW_CHARS", 1000)

    def run(events: list[dict], checker: RecordingChecker) -> dict:
        monkeypatch.setattr(main, "app_graph", FakeGraph(events))
        monkeypatch.setattr(main, "guardrail_classifier", checker)
        response = TestClient(main.app).post(
            "/v1/chat/completions",
            json={"model": "test", "messages": [{"role": "user", "content": "How do I kill a pid?"}]},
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


def test_an_accepted_answer_is_saved_after_the_final_check(run_stream, saved_turns):
    answer = make_answer(800)

    run_stream([*answer_events(answer), graph_finished_event(answer)], RecordingChecker())

    assert saved_turns == [("How do I kill a pid?", answer)]


def test_an_answer_withdrawn_by_the_final_check_is_not_saved(run_stream, saved_turns):
    answer = make_answer(1500)

    run_stream(
        [*answer_events(answer), graph_finished_event(answer)],
        RecordingChecker([FINE, BLOCKED]),
    )

    assert saved_turns == []


def test_an_answer_withdrawn_mid_stream_is_not_saved(run_stream, saved_turns):
    answer = make_answer(2300)

    run_stream(
        [*answer_events(answer), graph_finished_event(answer)],
        RecordingChecker([BLOCKED]),
    )

    assert saved_turns == []


def test_a_static_refusal_is_saved_as_the_answer(run_stream, saved_turns):
    refusal = "I can't help with that request."

    run_stream(
        [canned_answer_event(refusal), graph_finished_event(refusal)], RecordingChecker()
    )

    assert saved_turns == [("How do I kill a pid?", refusal)]


def test_a_failing_checker_withdraws_the_answer(run_stream, saved_turns):
    answer = make_answer(800)

    result = run_stream(
        [*answer_events(answer), graph_finished_event(answer)], RecordingChecker(fails=True)
    )

    assert result["finish_reasons"] == ["content_filter"]
    assert saved_turns == []


def test_a_failing_checker_in_the_middle_of_the_stream_withdraws_the_answer(
    run_stream, saved_turns
):
    answer = make_answer(2300)
    checker = RecordingChecker(fails=True)

    result = run_stream([*answer_events(answer), graph_finished_event(answer)], checker)

    assert result["finish_reasons"] == ["content_filter"]
    assert len(checker.texts) == 1
    assert saved_turns == []


def test_a_cancelled_stream_saves_nothing(monkeypatch, saved_turns):
    async def load(session_id, query, user_id):
        return {"short_term_memory": [], "long_term_memory": []}

    async def append_turn(session_id, human_msg, ai_msg):
        saved_turns.append((human_msg, ai_msg))

    answer = make_answer(800)
    monkeypatch.setattr(
        main, "memory_manager", SimpleNamespace(load=load, append_turn=append_turn, may_use_session=anyone, count_guest_question=anyone_may_ask)
    )
    monkeypatch.setattr(
        main, "app_graph", FakeGraph([*answer_events(answer), graph_finished_event(answer)])
    )
    monkeypatch.setattr(main, "guardrail_classifier", RecordingChecker())
    request = main.ChatCompletionRequest(
        model="test", messages=[main.ChatMessage(role="user", content="How do I kill a pid?")]
    )

    http_request = SimpleNamespace(headers={}, client=None)

    async def read_two_chunks_then_disconnect():
        response = await main.chat_completions(request, http_request, user_id=None)
        stream = response.body_iterator
        await stream.__anext__()
        await stream.__anext__()
        await stream.aclose()

    asyncio.run(read_two_chunks_then_disconnect())

    assert saved_turns == []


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


def test_a_chat_in_someone_elses_session_is_refused_before_memory_is_read(monkeypatch):
    async def nobody(session_id, user_id):
        return False

    monkeypatch.setattr(main, "memory_manager", SimpleNamespace(may_use_session=nobody))

    response = TestClient(main.app).post(
        "/v1/chat/completions",
        json={"model": "test", "messages": [{"role": "user", "content": "hello"}]},
    )

    assert response.status_code == 403
