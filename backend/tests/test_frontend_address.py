from pathlib import Path

import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
CHAT_PROXY = REPOSITORY_ROOT / "frontend" / "app" / "api" / "chat" / "route.ts"
BACKEND_CLIENT = REPOSITORY_ROOT / "frontend" / "lib" / "backend.ts"
CHAT_CONTAINER = REPOSITORY_ROOT / "frontend" / "components" / "ui" / "chat-container.tsx"


def load_compose() -> dict:
    return yaml.safe_load((REPOSITORY_ROOT / "docker-compose.yml").read_text())


def test_the_frontend_container_is_told_where_the_backend_is() -> None:
    compose = load_compose()
    published_backend_port = compose["services"]["backend"]["ports"][0].split(":")[1]

    frontend_environment = compose["services"]["frontend"]["environment"]

    assert frontend_environment["FASTAPI_URL"] == f"http://backend:{published_backend_port}"


def test_the_chat_proxy_reads_the_address_that_compose_sets() -> None:
    assert "process.env.FASTAPI_URL" in BACKEND_CLIENT.read_text()
    assert "BACKEND_URL" in CHAT_PROXY.read_text()


def test_the_browser_only_talks_to_the_frontend_proxy() -> None:
    chat_container = CHAT_CONTAINER.read_text()

    assert "localhost:8000" not in chat_container
    assert "fetch('/api/chat'" in chat_container


def test_the_frontend_container_gets_its_sign_in_values() -> None:
    frontend = load_compose()["services"]["frontend"]
    public_key = "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY"

    assert frontend["environment"]["INTERNAL_API_KEY"] == "${INTERNAL_API_KEY:-}"
    assert frontend["environment"]["CLERK_SECRET_KEY"] == "${CLERK_SECRET_KEY:-}"
    # The public key is written into the browser code, so the build needs it.
    assert frontend["build"]["args"][public_key] == f"${{{public_key}:-}}"
    assert f"ARG {public_key}" in (REPOSITORY_ROOT / "frontend" / "Dockerfile").read_text()


def test_the_frontend_image_holds_no_env_file() -> None:
    ignored = (REPOSITORY_ROOT / "frontend" / ".dockerignore").read_text().split()

    assert ".env*" in ignored
