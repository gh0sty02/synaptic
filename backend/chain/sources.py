from typing import Any

from guardrails.leak_check import PHRASES_THE_ANSWER_MAY_REPEAT

STACKOVERFLOW_QUESTION_URL = "https://stackoverflow.com/questions/{}"
NOT_FOUND_SENTENCE = PHRASES_THE_ANSWER_MAY_REPEAT[0].rstrip(".")


def build_sources(answer: str, citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn retrieved-post citations into the links shown beside an accepted answer.

    An answer that says nothing was found gets no sources, because the posts
    that were retrieved do not support it.
    """
    if NOT_FOUND_SENTENCE in answer:
        return []

    sources = []
    seen_ids = set()
    for citation in citations:
        external_id = citation.get("external_id")
        if not external_id or external_id in seen_ids:
            continue
        seen_ids.add(external_id)
        sources.append(
            {
                "title": citation.get("title"),
                "url": STACKOVERFLOW_QUESTION_URL.format(external_id),
                "score": citation.get("relevance_score"),
            }
        )
    return sources
