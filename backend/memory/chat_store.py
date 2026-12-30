"""Saved chats in Postgres, and who owns them."""

import json
from dataclasses import dataclass
from typing import Any

import asyncpg

TITLE_LENGTH = 80
LISTED_CHATS = 100
HISTORY_MESSAGES = 60  # 30 exchanges; the token budget trims further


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

    async def taken_by_other(self, chat_id: str, caller: Caller) -> bool:
        """True when the chat exists and is not the caller's. A new ID is free."""
        return await self._pool.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM chats
                WHERE id = $1
                  AND (user_id IS DISTINCT FROM $2 OR guest_id IS DISTINCT FROM $3)
                  AND (expires_at IS NULL OR expires_at > now())
            )
            """,
            chat_id,
            caller.user_id,
            caller.guest_id,
        )

    async def list_chats(self, caller: Caller) -> list[dict[str, Any]]:
        """The caller's chats, most recently used first."""
        rows = await self._pool.fetch(
            """
            SELECT id, title, updated_at FROM chats
            WHERE user_id IS NOT DISTINCT FROM $1
              AND guest_id IS NOT DISTINCT FROM $2
              AND (expires_at IS NULL OR expires_at > now())
            ORDER BY updated_at DESC LIMIT $3
            """,
            caller.user_id,
            caller.guest_id,
            LISTED_CHATS,
        )
        return [dict(row) for row in rows]

    async def drop_last_exchange(self, chat_id: str, question: str) -> None:
        """Before regenerating: remove the last question and its answer, if it is this one.

        Check ownership before calling.
        """
        await self._pool.execute(
            """
            DELETE FROM messages
            WHERE chat_id = $1 AND id >= (
                SELECT id FROM (
                    SELECT id, content FROM messages
                    WHERE chat_id = $1 AND role = 'human'
                    ORDER BY id DESC LIMIT 1
                ) AS last_question
                WHERE content = $2
            )
            """,
            chat_id,
            question,
        )

    async def delete(self, chat_id: str) -> None:
        """Remove the chat and its messages. Check ownership before calling."""
        await self._pool.execute("DELETE FROM chats WHERE id = $1", chat_id)

    async def delete_expired(self) -> int:
        """Remove expired guest chats and their messages. Returns how many chats."""
        result = await self._pool.execute("DELETE FROM chats WHERE expires_at <= now()")
        return int(result.split()[-1])

    async def save_question(self, chat_id: str, caller: Caller, question: str) -> int | None:
        """Save a question before it is answered. None if the chat is someone else's.

        It stays 'failed' until save_answer gives the exchange its real status.
        """
        if not await self.open_chat(chat_id, caller, question):
            return None
        return await self._pool.fetchval(
            "INSERT INTO messages (chat_id, role, content, status)"
            " VALUES ($1, 'human', $2, 'failed') RETURNING id",
            chat_id,
            question,
        )

    async def save_answer(
        self,
        chat_id: str,
        question_id: int,
        answer: str,
        status: str,
        sources: list[dict[str, Any]],
    ) -> None:
        """Save the answer and give its question the same status.

        Does nothing if the chat was deleted meanwhile. Withdrawn text is never stored.
        """
        if status == "withdrawn":
            answer, sources = "", []
        async with self._pool.acquire() as connection, connection.transaction():
            question = await connection.fetchval(
                "UPDATE messages SET status = $3 WHERE id = $2 AND chat_id = $1 RETURNING id",
                chat_id,
                question_id,
                status,
            )
            if question is None:
                return
            await connection.execute(
                "INSERT INTO messages (chat_id, role, content, status, sources)"
                " VALUES ($1, 'ai', $2, $3, $4::jsonb)",
                chat_id,
                answer,
                status,
                json.dumps(sources),
            )

    async def history(self, chat_id: str) -> list[dict[str, str]]:
        """Recent exchanges the model may see, oldest first. Check ownership before calling."""
        rows = await self._pool.fetch(
            """
            SELECT role, content FROM (
                SELECT id, role, content FROM messages
                WHERE chat_id = $1 AND status IN ('complete', 'stopped')
                ORDER BY id DESC LIMIT $2
            ) AS recent ORDER BY id
            """,
            chat_id,
            HISTORY_MESSAGES,
        )
        return [dict(row) for row in rows]

    async def messages(self, chat_id: str) -> list[dict[str, Any]]:
        """Every message of the chat, for the screen. Check ownership before calling."""
        rows = await self._pool.fetch(
            "SELECT role, content, status, sources FROM messages WHERE chat_id = $1 ORDER BY id",
            chat_id,
        )
        return [{**row, "sources": json.loads(row["sources"] or "[]")} for row in rows]

    async def claim_guest_chats(self, guest_id: str, user_id: str) -> None:
        """At sign-in: this browser's guest chats become the user's and stop expiring."""
        await self._pool.execute(
            "UPDATE chats SET user_id = $2, guest_id = NULL, expires_at = NULL"
            " WHERE guest_id = $1 AND expires_at > now()",
            guest_id,
            user_id,
        )
