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


SOURCES = [{"title": "Reverse a list", "url": "https://stackoverflow.com/q/1"}]


def test_a_question_is_saved_before_it_has_an_answer(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        assert await store.save_question("c1", ALICE, "why?") is not None

        messages = await store.messages("c1")

        assert [(m["role"], m["content"], m["status"]) for m in messages] == [
            ("human", "why?", "failed")
        ]
        assert await store.history("c1") == []

    with_store(postgres_url, scenario)


def test_nobody_can_add_a_question_to_someone_elses_chat(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        await store.save_question("c1", ALICE, "mine")

        assert await store.save_question("c1", BOB, "intruding") is None

        assert len(await store.messages("c1")) == 1

    with_store(postgres_url, scenario)


def test_the_model_sees_complete_and_stopped_exchanges_only(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        for status in ("complete", "stopped", "failed", "withdrawn"):
            question = await store.save_question("c1", ALICE, f"q-{status}")
            await store.save_answer("c1", question, f"a-{status}", status, [])

        history = await store.history("c1")

        assert [(turn["role"], turn["content"]) for turn in history] == [
            ("human", "q-complete"),
            ("ai", "a-complete"),
            ("human", "q-stopped"),
            ("ai", "a-stopped"),
        ]

    with_store(postgres_url, scenario)


def test_an_answer_keeps_its_sources_and_withdrawn_text_is_dropped(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        first = await store.save_question("c1", ALICE, "one")
        await store.save_answer("c1", first, "answer", "complete", SOURCES)
        second = await store.save_question("c1", ALICE, "two")
        await store.save_answer("c1", second, "unsafe text", "withdrawn", SOURCES)

        _, kept, _, dropped = await store.messages("c1")

        assert (kept["content"], kept["sources"]) == ("answer", SOURCES)
        assert (dropped["content"], dropped["sources"]) == ("", [])

    with_store(postgres_url, scenario)


def test_an_answer_for_a_deleted_chat_is_ignored(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        question = await store.save_question("c1", ALICE, "q")
        await pool.execute("DELETE FROM chats")

        await store.save_answer("c1", question, "late", "complete", [])

        assert await pool.fetchval("SELECT count(*) FROM messages") == 0

    with_store(postgres_url, scenario)


def test_signing_in_moves_that_browsers_guest_chats_to_the_user(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        await store.save_question("c1", GUEST, "one")
        await store.save_question("c2", GUEST, "two")
        await store.save_question("c3", OTHER_GUEST, "not yours")

        await store.claim_guest_chats("guest_1", "user_alice")

        assert await store.owns("c1", ALICE) and await store.owns("c2", ALICE)
        assert not await store.owns("c3", ALICE)
        assert await pool.fetchval("SELECT expires_at FROM chats WHERE id = 'c1'") is None

    with_store(postgres_url, scenario)


def test_a_chat_is_taken_only_when_it_is_someone_elses(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        await store.open_chat("c1", ALICE, "a")

        assert await store.taken_by_other("c1", BOB)
        assert not await store.taken_by_other("c1", ALICE)
        assert not await store.taken_by_other("new", BOB)
        await store.delete("c1")
        assert not await store.owns("c1", ALICE)

    with_store(postgres_url, scenario)


def test_the_chat_list_is_the_callers_own_newest_first(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        await store.save_question("old", ALICE, "first question")
        await store.save_question("new", ALICE, "second question")
        await store.save_question("bobs", BOB, "not yours")
        await store.save_question("old", ALICE, "back to the first chat")

        chats = await store.list_chats(ALICE)

        assert [(c["id"], c["title"]) for c in chats] == [
            ("old", "first question"),
            ("new", "second question"),
        ]
        assert chats[0]["updated_at"] >= chats[1]["updated_at"]
        assert await store.list_chats(GUEST) == []

    with_store(postgres_url, scenario)


def test_regenerating_replaces_the_last_exchange(postgres_url: str) -> None:
    async def scenario(store: ChatStore, pool: asyncpg.Pool) -> None:
        for question in ("one", "two"):
            saved = await store.save_question("c1", ALICE, question)
            await store.save_answer("c1", saved, f"answer {question}", "complete", [])

        await store.drop_last_exchange("c1", "two")
        await store.drop_last_exchange("c1", "a question that is not the last one")

        assert [m["content"] for m in await store.messages("c1")] == ["one", "answer one"]

    with_store(postgres_url, scenario)
