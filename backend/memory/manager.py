import asyncio

from langchain_openai import ChatOpenAI

from .long_term import LongTermMemory
from .short_term import ShortTermMemory


class MemoryManager:
    """
    Single entry point for memory operations
    Instanate once at app startup and inject wherever needed
    """

    MIN_TURNS_TO_SUMMARISE = 5

    def __init__(
        self, short_term: ShortTermMemory, long_term: LongTermMemory, llm: ChatOpenAI
    ):
        self.stm = short_term
        self.ltm = long_term
        self._llm = llm

    async def may_use_session(self, session_id: str, user_id: str | None) -> bool:
        return await self.stm.may_use(session_id, user_id)

    async def count_guest_question(self, address: str) -> bool:
        return await self.stm.count_guest_question(address)

    async def load(
        self,
        session_id: str,
        query: str,
        user_id: str | None,
    ) -> dict:
        """Guests (user_id None) get recent turns only."""
        if user_id is None:
            return {"short_term_memory": await self.stm.load(session_id), "long_term_memory": []}

        stm, ltm = await asyncio.gather(
            self.stm.load(session_id), self.ltm.load(query, user_id)
        )

        return {"short_term_memory": stm, "long_term_memory": ltm}

    async def append_turn(self, session_id: str, human_msg: str, ai_msg: str) -> None:
        await self.stm.append(session_id, "human", human_msg)
        await self.stm.append(session_id, "ai", ai_msg)

    async def delete_session(self, session_id: str) -> None:
        await asyncio.gather(
            self.stm.delete(session_id),
            self.ltm.delete_by_session(session_id),
        )

    async def archive_session(self, session_id: str, user_id: str | None) -> None:
        turns = await self.stm.get_all_for_archival(session_id)
        if not turns:
            return

        turn_count = len(turns) // 2
        if user_id is None or turn_count < self.MIN_TURNS_TO_SUMMARISE:
            await self.stm.delete(session_id)
            return

        history_text = "\n".join(f"{t['role'].upper()}: {t['content']}" for t in turns)

        prompt = (
            "Summarise the following conversation in 2-3 sentences, "
            "capturing the main topics, decisions, and any unresolved questions.\n\n"
            f"{history_text}"
        )
        summary = (await self._llm.ainvoke(prompt)).content
        await self.ltm.save_summary(session_id, user_id, summary, turn_count)
        await self.stm.delete(session_id)
