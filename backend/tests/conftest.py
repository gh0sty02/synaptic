import asyncio
import os
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import asyncpg
import pytest
import redis

MODULE_DIRECTORY = Path(os.environ.get("REDIS_MODULES_DIR", "/usr/lib/redis/modules"))
NEEDED_MODULES = ("redisearch.so", "rejson.so")


def _module_arguments() -> list[str]:
    arguments: list[str] = []
    for module_file in NEEDED_MODULES:
        module_path = MODULE_DIRECTORY / module_file
        if module_path.exists():
            arguments += ["--loadmodule", str(module_path)]
    return arguments


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_until_ready(url: str, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if redis.Redis.from_url(url).ping():
                return
        except redis.ConnectionError:
            time.sleep(0.1)
    raise RuntimeError(f"Redis at {url} did not answer within {seconds} seconds")


@pytest.fixture(scope="session")
def redis_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    configured_url = os.environ.get("TEST_REDIS_URL")
    if configured_url:
        yield configured_url
        return

    server_program = shutil.which("redis-server")
    if server_program is None:
        pytest.skip("Set TEST_REDIS_URL or install redis-server 8 to run the Redis tests")

    port = _free_port()
    data_directory: Path = tmp_path_factory.mktemp("redis")
    server = subprocess.Popen(
        [
            server_program,
            "--port",
            str(port),
            "--save",
            "",
            "--dir",
            str(data_directory),
            *_module_arguments(),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"redis://127.0.0.1:{port}"
    try:
        _wait_until_ready(url, seconds=10)
        yield url
    finally:
        server.terminate()
        server.wait(timeout=10)


@pytest.fixture(autouse=True)
def _trusted_caller() -> Iterator[None]:
    """Most tests are about behavior behind the shared key. The key has its own tests."""
    from auth import require_internal_key
    from main import app

    app.dependency_overrides[require_internal_key] = lambda: None
    yield
    app.dependency_overrides.clear()


POSTGRES_BINARIES = Path(os.environ.get("POSTGRES_BIN_DIR", "/usr/lib/postgresql/14/bin"))
CHAT_TABLES = Path(__file__).parents[1] / "db" / "migrations" / "add_chats.sql"


def _apply_chat_tables(url: str) -> None:
    async def run() -> None:
        connection = await asyncpg.connect(url)
        try:
            await connection.execute(CHAT_TABLES.read_text())
        finally:
            await connection.close()

    asyncio.run(run())


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    """A throwaway Postgres with the chat tables, or TEST_DATABASE_URL."""
    configured_url = os.environ.get("TEST_DATABASE_URL")
    if configured_url:
        _apply_chat_tables(configured_url)
        yield configured_url
        return

    if not (POSTGRES_BINARIES / "initdb").exists():
        pytest.skip("No Postgres binaries. Set POSTGRES_BIN_DIR or TEST_DATABASE_URL.")

    # Not tmp_path: a Unix socket path must stay short.
    with tempfile.TemporaryDirectory(prefix="pg") as directory:
        data = f"{directory}/data"
        control = str(POSTGRES_BINARIES / "pg_ctl")
        subprocess.run(
            [str(POSTGRES_BINARIES / "initdb"), "-D", data, "-U", "test", "--auth=trust"],
            check=True,
            capture_output=True,
        )
        options = f"-k {directory} -c listen_addresses=''"
        subprocess.run(
            [control, "-D", data, "-o", options, "-l", f"{directory}/log", "-w", "start"],
            check=True,
            capture_output=True,
        )
        try:
            url = f"postgresql://test@/postgres?host={directory}"
            _apply_chat_tables(url)
            yield url
        finally:
            subprocess.run(
                [control, "-D", data, "-m", "immediate", "stop"], check=True, capture_output=True
            )
