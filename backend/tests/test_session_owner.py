import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import redis.asyncio as aioredis

from memory.long_term import LongTermMemory
from memory.manager import MemoryManager
from memory.short_term import ShortTermMemory


def with_memory(redis_url: str, scenario: Callable[[ShortTermMemory, Any], Awaitable[None]]):
    async def run() -> None:
        client = aioredis.from_url(redis_url, decode_responses=True)
        await client.flushdb()
        try:
            await scenario(ShortTermMemory(client), client)
        finally:
            await client.aclose()

    asyncio.run(run())


def test_a_guest_may_use_a_session_with_no_owner(redis_url: str) -> None:
    async def scenario(memory: ShortTermMemory, client: Any) -> None:
        assert await memory.may_use("s1", None)
        assert not await client.exists("session:s1:meta")

    with_memory(redis_url, scenario)


def test_a_signed_in_user_claims_a_session_with_no_owner(redis_url: str) -> None:
    async def scenario(memory: ShortTermMemory, client: Any) -> None:
        await memory.append("s1", "human", "asked as a guest")

        assert await memory.may_use("s1", "user_a")
        assert await memory.may_use("s1", "user_a")
        assert await client.hget("session:s1:meta", "owner") == "user_a"
        assert 0 < await client.ttl("session:s1:meta") <= ShortTermMemory.TTL_SECONDS

    with_memory(redis_url, scenario)


def test_an_owned_session_is_closed_to_guests_and_other_users(redis_url: str) -> None:
    async def scenario(memory: ShortTermMemory, client: Any) -> None:
        await memory.may_use("s1", "user_a")

        assert not await memory.may_use("s1", "user_b")
        assert not await memory.may_use("s1", None)
        assert await client.hget("session:s1:meta", "owner") == "user_a"

    with_memory(redis_url, scenario)


def test_two_claims_at_once_give_one_owner(redis_url: str) -> None:
    async def scenario(memory: ShortTermMemory, client: Any) -> None:
        results = await asyncio.gather(
            memory.may_use("s1", "user_a"), memory.may_use("s1", "user_b")
        )

        assert sorted(results) == [False, True]

    with_memory(redis_url, scenario)


def test_a_new_turn_restarts_the_owner_timer(redis_url: str) -> None:
    async def scenario(memory: ShortTermMemory, client: Any) -> None:
        await memory.may_use("s1", "user_a")
        await client.expire("session:s1:meta", 5)

        await memory.append("s1", "human", "another question")

        assert await client.ttl("session:s1:meta") > 5

    with_memory(redis_url, scenario)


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


class FakeShortTerm:
    def __init__(self, turns: int) -> None:
        self.turns = [{"role": "human", "content": "q"}] * (turns * 2)
        self.deleted: list[str] = []

    async def load(self, session_id: str) -> list[dict[str, Any]]:
        return self.turns

    async def get_all_for_archival(self, session_id: str) -> list[dict[str, Any]]:
        return self.turns

    async def delete(self, session_id: str) -> None:
        self.deleted.append(session_id)


class ForbiddenLongTerm:
    async def load(self, *args: Any) -> None:
        raise AssertionError("a guest must not reach long-term memory")

    save_summary = load


def test_a_guest_gets_recent_turns_and_no_long_term_memory() -> None:
    manager = MemoryManager(FakeShortTerm(1), ForbiddenLongTerm(), llm=None)

    memory = asyncio.run(manager.load("s1", "question", None))

    assert len(memory["short_term_memory"]) == 2
    assert memory["long_term_memory"] == []


def test_a_guest_chat_is_deleted_and_never_summarised() -> None:
    short_term = FakeShortTerm(MemoryManager.MIN_TURNS_TO_SUMMARISE)
    manager = MemoryManager(short_term, ForbiddenLongTerm(), llm=None)

    asyncio.run(manager.archive_session("s1", None))

    assert short_term.deleted == ["s1"]
