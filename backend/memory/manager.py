import asyncio
from typing import Any

import tiktoken

from context.engineer import AGENT_BUDGET

from .chat_store import ChatStore
from .guest_limit import GuestLimit
from .long_term import LongTermMemory

ENCODING = tiktoken.get_encoding("cl100k_base")
# Soft limit; oldest turns are dropped first. It must fit the smallest per-agent
# short_term_memory cap, since this is loaded before the graph picks an agent.
TOKEN_BUDGET = min(budget["short_term_memory"] for budget in AGENT_BUDGET.values())


def fit_to_budget(turns: list[dict[str, str]]) -> list[dict[str, str]]:
    """Drop the oldest question and answer pairs until under TOKEN_BUDGET."""
    while turns and sum(len(ENCODING.encode(t["content"])) for t in turns) > TOKEN_BUDGET:
        turns = turns[2:]
    return turns


class MemoryManager:
    """
    Single entry point for memory operations
    Instanate once at app startup and inject wherever needed
    """

    def __init__(
        self, chats: ChatStore, guest_limit: GuestLimit, long_term: LongTermMemory
    ) -> None:
        self.chats = chats
        self.ltm = long_term
        self._guest_limit = guest_limit

    async def count_guest_question(self, address: str) -> bool:
        return await self._guest_limit.count_guest_question(address)

    async def load(self, session_id: str, query: str, user_id: str | None) -> dict[str, Any]:
        """Guests (user_id None) get recent turns only. Check ownership before calling."""
        if user_id is None:
            turns = await self.chats.history(session_id)
            return {"short_term_memory": fit_to_budget(turns), "long_term_memory": []}

        turns, summaries = await asyncio.gather(
            self.chats.history(session_id), self.ltm.load(query, user_id)
        )
        return {"short_term_memory": fit_to_budget(turns), "long_term_memory": summaries}
