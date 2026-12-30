"""The answer must reach the graph's event stream token by token."""

import asyncio
from typing import Any

from langchain_core.documents import Document
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph

from agents.nodes import orchestrator, rag_agent
from agents.state import SynapticState
from chain import rag_chain

ANSWER = "Use reversed on the list"


def fake_model() -> GenericFakeChatModel:
    return GenericFakeChatModel(messages=iter([AIMessage(content=ANSWER)]))


async def answer_tokens(node: Any) -> list[str]:
    """Run one node in a graph and collect what main.py would stream."""
    builder = StateGraph(SynapticState)
    builder.add_node("answer", node)
    builder.add_edge(START, "answer")
    builder.add_edge("answer", END)

    return [
        event["data"]["chunk"].content
        async for event in builder.compile().astream_events(
            {
                "query": "q",
                "session_id": "s1",
                "user_id": None,
                "short_term_memory": [],
                "long_term_memory": [],
            },
            version="v2",
        )
        if event["event"] == "on_chat_model_stream"
        and "final_answer" in event.get("tags", [])
    ]


def test_the_rag_answer_streams(monkeypatch: Any) -> None:
    async def condense(question: str, memory: str) -> str:
        return question

    monkeypatch.setattr(rag_chain, "condense_query", condense)
    monkeypatch.setattr(rag_chain, "main_llm", fake_model())
    chain = rag_chain.RagChain.__new__(rag_chain.RagChain)
    chain.retriever = RunnableLambda(lambda _: [Document(page_content="reversed()")])
    chain.prompt = chain._build_prompt()
    monkeypatch.setattr(rag_agent, "rag_chain", chain.build())

    tokens = asyncio.run(answer_tokens(rag_agent.rag_agent))

    assert len(tokens) > 1
    assert "".join(tokens) == ANSWER


def test_the_merged_answer_streams(monkeypatch: Any) -> None:
    class NoMemory:
        async def load(self, **kwargs: Any) -> dict[str, list[Any]]:
            return {"short_term_memory": [], "long_term_memory": []}

    async def condense(question: str, memory: str) -> str:
        return question

    monkeypatch.setattr(orchestrator, "memory_manager", NoMemory())
    monkeypatch.setattr(orchestrator, "condense_query", condense)
    monkeypatch.setattr(orchestrator, "main_llm", fake_model())
    monkeypatch.setattr(rag_agent, "retriever", RunnableLambda(lambda _: []))

    tokens = asyncio.run(answer_tokens(orchestrator.orchestrator_node))

    assert len(tokens) > 1
    assert "".join(tokens) == ANSWER
