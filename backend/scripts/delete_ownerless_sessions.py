"""One-time cleanup of chats made before sessions had owners.

Counts what it would delete. Pass --delete to delete it, which cannot be undone.
Run from the backend directory: python -m scripts.delete_ownerless_sessions [--delete]
"""

import argparse
import asyncio
import os

import redis.asyncio as aioredis
from dotenv import load_dotenv
from langgraph.checkpoint.redis.aio import AsyncRedisSaver

SESSION_KEY_PATTERNS = ("session:*", "checkpoint:*", "checkpoint_latest:*", "checkpoint_write:*")


async def _session_ids(client: aioredis.Redis) -> set[str]:
    session_ids = set()
    for pattern in SESSION_KEY_PATTERNS:
        async for key in client.scan_iter(pattern, count=1000):
            session_ids.add(key.split(":")[1])
    return session_ids


async def delete_ownerless_sessions(redis_url: str, delete: bool) -> list[str]:
    """Return the IDs of sessions with no owner, deleting them when asked."""
    client = aioredis.from_url(redis_url, decode_responses=True)
    try:
        ownerless = [
            session_id
            for session_id in sorted(await _session_ids(client))
            if await client.hget(f"session:{session_id}:meta", "owner") is None
        ]
        if not delete:
            return ownerless
        async with AsyncRedisSaver.from_conn_string(redis_url) as saver:
            await saver.asetup()
            for session_id in ownerless:
                await saver.adelete_thread(session_id)
                await client.delete(f"session:{session_id}:turns", f"session:{session_id}:meta")
        return ownerless
    finally:
        await client.aclose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--delete", action="store_true", help="delete instead of only counting")
    delete = parser.parse_args().delete
    load_dotenv()
    redis_url = os.environ.get("REDIS_URL", "redis://localhost:6379")
    ownerless = asyncio.run(delete_ownerless_sessions(redis_url, delete))
    print(f"{'Deleted' if delete else 'Would delete'} {len(ownerless)} sessions with no owner")


if __name__ == "__main__":
    main()
