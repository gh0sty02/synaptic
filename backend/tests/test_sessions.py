import asyncio
from collections.abc import Iterator
from types import SimpleNamespace

import asyncpg
import pytest
from fastapi.testclient import TestClient

import agents.nodes.memory_node as memory_node
from auth import optional_user_id
from main import app
from memory.chat_store import Caller, ChatStore

GUEST = {"X-Guest-Id": "guest_1"}


class OnePerCall:
    """ChatStore on a fresh connection pool each call, as TestClient uses a new event loop."""

    def __init__(self, url: str) -> None:
        self.url = url

    def __getattr__(self, name: str):
        async def call(*args):
            pool = await asyncpg.create_pool(self.url, min_size=1, max_size=2)
            try:
                return await getattr(ChatStore(pool), name)(*args)
            finally:
                await pool.close()

        return call


class NoSummaries:
    async def delete_by_session(self, session_id: str) -> None:
        return None


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, postgres_url: str) -> Iterator[TestClient]:
    async def seed() -> None:
        pool = await asyncpg.create_pool(postgres_url)
        await pool.execute("TRUNCATE chats CASCADE")
        store = ChatStore(pool)
        question = await store.save_question("owned", Caller(user_id="user_a"), "about alpha")
        await store.save_answer("owned", question, "answer", "complete", [])
        await store.save_question("visit", Caller(guest_id="guest_1"), "asked as a guest")
        await pool.close()

    asyncio.run(seed())
    manager = SimpleNamespace(chats=OnePerCall(postgres_url), ltm=NoSummaries())
    monkeypatch.setattr(memory_node, "memory_manager", manager)
    yield TestClient(app)
    app.dependency_overrides.clear()


def sign_in_as(user_id: str) -> None:
    app.dependency_overrides[optional_user_id] = lambda: user_id


def test_the_owner_reads_every_message(client: TestClient) -> None:
    sign_in_as("user_a")

    body = client.get("/sessions/owned").json()

    assert body["turn_count"] == 2
    assert [turn["content"] for turn in body["turns"]] == ["about alpha", "answer"]
    assert body["turns"][1]["status"] == "complete"


def test_a_guest_reads_their_own_chat(client: TestClient) -> None:
    assert client.get("/sessions/visit", headers=GUEST).status_code == 200


@pytest.mark.parametrize("method", ["get", "delete"])
@pytest.mark.parametrize("path", ["/sessions/owned", "/sessions/missing"])
def test_someone_elses_chat_and_a_missing_one_look_the_same(client, method, path) -> None:
    response = client.request(method, path, headers=GUEST)

    assert response.status_code == 404
    assert response.json()["detail"] == "Chat not found"


def test_the_owner_can_delete_their_chat(client: TestClient) -> None:
    sign_in_as("user_a")

    assert client.delete("/sessions/owned").status_code == 204
    assert client.get("/sessions/owned").status_code == 404


@pytest.mark.parametrize("path", ["/sessions/visit", "/chats"])
def test_any_signed_in_request_moves_that_browsers_guest_chats(client, path) -> None:
    sign_in_as("user_b")

    response = client.get(path, headers=GUEST)

    assert response.status_code == 200
    assert "asked as a guest" in response.text
    sign_in_as("user_a")
    assert client.get("/sessions/visit").status_code == 404


def test_a_caller_with_no_identity_is_refused(client: TestClient) -> None:
    assert client.get("/sessions/owned").status_code == 400


def test_an_unverified_token_cannot_read_a_chat(client: TestClient) -> None:
    response = client.get("/sessions/owned", headers={"Authorization": "Bearer dummy"})

    assert response.status_code == 401


def test_the_chat_list_holds_only_the_callers_chats(client: TestClient) -> None:
    assert [chat["id"] for chat in client.get("/chats", headers=GUEST).json()["chats"]] == ["visit"]

    sign_in_as("user_a")
    assert [chat["title"] for chat in client.get("/chats").json()["chats"]] == ["about alpha"]
