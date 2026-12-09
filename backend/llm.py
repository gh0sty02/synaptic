from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from context.budgets import RESERVED_OUTPUT_TOKENS
from settings import get_settings, require_judge

_LLM = get_settings().llm


def low_reasoning(base_url: str) -> dict | None:
    """Lowest reasoning effort, for evals. Some OpenRouter models cannot disable
    reasoning and default to max effort. OpenRouter-only field."""
    if "openrouter.ai" not in base_url:
        return None
    return {"reasoning": {"effort": "low"}}


# Used by: RagChain (final answer generation), Orchestrator (multi-intent merge)
main_llm = ChatOpenAI(
    model=_LLM.model,
    base_url=_LLM.base_url,
    api_key=SecretStr(_LLM.api_key),
    temperature=1.0,
    top_p=0.95,
    max_tokens=RESERVED_OUTPUT_TOKENS,
)

# Used by: Triage, RagChain (condensation), MemoryManager (summarisation),
# ragas eval judge prompts. Low temperature — these are classification/format-constrained
# tasks, not creative generation, and high temp was causing ragas judge output to drift
# out of the expected JSON schema (RagasOutputParserException).
utility_llm = ChatOpenAI(
    model=_LLM.model,
    base_url=_LLM.base_url,
    api_key=SecretStr(_LLM.api_key),
    temperature=0.2,
    top_p=0.95,
    max_tokens=RESERVED_OUTPUT_TOKENS,
)

# Used by: ragas eval judge (RagasOutputParserException fixes require a strong,
# stable instruction-follower for structured-output prompts — pinned independent
# of whatever LLM_* points at, so swapping main_llm/utility_llm doesn't affect eval runs)
def get_judge_llm() -> ChatOpenAI:
    judge = require_judge(get_settings())
    return ChatOpenAI(
        model=judge.model,
        base_url=judge.base_url,
        api_key=SecretStr(judge.api_key),
        temperature=0.2,
        # reasoning models spend output tokens before the JSON answer, so the app-side
        # RESERVED_OUTPUT_TOKENS cap truncates judge calls (LLMDidNotFinishException)
        max_tokens=4096,
        # the judge only fills a JSON schema
        extra_body=low_reasoning(judge.base_url),
    )
