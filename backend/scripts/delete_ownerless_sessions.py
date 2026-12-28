"""One-time cleanup of chats made before sessions had owners.

Counts what it would delete. Pass --delete to delete it, which cannot be undone.
Run from the backend directory: python -m scripts.delete_ownerless_sessions [--delete]
"""

import argparse
import asyncio
import os
from collections import defaultdict

import redis.asyncio as aioredis
from dotenv import load_dotenv

# Keys are matched by name: LangGraph's thread delete misses the stubs it leaves behind.
KEY_PREFIXES = (
    "session",
    "checkpoint",
    "checkpoint_blob",
    "checkpoint_latest",
    "checkpoint_write",
    "write_keys_zset",
)


async def _keys_by_session(client: aioredis.Redis) -> dict[str, list[str]]:
    keys: dict[str, list[str]] = defaultdict(list)
    for prefix in KEY_PREFIXES:
        async for key in client.scan_iter(f"{prefix}:*", count=1000):
            keys[key.split(":")[1]].append(key)
    return keys


async def delete_ownerless_sessions(redis_url: str, delete: bool) -> list[str]:
    """Return the IDs of sessions with no owner, deleting them when asked."""
    client = aioredis.from_url(redis_url, decode_responses=True)
    try:
        ownerless = []
        for session_id, keys in sorted((await _keys_by_session(client)).items()):
            if await client.hget(f"session:{session_id}:meta", "owner") is not None:
                continue
            ownerless.append(session_id)
            if delete:
                await client.delete(*keys)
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
