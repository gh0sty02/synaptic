from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import main
from auth import optional_user_id, require_internal_key

CHAT_BODY = {"model": "test", "messages": [{"role": "user", "content": "hello"}]}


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
        ("get", "/chats"),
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
