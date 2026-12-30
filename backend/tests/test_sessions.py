import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

import agents.nodes.memory_node as memory_node
from auth import optional_user_id
from main import app
from memory.manager import MemoryManager
from memory.short_term import ShortTermMemory


class FakeRedis:
    def __init__(self, lists: dict[str, list[str]]) -> None:
        self.lists = lists
        self.hashes = {"session:owned:meta": {"owner": "user_a"}}

    async def lrange(self, key: str, start: int, end: int) -> list[str]:
        return self.lists.get(key, [])

    async def hsetnx(self, key: str, field: str, value: str) -> None:
        self.hashes.setdefault(key, {}).setdefault(field, value)

    async def hget(self, key: str, field: str) -> str | None:
        return self.hashes.get(key, {}).get(field)

    async def expire(self, key: str, seconds: int) -> None:
        return None


def stored_turn(role: str, content: str) -> str:
    return json.dumps({"role": role, "content": content})


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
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
        memory_node, "memory_manager", MemoryManager(short_term_memory, None, None)
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


def sign_in_as(user_id: str) -> None:
    app.dependency_overrides[optional_user_id] = lambda: user_id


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


@pytest.mark.parametrize("method", ["get", "delete"])
def test_a_guest_cannot_reach_an_owned_session(client: TestClient, method: str) -> None:
    assert client.request(method, "/sessions/owned").status_code == 403


@pytest.mark.parametrize("method", ["get", "delete"])
def test_another_user_cannot_reach_an_owned_session(client: TestClient, method: str) -> None:
    sign_in_as("user_b")

    assert client.request(method, "/sessions/owned").status_code == 403


def test_the_owner_can_read_the_session(client: TestClient) -> None:
    sign_in_as("user_a")

    assert client.get("/sessions/owned").status_code == 200


def test_a_signed_in_user_claims_a_guest_session(client: TestClient) -> None:
    sign_in_as("user_b")

    assert client.post("/sessions/alpha/claim").status_code == 204

    sign_in_as("user_a")
    assert client.get("/sessions/alpha").status_code == 403


def test_a_guest_cannot_claim_a_session(client: TestClient) -> None:
    assert client.post("/sessions/alpha/claim").status_code == 401


def test_an_unverified_token_cannot_read_a_session(client: TestClient) -> None:
    response = client.get("/sessions/alpha", headers={"Authorization": "Bearer dummy"})

    assert response.status_code == 401
