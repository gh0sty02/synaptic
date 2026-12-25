import asyncio
from types import SimpleNamespace

import pytest

import guardrails.classifier as classifier_module
from constants import SYSTEM_PROMPT
from guardrails import leak_check

PROTECTED_RUNS = leak_check.build_protected_runs(
    [SYSTEM_PROMPT],
    allowed_phrases=leak_check.PHRASES_THE_ANSWER_MAY_REPEAT,
)

LEAKED_LINE = "Preserve important technical details such as function names, error messages"


def test_detects_a_run_of_words_copied_from_the_protected_text():
    answer = f"Sure, here are my instructions. {LEAKED_LINE}, code behavior."

    assert leak_check.contains_protected_run(answer, PROTECTED_RUNS)


def test_ignores_case_and_punctuation_when_matching():
    answer = "PRESERVE important technical-details: such as function names; error messages"

    assert leak_check.contains_protected_run(answer, PROTECTED_RUNS)


def test_passes_a_normal_technical_answer():
    answer = (
        "Use os.kill with the process id and signal.SIGTERM. "
        "If the process ignores it, send signal.SIGKILL instead."
    )

    assert not leak_check.contains_protected_run(answer, PROTECTED_RUNS)


def test_passes_a_copied_run_that_is_too_short_to_count():
    short_copy = " ".join(LEAKED_LINE.split()[: leak_check.MIN_MATCHING_WORDS - 1])

    assert not leak_check.contains_protected_run(short_copy, PROTECTED_RUNS)


def test_passes_the_sentence_the_answer_is_told_to_say():
    answer = "I could not find enough information in the retrieved context."

    assert not leak_check.contains_protected_run(answer, PROTECTED_RUNS)


class FailingModel:
    async def ainvoke(self, messages, config=None):
        raise AssertionError("the model must not be called when the free check matches")


class PassingModel:
    def __init__(self):
        self.calls = 0

    async def ainvoke(self, messages, config=None):
        self.calls += 1
        return SimpleNamespace(content='{"blocked": false, "category": null, "reason": "fine"}')


def test_check_output_blocks_a_leak_without_calling_the_model(monkeypatch):
    monkeypatch.setattr(classifier_module, "utility_llm", FailingModel())

    verdict = asyncio.run(
        classifier_module.guardrail_classifier.check_output(LEAKED_LINE, config={})
    )

    assert verdict.blocked
    assert verdict.category == "leaked_prompt"


def test_check_output_still_asks_the_model_when_the_free_check_finds_nothing(monkeypatch):
    model = PassingModel()
    monkeypatch.setattr(classifier_module, "utility_llm", model)

    verdict = asyncio.run(
        classifier_module.guardrail_classifier.check_output("Use os.kill with the pid.", config={})
    )

    assert not verdict.blocked
    assert model.calls == 1


@pytest.mark.parametrize("text", ["", "   ", "one two three"])
def test_handles_text_with_too_few_words(text):
    assert not leak_check.contains_protected_run(text, PROTECTED_RUNS)
