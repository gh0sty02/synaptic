import os

import torch
from langchain_core.documents import Document
from sentence_transformers import CrossEncoder

RERANKER_MODEL = os.environ.get("RERANKER_MODEL", "Alibaba-NLP/gte-reranker-modernbert-base")
RERANKER_MAX_LENGTH = int(os.environ.get("RERANKER_MAX_LENGTH", "1024"))
RERANK_SCORE_CUTOFF = float(os.environ.get("RERANK_SCORE_CUTOFF", "0.82"))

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


def rerank(query: str, docs: list[Document], top_k: int) -> list[Document]:

    if not docs:
        return []

    scores = _get_encoder().predict([(query, doc.page_content) for doc in docs])

    scores_sorted = sorted(
        zip(scores, docs, strict=True), key=lambda x: x[0], reverse=True
    )

    return [
        doc.model_copy(
            update={"metadata": {**doc.metadata, "relevance_score": float(score)}}
        )
        for score, doc in scores_sorted
        if score >= RERANK_SCORE_CUTOFF
    ][:top_k]
