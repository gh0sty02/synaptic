import logging
import os

import httpx
import torch
from langchain_core.documents import Document
from sentence_transformers import CrossEncoder

from settings import get_settings

RERANKER_MODEL = os.environ.get("RERANKER_MODEL", "Alibaba-NLP/gte-reranker-modernbert-base")
RERANKER_MAX_LENGTH = int(os.environ.get("RERANKER_MAX_LENGTH", "1024"))
RERANK_SCORE_CUTOFF = float(os.environ.get("RERANK_SCORE_CUTOFF", "0.82"))

HOSTED_RERANKER_MODEL = os.environ.get("HOSTED_RERANKER_MODEL", "").strip()
HOSTED_RERANK_SCORE_CUTOFF = float(os.environ.get("HOSTED_RERANK_SCORE_CUTOFF", "0.5"))
HOSTED_RERANK_TIMEOUT_SECONDS = float(os.environ.get("HOSTED_RERANK_TIMEOUT_SECONDS", "10"))
HOSTED_RERANK_MAX_CHARACTERS = int(os.environ.get("HOSTED_RERANK_MAX_CHARACTERS", "4000"))

logger = logging.getLogger(__name__)

_encoder: CrossEncoder | None = None


def _load_encoder() -> CrossEncoder:
    precision = torch.float16 if torch.cuda.is_available() else torch.float32
    encoder = CrossEncoder(RERANKER_MODEL, model_kwargs={"dtype": precision})
    encoder.max_length = min(RERANKER_MAX_LENGTH, encoder.max_length)
    return encoder


def _get_encoder() -> CrossEncoder:
    global _encoder
    if _encoder is None:
        _encoder = _load_encoder()
    return _encoder


def preload() -> None:
    _get_encoder()


def _local_scores(query: str, docs: list[Document]) -> list[float]:
    return [float(score) for score in _get_encoder().predict([(query, doc.page_content) for doc in docs])]


def _hosted_scores(query: str, docs: list[Document]) -> list[float]:
    endpoint = get_settings().llm
    response = httpx.post(
        f"{endpoint.base_url.rstrip('/')}/rerank",
        headers={"Authorization": f"Bearer {endpoint.api_key}"},
        json={
            "model": HOSTED_RERANKER_MODEL,
            "query": query,
            "documents": [doc.page_content[:HOSTED_RERANK_MAX_CHARACTERS] for doc in docs],
            "top_n": len(docs),
        },
        timeout=HOSTED_RERANK_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    scores = {item["index"]: float(item["relevance_score"]) for item in response.json()["results"]}
    if scores.keys() != set(range(len(docs))):
        raise ValueError(f"expected one score for each of {len(docs)} posts, got {len(scores)}")
    return [scores[index] for index in range(len(docs))]


def _score(query: str, docs: list[Document]) -> tuple[list[float], float]:
    """Scores with the hosted model when one is set, and with the local model when it is not
    set or when the hosted call fails for any reason. Each scorer comes with its own cutoff."""
    if HOSTED_RERANKER_MODEL:
        try:
            return _hosted_scores(query, docs), HOSTED_RERANK_SCORE_CUTOFF
        except Exception as error:
            logger.warning(
                "hosted reranker failed (%s: %s), using the local model",
                type(error).__name__,
                error,
            )
    return _local_scores(query, docs), RERANK_SCORE_CUTOFF


def rerank(query: str, docs: list[Document], top_k: int) -> list[Document]:

    if not docs:
        return []

    scores, cutoff = _score(query, docs)

    scores_sorted = sorted(
        zip(scores, docs, strict=True), key=lambda x: x[0], reverse=True
    )

    return [
        doc.model_copy(
            update={"metadata": {**doc.metadata, "relevance_score": float(score)}}
        )
        for score, doc in scores_sorted
        if score >= cutoff
    ][:top_k]
