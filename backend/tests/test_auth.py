import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from auth import InvalidTokenError, TokenVerifier, build_token_verifier, optional_user_id
from settings import AuthSettings

FRONTEND_ORIGIN = "http://localhost:3000"
CLERK_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(key: Any = CLERK_KEY, without: str | None = None, **changes: Any) -> str:
    now = int(time.time())
    claims = {
        "sub": "user_b",
        "azp": FRONTEND_ORIGIN,
        "nbf": now - 10,
        "exp": now + 60,
        **changes,
    }
    if without:
        del claims[without]
    return jwt.encode(claims, key, algorithm="RS256")


def make_verifier() -> TokenVerifier:
    return TokenVerifier(
        signing_key_for=lambda token: CLERK_KEY.public_key(),
        authorized_parties=frozenset({FRONTEND_ORIGIN}),
    )


def test_returns_the_user_id_from_a_valid_token() -> None:
    assert make_verifier().user_id(make_token()) == "user_b"


def test_accepts_a_token_without_an_authorized_party() -> None:
    assert make_verifier().user_id(make_token(without="azp")) == "user_b"


@pytest.mark.parametrize(
    "token",
    [
        pytest.param(make_token(exp=int(time.time()) - 60), id="expired"),
        pytest.param(make_token(nbf=int(time.time()) + 600), id="not-yet-valid"),
        pytest.param(make_token(key=OTHER_KEY), id="wrong-signing-key"),
        pytest.param(make_token(azp="http://evil.example"), id="wrong-origin"),
        pytest.param(make_token(without="exp"), id="no-expiry"),
        pytest.param(make_token(without="nbf"), id="no-not-before"),
        pytest.param(make_token(without="sub"), id="no-subject"),
        pytest.param(make_token(sub=""), id="empty-subject"),
        pytest.param(jwt.encode({"sub": "user_a"}, "a" * 32, algorithm="HS256"), id="hs256"),
        pytest.param("not-a-token", id="garbage"),
    ],
)
def test_rejects_a_bad_token(token: str) -> None:
    with pytest.raises(InvalidTokenError):
        make_verifier().user_id(token)


def test_rejects_the_token_when_the_signing_key_cannot_be_fetched() -> None:
    def unreachable(token: str) -> Any:
        raise jwt.PyJWKClientConnectionError("Clerk did not answer")

    verifier = TokenVerifier(unreachable, frozenset({FRONTEND_ORIGIN}))

    with pytest.raises(InvalidTokenError):
        verifier.user_id(make_token())


def client_for(verifier: TokenVerifier | None) -> TestClient:
    app = FastAPI()

    @app.get("/who")
    def who(user_id: str | None = Depends(optional_user_id)) -> dict[str, str | None]:
        return {"user_id": user_id}

    app.state.token_verifier = verifier
    return TestClient(app)


def test_a_request_without_a_token_is_a_guest() -> None:
    response = client_for(make_verifier()).get("/who")

    assert response.json() == {"user_id": None}


def test_identity_comes_only_from_the_token() -> None:
    response = client_for(make_verifier()).get(
        "/who?user_id=user_a",
        headers={"Authorization": f"Bearer {make_token()}", "X-User-Id": "user_a"},
    )

    assert response.json() == {"user_id": "user_b"}


@pytest.mark.parametrize(
    "header", ["Bearer dummy", "Bearer ", "Basic abc", "", make_token()]
)
def test_a_bad_authorization_header_is_refused_and_not_treated_as_a_guest(header: str) -> None:
    response = client_for(make_verifier()).get("/who", headers={"Authorization": header})

    assert response.status_code == 401


def test_a_token_is_refused_when_sign_in_is_not_configured() -> None:
    response = client_for(None).get("/who", headers={"Authorization": f"Bearer {make_token()}"})

    assert response.status_code == 401


def test_no_verifier_is_built_when_sign_in_is_not_configured() -> None:
    assert build_token_verifier(None) is None


def test_the_built_verifier_refuses_a_token_that_is_not_a_token() -> None:
    settings = AuthSettings(
        jwks_url="https://clerk.invalid/.well-known/jwks.json",
        authorized_parties=frozenset({FRONTEND_ORIGIN}),
    )
    verifier = build_token_verifier(settings)

    assert verifier is not None
    with pytest.raises(InvalidTokenError):
        verifier.user_id("not-a-token")
