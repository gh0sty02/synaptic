import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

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
