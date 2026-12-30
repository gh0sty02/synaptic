import asyncio
import os
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import asyncpg
import pytest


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
