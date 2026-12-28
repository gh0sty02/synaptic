import asyncio

import pytest

from agents.nodes.blocked_node import blocked_node
from guardrails import classifier, heuristics


class NoModel:
    async def ainvoke(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("a greeting must not cost a model call")


@pytest.mark.parametrize(
    "query", ["Hi", "hello!", "  Hey there ", "hiii", "Good morning.", "yo"]
)
def test_a_greeting_gets_a_friendly_reply_without_a_model_call(
    query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(classifier, "utility_llm", NoModel())

    verdict = asyncio.run(classifier.guardrail_classifier.check_input(query, {}))
    answer = asyncio.run(blocked_node({"guardrail_verdict": verdict.model_dump()}))

    assert answer["final_answer"].startswith("Hi!")


@pytest.mark.parametrize(
    "query",
    [
        "Hi, how do I reverse a list in Python?",
        "hello world in Rust",
        "What does yield do?",
        "history of HTTP",
    ],
)
def test_a_question_is_not_mistaken_for_a_greeting(query: str) -> None:
    assert heuristics.check(query) is None


@pytest.mark.parametrize(
    "category", ["injection", "off_topic", "harmful", "classifier_error", "greeting"]
)
def test_replies_use_plain_dashes(category: str) -> None:
    answer = asyncio.run(blocked_node({"guardrail_verdict": {"category": category}}))

    assert "\u2014" not in answer["final_answer"]
