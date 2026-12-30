import json
from datetime import UTC, datetime
from typing import Any, cast

import redis.asyncio as aioredis
import tiktoken

from context.engineer import AGENT_BUDGET

ENCODING = tiktoken.get_encoding("cl100k_base")


def connect_redis(url: str) -> aioredis.Redis:
    """The Redis client session memory runs on."""
    return aioredis.from_url(url, decode_responses=True)


class ShortTermMemory:
    MAX_TURNS = 30       # pairs → up to 60 list entries; TOKEN_BUDGET is the real ceiling
    TTL_SECONDS = 86400  # 24-hour inactivity window (ARCHITECTURE.md §5.3)
    GUEST_QUESTION_LIMIT = 2  # per client address, per TTL_SECONDS
    # Soft limit; oldest pairs dropped first if exceeded. Must satisfy the
    # smallest per-agent short_term_memory cap in AGENT_BUDGET, since this
    # memory is loaded once before the graph routes to a specific agent.
    TOKEN_BUDGET = min(b["short_term_memory"] for b in AGENT_BUDGET.values())

    def __init__(self, redis_client: aioredis.Redis) -> None:
        self._r = redis_client

    @staticmethod
    def _key(session_id: str) -> str:
        return f"session:{session_id}:turns"

    @staticmethod
    def _meta_key(session_id: str) -> str:
        return f"session:{session_id}:meta"

    async def append(
        self, session_id: str, role: str, content: str, agent: str = ""
    ) -> None:
        """Push one turn and reset inactivity TTL."""
        key = self._key(session_id)
        entry = json.dumps({
            "role":      role,
            "content":   content,
            "timestamp": datetime.now(UTC).isoformat(),
            "agent":     agent,
        })
        async with self._r.pipeline() as pipe:
            pipe.rpush(key, entry)
            pipe.expire(key, self.TTL_SECONDS)
            # The owner must never expire before the turns it protects.
            pipe.expire(self._meta_key(session_id), self.TTL_SECONDS)
            await pipe.execute()

    async def may_use(self, session_id: str, user_id: str | None) -> bool:
        """Whether the caller may use the session. A signed-in user claims a free one.

        A guest (user_id None) may only use a session that has no owner.
        """
        meta_key = self._meta_key(session_id)
        if user_id is not None:
            await self._r.hsetnx(meta_key, "owner", user_id)  # type: ignore[misc]
        owner = await self._r.hget(meta_key, "owner")  # type: ignore[misc]
        if owner != user_id:
            return False
        if user_id is not None:
            await self._r.expire(meta_key, self.TTL_SECONDS)
        return True

    async def count_guest_question(self, address: str) -> bool:
        """Count one guest question. False once the address has used them all."""
        key = f"guest:{address}:questions"
        async with self._r.pipeline() as pipe:
            pipe.incr(key)
            pipe.expire(key, self.TTL_SECONDS, nx=True)  # the window starts at the first one
            count, _ = await pipe.execute()
        return count <= self.GUEST_QUESTION_LIMIT

    async def load(self, session_id: str) -> list[dict[str, Any]]:
        """Return last MAX_TURNS pairs. Drops oldest pairs if over TOKEN_BUDGET."""
        key = self._key(session_id)
        raw = cast(list[str], await self._r.lrange(key, -(self.MAX_TURNS * 2), -1))  # type: ignore[misc]
        turns: list[dict[str, Any]] = [json.loads(r) for r in raw]
        return self._truncate_to_budget(turns)

    def _truncate_to_budget(self, turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Drop oldest human+assistant pairs until under TOKEN_BUDGET."""
        while turns:
            total = sum(len(ENCODING.encode(str(t["content"]))) for t in turns)
            if total <= self.TOKEN_BUDGET:
                break
            turns = turns[2:]
        return turns

    async def get_all_for_archival(self, session_id: str) -> list[dict[str, Any]]:
        """Fetch full history before archiving to long-term memory."""
        raw = cast(list[str], await self._r.lrange(self._key(session_id), 0, -1))  # type: ignore[misc]
        return [json.loads(r) for r in raw]

    async def delete(self, session_id: str) -> None:
        """Remove session from Redis after successful archival."""
        await self._r.delete(self._key(session_id), self._meta_key(session_id))
