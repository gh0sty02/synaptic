import asyncio
from typing import Any

from memory.long_term import LongTermMemory
from memory.manager import MemoryManager


class RecordingConnection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.calls.append((sql, args))
        return []

    async def execute(self, sql: str, *args: Any) -> None:
        self.calls.append((sql, args))

    def acquire(self) -> "RecordingConnection":
        return self

    async def __aenter__(self) -> "RecordingConnection":
        return self

    async def __aexit__(self, *error: object) -> None:
        return None


async def embed(text: str) -> list[float]:
    return [0.1, 0.2]


def test_long_term_search_only_reads_the_callers_summaries() -> None:
    pool = RecordingConnection()

    asyncio.run(LongTermMemory(pool, embed).load("redis expiry", "user_a"))

    sql, args = pool.calls[0]
    assert "WHERE user_id = $2" in sql
    assert args[1] == "user_a"


def test_a_saved_summary_records_its_owner() -> None:
    pool = RecordingConnection()

    asyncio.run(LongTermMemory(pool, embed).save_summary("s1", "user_a", "about redis", 6))

    sql, args = pool.calls[0]
    assert "user_id" in sql
    assert args[:2] == ("s1", "user_a")


class FakeChats:
    async def history(self, chat_id: str) -> list[dict[str, str]]:
        return [{"role": "human", "content": "q"}, {"role": "ai", "content": "a"}]


class ForbiddenLongTerm:
    async def load(self, *args: Any) -> None:
        raise AssertionError("a guest must not reach long-term memory")


def test_a_guest_gets_recent_turns_and_no_long_term_memory() -> None:
    manager = MemoryManager(FakeChats(), None, ForbiddenLongTerm())

    memory = asyncio.run(manager.load("s1", "question", None))

    assert len(memory["short_term_memory"]) == 2
    assert memory["long_term_memory"] == []


def test_the_oldest_exchanges_are_dropped_to_fit_the_token_budget() -> None:
    class LongChats:
        async def history(self, chat_id: str) -> list[dict[str, str]]:
            return [{"role": "human", "content": f"turn{n} " + "word " * 400} for n in range(20)]

    manager = MemoryManager(LongChats(), None, ForbiddenLongTerm())

    kept = asyncio.run(manager.load("s1", "question", None))["short_term_memory"]

    assert 0 < len(kept) < 20
    assert kept[-1]["content"].startswith("turn19")
