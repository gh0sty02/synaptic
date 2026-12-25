import pytest

from agents.graph import graph_builder, route_query


def test_route_query_sends_blocked_intent_to_refusal():
    assert route_query({"intent": "blocked"}) == "blocked"


@pytest.mark.parametrize(
    ("intent", "expected_node"),
    [
        ("rag", "rag_agent"),
        ("memory", "memory_agent"),
        ("multi", "orchestrator"),
    ],
)
def test_route_query_keeps_the_other_intents(intent, expected_node):
    assert route_query({"intent": intent}) == expected_node


def test_triage_has_a_path_to_the_refusal_node():
    edges = graph_builder.compile().get_graph().edges

    assert any(edge.source == "triage" and edge.target == "blocked" for edge in edges)


def test_the_graph_no_longer_saves_memory_itself():
    nodes = graph_builder.compile().get_graph().nodes

    assert "writer_node" not in nodes
