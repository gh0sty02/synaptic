import asyncio

import redis
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.redis.aio import AsyncRedisSaver

from scripts.delete_ownerless_sessions import delete_ownerless_sessions


async def write_checkpoint(saver: AsyncRedisSaver, session_id: str) -> None:
    config = {"configurable": {"thread_id": session_id, "checkpoint_ns": ""}}
    await saver.aput(config, empty_checkpoint(), {}, {})


def test_deletes_only_sessions_without_an_owner(redis_url: str) -> None:
    client = redis.Redis.from_url(redis_url, decode_responses=True)
    client.flushdb()
    client.rpush("session:free:turns", "turn")
    client.rpush("session:owned:turns", "turn")
    client.hset("session:owned:meta", "owner", "user_a")
    # LangGraph leaves stubs like these behind, which its own thread delete does not find.
    client.json().set("checkpoint:stub:__empty__:1", "$", {"has_writes": True})
    client.zadd("write_keys_zset:stub:__empty__:1", {"gone": 1})

    async def scenario() -> None:
        async with AsyncRedisSaver.from_conn_string(redis_url) as saver:
            await saver.asetup()
            for session_id in ("free", "owned", "expired"):
                await write_checkpoint(saver, session_id)

            assert await delete_ownerless_sessions(redis_url, delete=False) == ["expired", "free", "stub"]
            assert client.exists("session:free:turns"), "a dry run must delete nothing"

            assert await delete_ownerless_sessions(redis_url, delete=True) == ["expired", "free", "stub"]
            assert await delete_ownerless_sessions(redis_url, delete=False) == []

    asyncio.run(scenario())

    assert not client.exists("session:free:turns")
    assert client.exists("session:owned:turns")
    assert list(client.scan_iter("checkpoint:owned:*"))
    assert not list(client.scan_iter("*:free:*"))
    assert not list(client.scan_iter("*:stub:*"))
