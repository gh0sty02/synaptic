from pathlib import Path

import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
CHAT_PROXY = REPOSITORY_ROOT / "frontend" / "app" / "api" / "chat" / "route.ts"
CHAT_CONTAINER = REPOSITORY_ROOT / "frontend" / "components" / "ui" / "chat-container.tsx"


def load_compose() -> dict:
    return yaml.safe_load((REPOSITORY_ROOT / "docker-compose.yml").read_text())


def test_the_frontend_container_is_told_where_the_backend_is() -> None:
    compose = load_compose()
    published_backend_port = compose["services"]["backend"]["ports"][0].split(":")[1]

    frontend_environment = compose["services"]["frontend"]["environment"]

    assert frontend_environment["FASTAPI_URL"] == f"http://backend:{published_backend_port}"


def test_the_chat_proxy_reads_the_address_that_compose_sets() -> None:
    assert "process.env.FASTAPI_URL" in CHAT_PROXY.read_text()


def test_the_browser_only_talks_to_the_frontend_proxy() -> None:
    chat_container = CHAT_CONTAINER.read_text()

    assert "localhost:8000" not in chat_container
    assert "fetch('/api/chat'" in chat_container
