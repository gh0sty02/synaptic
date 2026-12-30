"""Each classifier prompt must show the model the JSON shape the parser reads."""

import re

import pytest

from guardrails import classifier


@pytest.mark.parametrize(
    "prompt", [classifier.GUARDRAIL_INPUT_PROMPT, classifier.GUARDRAIL_OUTPUT_PROMPT]
)
def test_the_prompt_shows_both_a_pass_and_a_block_the_parser_accepts(prompt: str) -> None:
    examples = re.findall(r'\{"blocked".*?\}', prompt)

    verdicts = [classifier.guardrail_classifier._parse(example) for example in examples]

    assert {verdict.blocked for verdict in verdicts} == {True, False}
