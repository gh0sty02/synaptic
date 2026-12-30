"""The guest question limit, counted in Postgres."""

import asyncpg

GUEST_QUESTION_LIMIT = 2  # per client address, per window of 24 hours


class GuestLimit:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def count_guest_question(self, address: str) -> bool:
        """Count one guest question. False once the address has used them all."""
        # One statement, so questions sent at once are all counted.
        asked = await self._pool.fetchval(
            """
            INSERT INTO guest_questions AS counted (address, asked) VALUES ($1, 1)
            ON CONFLICT (address) DO UPDATE SET
                asked = CASE WHEN counted.window_start <= now() - interval '24 hours'
                             THEN 1 ELSE counted.asked + 1 END,
                window_start = CASE WHEN counted.window_start <= now() - interval '24 hours'
                                    THEN now() ELSE counted.window_start END
            RETURNING asked
            """,
            address,
        )
        return asked <= GUEST_QUESTION_LIMIT

    async def delete_expired(self) -> None:
        await self._pool.execute(
            "DELETE FROM guest_questions WHERE window_start <= now() - interval '24 hours'"
        )
