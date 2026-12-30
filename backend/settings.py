import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache

from dotenv import load_dotenv

REQUIRED_NAMES = ("LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "CONN_STR")
JUDGE_NAMES = ("EVAL_MODEL", "EVAL_MODEL_BASE_URL", "EVAL_MODEL_API_KEY")
ALLOWED_DATABASE_SCHEMES = ("postgresql", "postgres")
AUTH_NAMES = ("CLERK_JWKS_URL", "CLERK_AUTHORIZED_PARTIES")
MIN_INTERNAL_KEY_LENGTH = 32


class SettingsError(ValueError):
    """Settings are missing or invalid. The message never contains a secret."""


@dataclass(frozen=True)
class ModelEndpoint:
    model: str
    base_url: str
    api_key: str


@dataclass(frozen=True)
class AuthSettings:
    jwks_url: str
    authorized_parties: frozenset[str]


@dataclass(frozen=True)
class Settings:
    database_url: str
    llm: ModelEndpoint
    judge: ModelEndpoint | None
    auth: AuthSettings | None
    internal_api_key: str | None
    admin_user_ids: frozenset[str]


def _present_value(environment: Mapping[str, str], name: str) -> str | None:
    value = environment.get(name, "").strip()
    return value or None


def _missing_names(environment: Mapping[str, str], names: tuple[str, ...]) -> list[str]:
    return [name for name in names if _present_value(environment, name) is None]


def _database_address_problem(address: str) -> str | None:
    scheme, separator, _ = address.partition("://")
    if separator and scheme in ALLOWED_DATABASE_SCHEMES:
        return None
    found = f"scheme '{scheme}'" if separator else "no scheme"
    return f"CONN_STR must start with postgresql:// or postgres://, but has {found}"


def _endpoint(
    environment: Mapping[str, str], model_name: str, base_url_name: str, api_key_name: str
) -> ModelEndpoint:
    return ModelEndpoint(
        model=environment[model_name].strip(),
        base_url=environment[base_url_name].strip(),
        api_key=environment[api_key_name].strip(),
    )


def _auth_problems(environment: Mapping[str, str]) -> list[str]:
    missing_names = _missing_names(environment, AUTH_NAMES)
    if len(missing_names) == len(AUTH_NAMES):
        return []
    if missing_names:
        return [f"{', '.join(missing_names)} missing while other sign-in values are set"]
    if not environment["CLERK_JWKS_URL"].strip().startswith("https://"):
        return ["CLERK_JWKS_URL must start with https://"]
    return []


def _comma_separated(value: str) -> frozenset[str]:
    return frozenset(item.strip() for item in value.split(",") if item.strip())


def _auth(environment: Mapping[str, str]) -> AuthSettings | None:
    if _missing_names(environment, AUTH_NAMES):
        return None
    return AuthSettings(
        jwks_url=environment["CLERK_JWKS_URL"].strip(),
        authorized_parties=_comma_separated(environment["CLERK_AUTHORIZED_PARTIES"]),
    )


def load_settings(environment: Mapping[str, str]) -> Settings:
    problems = [f"{name} is missing" for name in _missing_names(environment, REQUIRED_NAMES)]

    database_address = _present_value(environment, "CONN_STR")
    if database_address is not None:
        address_problem = _database_address_problem(database_address)
        if address_problem is not None:
            problems.append(address_problem)

    missing_judge_names = _missing_names(environment, JUDGE_NAMES)
    judge_is_partly_set = 0 < len(missing_judge_names) < len(JUDGE_NAMES)
    if judge_is_partly_set:
        problems.append(
            f"{', '.join(missing_judge_names)} missing while other evaluation values are set. "
            f"Set all of {', '.join(JUDGE_NAMES)} or none of them"
        )

    problems += _auth_problems(environment)

    internal_api_key = _present_value(environment, "INTERNAL_API_KEY")
    if internal_api_key is not None and len(internal_api_key) < MIN_INTERNAL_KEY_LENGTH:
        problems.append(f"INTERNAL_API_KEY must be at least {MIN_INTERNAL_KEY_LENGTH} characters")

    if problems:
        raise SettingsError("Invalid settings: " + "; ".join(problems))

    judge = None
    if not missing_judge_names:
        judge = _endpoint(environment, *JUDGE_NAMES)

    return Settings(
        database_url=environment["CONN_STR"].strip(),
        llm=_endpoint(environment, "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY"),
        judge=judge,
        auth=_auth(environment),
        internal_api_key=internal_api_key,
        admin_user_ids=_comma_separated(environment.get("ADMIN_USER_IDS", "")),
    )


def require_judge(settings: Settings) -> ModelEndpoint:
    if settings.judge is None:
        raise SettingsError(
            f"Evaluation needs {', '.join(JUDGE_NAMES)}. Set them in .env and run again"
        )
    return settings.judge


@cache
def get_settings() -> Settings:
    load_dotenv()
    return load_settings(os.environ)
