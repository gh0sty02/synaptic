from collections.abc import Sequence
from pathlib import Path

from langchain_community.cache import SQLiteCache
from langchain_core.outputs import Generation

CACHE_PATH = Path(__file__).resolve().parents[2] / ".eval_cache" / "llm.sqlite"


class CompleteOnlyCache(SQLiteCache):
    """Disk cache so a re-run only pays for calls that never succeeded.

    Empty or length-truncated replies are not stored: replaying one would make the
    same question fail on every retry and every later run.
    """

    def update(
        self, prompt: str, llm_string: str, return_val: Sequence[Generation]
    ) -> None:
        for generation in return_val:
            info = generation.generation_info or {}
            if not generation.text.strip() or info.get("finish_reason") == "length":
                return
        super().update(prompt, llm_string, return_val)
