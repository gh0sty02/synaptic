import os

import psycopg
from dotenv import load_dotenv
from langchain_core.callbacks.manager import (
    AsyncCallbackManagerForRetrieverRun,
    CallbackManagerForRetrieverRun,
)
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import ConfigDict

load_dotenv()

BM25_TOP_K = int(os.environ.get("BM25_TOP_K", 20))

# Score distribution measured over 50 held-out questions (D-020): min 20.0, p10 21.6,
# median 27.7, p90 41.9, max 56.1 across 670 scored docs - no near-zero degenerate
# matches to cut, and no negative/irrelevant-match examples to calibrate a cutoff
# against. 0.0 stays the validated default; raise only with real evidence a floor helps.
BM25_MIN_SCORE = float(os.environ.get("BM25_MIN_SCORE", "0.0"))


class BM25Retriever(BaseRetriever):
    """
    Sparse retrieval via pg_search's BM25 index, scored with paradedb.score().

    Async only - mirrors FullTextRetriever's contract so HybridRetriever can hold
    either. No in-process index: every query hits the shared BM25 index.

    No tokenize() call. The index uses pg_search's source_code tokenizer, which
    splits camelCase and snake_case natively, so pre-tokenizing the query here
    would process it twice.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    conn_str: str
    k: int = BM25_TOP_K

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        raise NotImplementedError(
            "BM25 Retriever is async only - RagChain only calls ainvoke"
        )

    async def _aget_relevant_documents(
        self, query: str, *, run_manager: AsyncCallbackManagerForRetrieverRun
    ) -> list[Document]:
        async with await psycopg.AsyncConnection.connect(self.conn_str) as conn:
            curr = await conn.execute(
                """
                SELECT c.content, d.title, paradedb.score(c.id) AS score
                FROM chunks c
                JOIN documents d ON c.document_id = d.id
                WHERE c.id @@@ paradedb.match('content', %s)
                  AND paradedb.score(c.id) > %s
                ORDER BY score DESC
                LIMIT %s
                """,
                (query, BM25_MIN_SCORE, self.k),
            )
            rows = await curr.fetchall()
            return [
                Document(
                    page_content=content,
                    metadata={"title": title, "bm25_score": float(score)},
                )
                for content, title, score in rows
            ]
