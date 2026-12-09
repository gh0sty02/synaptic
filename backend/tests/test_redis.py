import asyncio
from pathlib import Path

import redis
import yaml
from langgraph.checkpoint.base import empty_checkpoint
from langgraph.checkpoint.redis.aio import AsyncRedisSaver

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FIRST_REDIS_MAJOR_VERSION_WITH_MODULES = 8


def loaded_module_names(client: redis.Redis) -> set[str]:
    return {module[b"name"].decode() for module in client.module_list()}


def test_docker_compose_redis_image_includes_json_and_search() -> None:
    compose = yaml.safe_load((REPOSITORY_ROOT / "docker-compose.yml").read_text())
    image = compose["services"]["redis"]["image"]

    version = image.split(":", 1)[1]
    major_version = int(version.split(".")[0].split("-")[0])

    assert major_version >= FIRST_REDIS_MAJOR_VERSION_WITH_MODULES


def test_redis_has_the_json_and_search_modules(redis_url: str) -> None:
    client = redis.Redis.from_url(redis_url)

    assert {"ReJSON", "search"} <= loaded_module_names(client)


def test_a_checkpoint_can_be_written_and_read_back(redis_url: str) -> None:
    config = {"configurable": {"thread_id": "round-trip", "checkpoint_ns": ""}}
    checkpoint = empty_checkpoint()

    async def write_then_read():
        async with AsyncRedisSaver.from_conn_string(redis_url) as saver:
            await saver.asetup()
            await saver.aput(config, checkpoint, {"source": "input", "step": 0}, {})
            return await saver.aget_tuple(config)

    stored = asyncio.run(write_then_read())

    assert stored is not None
    assert stored.checkpoint["id"] == checkpoint["id"]
