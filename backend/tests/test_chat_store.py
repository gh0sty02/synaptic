import asyncio
from collections.abc import Awaitable, Callable

import asyncpg

from memory.chat_store import Caller, ChatStore

ALICE = Caller(user_id="user_alice")
BOB = Caller(user_id="user_bob")
GUEST = Caller(guest_id="guest_1")
OTHER_GUEST = Caller(guest_id="guest_2")


def with_store(url: str, scenario: Callable[[ChatStore, asyncpg.Pool], Awaitable[None]]) -> None:
    async def run() -> None:
        pool = await asyncpg.create_pool(url)
        try:
            await pool.execute("TRUNCATE chats CASCADE")
            await scenario(ChatStore(pool), pool)
        finally:
            await pool.close()

    asyncio.run(run())


def test_a_new_chat_belongs_to_whoever_opens_it(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        assert await store.open_chat("c1", ALICE, "How do I reverse a list?")

        assert await store.owns("c1", ALICE)
        for stranger in (BOB, GUEST):
            assert not await store.owns("c1", stranger)
            assert not await store.open_chat("c1", stranger, "mine now")
        assert await pool.fetchval("SELECT title FROM chats") == "How do I reverse a list?"

    with_store(postgres_url, scenario)


def test_a_chat_that_does_not_exist_is_owned_by_nobody(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        assert not await store.owns("missing", ALICE)

    with_store(postgres_url, scenario)


def test_two_people_opening_one_new_id_give_one_owner(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        results = await asyncio.gather(
            store.open_chat("c1", ALICE, "a"), store.open_chat("c1", BOB, "b")
        )

        assert sorted(results) == [False, True]

    with_store(postgres_url, scenario)


def test_only_guest_chats_expire(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        await store.open_chat("saved", ALICE, "a")
        await store.open_chat("temporary", GUEST, "g")

        hours = dict(
            await pool.fetch(
                "SELECT id, round(extract(epoch FROM expires_at - now()) / 3600) FROM chats"
            )
        )

        assert hours == {"saved": None, "temporary": 24}
        assert not await store.owns("temporary", OTHER_GUEST)

    with_store(postgres_url, scenario)


def test_using_a_guest_chat_restarts_its_24_hours(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        await store.open_chat("c1", GUEST, "g")
        await pool.execute("UPDATE chats SET expires_at = now() + interval '1 hour'")

        assert await store.open_chat("c1", GUEST, "later question")

        assert await pool.fetchval("SELECT expires_at > now() + interval '23 hours' FROM chats")

    with_store(postgres_url, scenario)


def test_an_expired_guest_chat_is_gone_with_its_messages(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        await store.open_chat("c1", GUEST, "g")
        await pool.execute(
            "INSERT INTO messages (chat_id, role, content, status)"
            " VALUES ('c1', 'human', 'old', 'complete')"
        )
        await pool.execute("UPDATE chats SET expires_at = now() - interval '1 second'")

        assert not await store.owns("c1", GUEST)
        assert await store.delete_expired() == 1
        assert await pool.fetchval("SELECT count(*) FROM messages") == 0

    with_store(postgres_url, scenario)


def test_an_expired_chat_id_starts_over_empty(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        await store.open_chat("c1", GUEST, "old")
        await pool.execute("UPDATE chats SET expires_at = now() - interval '1 second'")

        assert await store.open_chat("c1", OTHER_GUEST, "new")

        assert await pool.fetchval("SELECT title FROM chats") == "new"

    with_store(postgres_url, scenario)
