import pytest
from fastapi.testclient import TestClient

from auth import optional_user_id
from main import app

ADMIN_ENDPOINTS = [("get", "/metrics"), ("post", "/ingest")]


@pytest.fixture(autouse=True)
def admins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.state, "admin_user_ids", frozenset({"user_admin"}))


def call(method: str, path: str, user_id: str | None):
    app.dependency_overrides[optional_user_id] = lambda: user_id
    # An invalid body: a caller who gets past the check sees 422 and nothing is ingested.
    body = {"json": {"limit": "not-a-number"}} if method == "post" else {}
    return TestClient(app).request(method, path, **body)


@pytest.mark.parametrize(("method", "path"), ADMIN_ENDPOINTS)
def test_a_guest_is_asked_to_sign_in(method: str, path: str) -> None:
    assert call(method, path, None).status_code == 401


@pytest.mark.parametrize(("method", "path"), ADMIN_ENDPOINTS)
def test_a_user_who_is_not_an_admin_is_refused(method: str, path: str) -> None:
    assert call(method, path, "user_b").status_code == 403


def test_an_admin_reads_the_metrics() -> None:
    assert call("get", "/metrics", "user_admin").status_code == 200


def test_nobody_is_an_admin_when_none_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app.state, "admin_user_ids", frozenset())

    assert call("get", "/metrics", "user_admin").status_code == 403
