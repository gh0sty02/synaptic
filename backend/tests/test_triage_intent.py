import pytest
from pydantic import ValidationError

from agents.nodes.triage import TriageOutput


@pytest.mark.parametrize("intent", ["rag", "memory", "multi", "blocked"])
def test_accepts_each_supported_intent(intent):
    output = TriageOutput.model_validate_json(f'{{"intent": "{intent}", "metadata_filters": {{}}}}')

    assert output.intent == intent


@pytest.mark.parametrize("intent", ["", "RAG", "refuse", "unknown"])
def test_rejects_an_intent_the_graph_does_not_route(intent):
    with pytest.raises(ValidationError):
        TriageOutput.model_validate_json(f'{{"intent": "{intent}", "metadata_filters": {{}}}}')
