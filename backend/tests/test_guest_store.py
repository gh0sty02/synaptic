import asyncio
from collections.abc import Awaitable, Callable

import asyncpg

from memory.guest_limit import GuestLimit


def with_limit(url: str, scenario: Callable[[GuestLimit, asyncpg.Pool], Awaitable[None]]) -> None:
    async def run() -> None:
        pool = await asyncpg.create_pool(url)
        try:
            await pool.execute("TRUNCATE guest_questions")
            await scenario(GuestLimit(pool), pool)
        finally:
            await pool.close()

    asyncio.run(run())


def test_a_guest_gets_two_questions_per_address(postgres_url: str) -> None:
    async def scenario(limit: GuestLimit, pool: asyncpg.Pool) -> None:
        answers = [await limit.count_guest_question("1.2.3.4") for _ in range(3)]

        assert answers == [True, True, False]
        assert await limit.count_guest_question("5.6.7.8")

    with_limit(postgres_url, scenario)


def test_questions_asked_at_once_are_all_counted(postgres_url: str) -> None:
    async def scenario(limit: GuestLimit, pool: asyncpg.Pool) -> None:
        answers = await asyncio.gather(*(limit.count_guest_question("a") for _ in range(6)))

        assert sorted(answers) == [False] * 4 + [True] * 2

    with_limit(postgres_url, scenario)


def test_the_window_starts_at_the_first_question_and_lasts_a_day(postgres_url: str) -> None:
    async def scenario(limit: GuestLimit, pool: asyncpg.Pool) -> None:
        for _ in range(3):
            await limit.count_guest_question("a")
        await pool.execute("UPDATE guest_questions SET window_start = now() - interval '23 hours'")
        assert not await limit.count_guest_question("a")

        await pool.execute("UPDATE guest_questions SET window_start = now() - interval '25 hours'")
        assert await limit.count_guest_question("a")
        assert await pool.fetchval("SELECT asked FROM guest_questions") == 1

    with_limit(postgres_url, scenario)


def test_finished_windows_are_deleted(postgres_url: str) -> None:
    async def scenario(limit: GuestLimit, pool: asyncpg.Pool) -> None:
        await limit.count_guest_question("old")
        await pool.execute("UPDATE guest_questions SET window_start = now() - interval '25 hours'")
        await limit.count_guest_question("new")

        await limit.delete_expired()

        assert [r["address"] for r in await pool.fetch("SELECT address FROM guest_questions")] == ["new"]

    with_limit(postgres_url, scenario)
