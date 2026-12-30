from contextlib import AbstractAsyncContextManager

from langgraph.checkpoint.redis.aio import AsyncRedisSaver

from .short_term import ShortTermMemory


def open_checkpointer(redis_url: str) -> AbstractAsyncContextManager[AsyncRedisSaver]:
    """The LangGraph checkpointer, expiring its keys like the session turns."""
    ttl_minutes = ShortTermMemory.TTL_SECONDS // 60
    return AsyncRedisSaver.from_conn_string(
        redis_url, ttl={"default_ttl": ttl_minutes, "refresh_on_read": True}
    )
