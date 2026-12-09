import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import agents.nodes.memory_node as memory_node
from main import app
from memory.short_term import ShortTermMemory


class FakeRedis:
    def __init__(self, lists: dict[str, list[str]]) -> None:
        self.lists = lists

    async def lrange(self, key: str, start: int, end: int) -> list[str]:
        return self.lists.get(key, [])


def stored_turn(role: str, content: str) -> str:
    return json.dumps({"role": role, "content": content})


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    fake_redis = FakeRedis(
        {
            "session:alpha:turns": [
                stored_turn("human", "question about alpha"),
                stored_turn("assistant", "answer about alpha"),
            ],
            "session:beta:turns": [
                stored_turn("human", "question about beta"),
            ],
        }
    )
    short_term_memory = ShortTermMemory(fake_redis)
    monkeypatch.setattr(
        memory_node, "memory_manager", SimpleNamespace(stm=short_term_memory)
    )
    return TestClient(app)


def test_returns_the_turns_of_the_requested_session(client: TestClient) -> None:
    response = client.get("/sessions/alpha")

    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == "alpha"
    assert body["turn_count"] == 2
    assert [turn["content"] for turn in body["turns"]] == [
        "question about alpha",
        "answer about alpha",
    ]


def test_does_not_mix_up_two_sessions(client: TestClient) -> None:
    response = client.get("/sessions/beta")

    body = response.json()
    assert body["turn_count"] == 1
    assert body["turns"][0]["content"] == "question about beta"


def test_unknown_session_has_no_turns(client: TestClient) -> None:
    response = client.get("/sessions/does-not-exist")

    assert response.status_code == 200
    assert response.json()["turn_count"] == 0
