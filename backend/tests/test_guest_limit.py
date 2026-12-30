import asyncio
from types import SimpleNamespace

import pytest
import redis as sync_redis
from fastapi.testclient import TestClient
from langgraph.checkpoint.base import empty_checkpoint

import main
from auth import optional_user_id, require_internal_key
from memory.checkpointer import open_checkpointer
from memory.short_term import GuestLimit, connect_redis

CHAT_BODY = {"model": "test", "messages": [{"role": "user", "content": "hello"}]}


def test_a_guest_gets_two_questions_per_address(redis_url: str) -> None:
    async def scenario() -> None:
        client = connect_redis(redis_url)
        await client.flushdb()
        memory = GuestLimit(client)

        answers = [await memory.count_guest_question("1.2.3.4") for _ in range(3)]

        assert answers == [True, True, False]
        assert await memory.count_guest_question("5.6.7.8")
        assert 0 < await client.ttl("guest:1.2.3.4:questions") <= 86400
        await client.aclose()

    asyncio.run(scenario())


class OwnChats:
    async def taken_by_other(self, chat_id: str, caller: object) -> bool:
        return False

    async def save_question(self, chat_id: str, caller: object, question: str) -> int:
        return 1


class SpentManager:
    """Every guest has used both questions. Records the address it was asked about."""

    def __init__(self) -> None:
        self.addresses: list[str] = []
        self.chats = OwnChats()

    async def count_guest_question(self, address: str) -> bool:
        self.addresses.append(address)
        return False

    async def load(self, session_id: str, query: str, user_id: str | None) -> dict:
        raise RuntimeError("memory reached")


def test_the_third_question_is_refused_before_memory_is_read(monkeypatch) -> None:
    manager = SpentManager()
    monkeypatch.setattr(main, "memory_manager", manager)

    response = TestClient(main.app).post(
        "/v1/chat/completions", json=CHAT_BODY, headers={"X-Client-IP": "1.2.3.4", "X-Guest-Id": "guest_1"}
    )

    assert response.status_code == 429
    # The OpenAI client in Next.js keeps only this shape.
    assert "Sign in" in response.json()["error"]["message"]
    assert manager.addresses == ["1.2.3.4"]


def test_a_signed_in_user_is_not_counted(monkeypatch) -> None:
    manager = SpentManager()
    monkeypatch.setattr(main, "memory_manager", manager)
    main.app.dependency_overrides[optional_user_id] = lambda: "user_a"

    with pytest.raises(RuntimeError, match="memory reached"):
        TestClient(main.app).post("/v1/chat/completions", json=CHAT_BODY)

    assert manager.addresses == []


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("post", "/v1/chat/completions"),
        ("get", "/sessions/s1"),
        ("delete", "/sessions/s1"),
        ("post", "/sessions/claim"),
    ],
)
@pytest.mark.parametrize("headers", [{}, {"X-Internal-Key": "wrong"}])
def test_chat_and_session_endpoints_need_the_shared_key(method, path, headers, monkeypatch) -> None:
    def forbidden(token: str) -> str:
        raise AssertionError("the token must not be checked without the key")

    del main.app.dependency_overrides[require_internal_key]
    monkeypatch.setattr(main.app.state, "internal_api_key", "the-key")
    monkeypatch.setattr(main.app.state, "token_verifier", SimpleNamespace(user_id=forbidden))

    response = TestClient(main.app).request(
        method,
        path,
        headers={**headers, "Authorization": "Bearer token"},
        **({"json": CHAT_BODY} if "chat" in path else {}),
    )

    assert response.status_code == 401


@pytest.mark.parametrize("configured", ["the-key", None])
def test_the_shared_key_check(configured, monkeypatch) -> None:
    monkeypatch.setattr(main.app.state, "internal_api_key", configured)
    request = SimpleNamespace(app=main.app)

    if configured:
        require_internal_key(request, x_internal_key="the-key")
        return
    with pytest.raises(main.HTTPException):
        require_internal_key(request, x_internal_key="the-key")


def test_every_checkpoint_key_expires(redis_url: str) -> None:
    client = sync_redis.Redis.from_url(redis_url, decode_responses=True)
    client.flushdb()

    async def scenario() -> None:
        async with open_checkpointer(redis_url) as saver:
            await saver.asetup()
            config = {"configurable": {"thread_id": "s1", "checkpoint_ns": ""}}
            saved = await saver.aput(config, empty_checkpoint(), {}, {})
            await saver.aput_writes(saved, [("channel", "value")], "task")

    asyncio.run(scenario())

    keys = [key for key in client.scan_iter("*") if ":s1:" in key]
    assert keys
    assert {key: client.ttl(key) for key in keys if client.ttl(key) <= 0} == {}
