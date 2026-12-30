from pathlib import Path

import pytest
import yaml

from settings import SettingsError, load_settings, require_judge

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

REQUIRED_ENVIRONMENT = {
    "LLM_MODEL": "answer-model",
    "LLM_BASE_URL": "http://llm.test/v1",
    "LLM_API_KEY": "answer-key",
    "CONN_STR": "postgresql://user:secret-password@db:5432/app",
}

JUDGE_ENVIRONMENT = {
    "EVAL_MODEL": "judge-model",
    "EVAL_MODEL_BASE_URL": "http://judge.test/v1",
    "EVAL_MODEL_API_KEY": "judge-key",
}


def test_loads_the_required_values() -> None:
    settings = load_settings(REQUIRED_ENVIRONMENT)

    assert settings.database_url == "postgresql://user:secret-password@db:5432/app"
    assert settings.llm.model == "answer-model"
    assert settings.llm.base_url == "http://llm.test/v1"
    assert settings.llm.api_key == "answer-key"


def test_judge_model_is_optional() -> None:
    settings = load_settings(REQUIRED_ENVIRONMENT)

    assert settings.judge is None


def test_loads_the_judge_model_when_all_its_values_are_set() -> None:
    settings = load_settings({**REQUIRED_ENVIRONMENT, **JUDGE_ENVIRONMENT})

    assert settings.judge is not None
    assert settings.judge.model == "judge-model"
    assert settings.judge.base_url == "http://judge.test/v1"
    assert settings.judge.api_key == "judge-key"


def test_accepts_the_short_postgres_scheme() -> None:
    environment = {**REQUIRED_ENVIRONMENT, "CONN_STR": "postgres://user:pw@db/app"}

    settings = load_settings(environment)

    assert settings.database_url == "postgres://user:pw@db/app"


def test_rejects_a_database_address_with_a_driver_suffix() -> None:
    environment = {
        **REQUIRED_ENVIRONMENT,
        "CONN_STR": "postgresql+psycopg://user:secret-password@db:5432/app",
    }

    with pytest.raises(SettingsError) as error:
        load_settings(environment)

    message = str(error.value)
    assert "CONN_STR" in message
    assert "postgresql+psycopg" in message
    assert "secret-password" not in message


def test_reports_every_missing_value_at_once() -> None:
    with pytest.raises(SettingsError) as error:
        load_settings({})

    message = str(error.value)
    for name in ("LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY", "CONN_STR"):
        assert name in message


def test_treats_an_empty_value_as_missing() -> None:
    environment = {**REQUIRED_ENVIRONMENT, "LLM_API_KEY": "   "}

    with pytest.raises(SettingsError) as error:
        load_settings(environment)

    assert "LLM_API_KEY" in str(error.value)


def test_rejects_a_partly_configured_judge_model() -> None:
    environment = {**REQUIRED_ENVIRONMENT, "EVAL_MODEL": "judge-model"}

    with pytest.raises(SettingsError) as error:
        load_settings(environment)

    message = str(error.value)
    assert "EVAL_MODEL_BASE_URL" in message
    assert "EVAL_MODEL_API_KEY" in message


def test_asking_for_a_missing_judge_model_lists_what_to_set() -> None:
    settings = load_settings(REQUIRED_ENVIRONMENT)

    with pytest.raises(SettingsError) as error:
        require_judge(settings)

    message = str(error.value)
    for name in JUDGE_ENVIRONMENT:
        assert name in message


def test_asking_for_a_configured_judge_model_returns_it() -> None:
    settings = load_settings({**REQUIRED_ENVIRONMENT, **JUDGE_ENVIRONMENT})

    assert require_judge(settings).model == "judge-model"


def test_the_docker_compose_database_address_is_accepted() -> None:
    compose = yaml.safe_load((REPOSITORY_ROOT / "docker-compose.yml").read_text())
    compose_address = compose["services"]["backend"]["environment"]["CONN_STR"]

    settings = load_settings({**REQUIRED_ENVIRONMENT, "CONN_STR": compose_address})

    assert settings.database_url == compose_address


AUTH_ENVIRONMENT = {
    "CLERK_JWKS_URL": "https://example.clerk.accounts.dev/.well-known/jwks.json",
    "CLERK_AUTHORIZED_PARTIES": "http://localhost:3000, https://app.example.com",
}


def test_sign_in_is_optional() -> None:
    assert load_settings(REQUIRED_ENVIRONMENT).auth is None


def test_loads_the_sign_in_values() -> None:
    auth = load_settings({**REQUIRED_ENVIRONMENT, **AUTH_ENVIRONMENT}).auth

    assert auth is not None
    assert auth.jwks_url == AUTH_ENVIRONMENT["CLERK_JWKS_URL"]
    assert auth.authorized_parties == frozenset(
        {"http://localhost:3000", "https://app.example.com"}
    )


@pytest.mark.parametrize("missing", list(AUTH_ENVIRONMENT))
def test_rejects_sign_in_values_that_are_only_partly_set(missing: str) -> None:
    environment = {**REQUIRED_ENVIRONMENT, **AUTH_ENVIRONMENT}
    del environment[missing]

    with pytest.raises(SettingsError, match=missing):
        load_settings(environment)


def test_rejects_a_key_address_without_https() -> None:
    environment = {
        **REQUIRED_ENVIRONMENT,
        **AUTH_ENVIRONMENT,
        "CLERK_JWKS_URL": "http://example.test/.well-known/jwks.json",
    }

    with pytest.raises(SettingsError, match="https"):
        load_settings(environment)


def test_loads_the_shared_key_when_set() -> None:
    assert load_settings(REQUIRED_ENVIRONMENT).internal_api_key is None

    settings = load_settings({**REQUIRED_ENVIRONMENT, "INTERNAL_API_KEY": "k" * 32})

    assert settings.internal_api_key == "k" * 32


def test_rejects_a_short_shared_key_without_printing_it() -> None:
    with pytest.raises(SettingsError, match="INTERNAL_API_KEY") as error:
        load_settings({**REQUIRED_ENVIRONMENT, "INTERNAL_API_KEY": "short-secret"})

    assert "short-secret" not in str(error.value)


def test_loads_the_admin_user_ids() -> None:
    assert load_settings(REQUIRED_ENVIRONMENT).admin_user_ids == frozenset()

    settings = load_settings({**REQUIRED_ENVIRONMENT, "ADMIN_USER_IDS": "user_1, user_2,"})

    assert settings.admin_user_ids == frozenset({"user_1", "user_2"})
