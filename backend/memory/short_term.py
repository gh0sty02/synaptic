"""The guest question limit, kept in Redis."""

import redis.asyncio as aioredis


def connect_redis(url: str) -> aioredis.Redis:
    """The Redis client the app runs on."""
    return aioredis.from_url(url, decode_responses=True)


class GuestLimit:
    TTL_SECONDS = 86400
    GUEST_QUESTION_LIMIT = 2  # per client address, per TTL_SECONDS

    def __init__(self, redis_client: aioredis.Redis) -> None:
        self._r = redis_client

    async def count_guest_question(self, address: str) -> bool:
        """Count one guest question. False once the address has used them all."""
        key = f"guest:{address}:questions"
        async with self._r.pipeline() as pipe:
            pipe.incr(key)
            pipe.expire(key, self.TTL_SECONDS, nx=True)  # the window starts at the first one
            count, _ = await pipe.execute()
        return count <= self.GUEST_QUESTION_LIMIT
