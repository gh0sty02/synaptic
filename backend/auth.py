"""Who is calling: a signed-in user, identified only by a Clerk session token, or a guest."""

import hmac
from collections.abc import Callable
from typing import Any

import jwt
from fastapi import Depends, Header, HTTPException, Request

from memory.chat_store import Caller
from settings import AuthSettings

BEARER_PREFIX = "Bearer "
KEY_CACHE_SECONDS = 3600


class InvalidTokenError(Exception):
    """The token cannot be trusted. The message never contains the token."""


class TokenVerifier:
    def __init__(
        self, signing_key_for: Callable[[str], Any], authorized_parties: frozenset[str]
    ) -> None:
        self._signing_key_for = signing_key_for
        self._authorized_parties = authorized_parties

    def user_id(self, token: str) -> str:
        try:
            claims = jwt.decode(
                token,
                self._signing_key_for(token),
                algorithms=["RS256"],
                options={"require": ["exp", "nbf", "sub"]},
            )
        except jwt.PyJWTError as error:
            raise InvalidTokenError(type(error).__name__) from error

        # Clerk leaves azp out when the request that made the token had no origin.
        authorized_party = claims.get("azp")
        if authorized_party is not None and authorized_party not in self._authorized_parties:
            raise InvalidTokenError("the token was made for another origin")
        if not claims["sub"]:
            raise InvalidTokenError("the token names no user")
        return claims["sub"]


def build_token_verifier(settings: AuthSettings | None) -> TokenVerifier | None:
    if settings is None:
        return None
    keys = jwt.PyJWKClient(settings.jwks_url, lifespan=KEY_CACHE_SECONDS, timeout=10)
    return TokenVerifier(
        signing_key_for=lambda token: keys.get_signing_key_from_jwt(token).key,
        authorized_parties=settings.authorized_parties,
    )


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Sign-in could not be verified",
        headers={"WWW-Authenticate": "Bearer"},
    )


def optional_user_id(
    request: Request, authorization: str | None = Header(default=None)
) -> str | None:
    """None means a guest. A token that fails the check is refused, never downgraded to a guest.

    A plain function, so FastAPI runs it in a thread and a key fetch cannot block the event loop.
    """
    if authorization is None:
        return None

    verifier: TokenVerifier | None = request.app.state.token_verifier
    if verifier is None or not authorization.startswith(BEARER_PREFIX):
        raise _unauthorized()

    try:
        return verifier.user_id(authorization.removeprefix(BEARER_PREFIX))
    except InvalidTokenError as error:
        raise _unauthorized() from error


def require_internal_key(
    request: Request, x_internal_key: str | None = Header(default=None)
) -> None:
    """Let in only the Next.js server, so the client address it sends can be believed."""
    expected: str | None = request.app.state.internal_api_key
    if expected is None or x_internal_key is None:
        raise HTTPException(status_code=401, detail="Not allowed")
    if not hmac.compare_digest(x_internal_key.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Not allowed")


def require_admin(request: Request, user_id: str | None = Depends(optional_user_id)) -> None:
    if user_id is None:
        raise _unauthorized()
    if user_id not in request.app.state.admin_user_ids:
        raise HTTPException(status_code=403, detail="Admins only")


def identify_caller(
    user_id: str | None = Depends(optional_user_id),
    x_guest_id: str | None = Header(default=None),
) -> Caller:
    """The signed-in user, else the guest. Believed only behind the shared key."""
    if user_id is not None:
        return Caller(user_id=user_id)
    if x_guest_id:
        return Caller(guest_id=x_guest_id)
    raise HTTPException(status_code=400, detail="Missing guest ID")
