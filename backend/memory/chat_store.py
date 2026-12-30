"""Saved chats in Postgres, and who owns them."""

from dataclasses import dataclass

import asyncpg

TITLE_LENGTH = 80


@dataclass(frozen=True)
class Caller:
    """Who is asking: a signed-in user or a guest, never both."""

    user_id: str | None = None
    guest_id: str | None = None


class ChatStore:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def open_chat(self, chat_id: str, caller: Caller, title: str) -> bool:
        """Create the chat, or continue the caller's own. False if it is someone else's."""
        async with self._pool.acquire() as connection, connection.transaction():
            await connection.execute(
                "DELETE FROM chats WHERE id = $1 AND expires_at <= now()", chat_id
            )
            # One statement, so two callers cannot both create the same chat.
            opened = await connection.fetchval(
                """
                INSERT INTO chats (id, user_id, guest_id, title, expires_at)
                VALUES ($1, $2, $3::text, $4,
                        CASE WHEN $3::text IS NOT NULL THEN now() + interval '24 hours' END)
                ON CONFLICT (id) DO UPDATE
                    SET updated_at = now(), expires_at = excluded.expires_at
                    WHERE chats.user_id IS NOT DISTINCT FROM excluded.user_id
                      AND chats.guest_id IS NOT DISTINCT FROM excluded.guest_id
                RETURNING id
                """,
                chat_id,
                caller.user_id,
                caller.guest_id,
                title[:TITLE_LENGTH],
            )
        return opened is not None

    async def owns(self, chat_id: str, caller: Caller) -> bool:
        """False for a chat that is missing, expired or someone else's."""
        return await self._pool.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM chats
                WHERE id = $1
                  AND user_id IS NOT DISTINCT FROM $2
                  AND guest_id IS NOT DISTINCT FROM $3
                  AND (expires_at IS NULL OR expires_at > now())
            )
            """,
            chat_id,
            caller.user_id,
            caller.guest_id,
        )

    async def delete_expired(self) -> int:
        """Remove expired guest chats and their messages. Returns how many chats."""
        result = await self._pool.execute("DELETE FROM chats WHERE expires_at <= now()")
        return int(result.split()[-1])
