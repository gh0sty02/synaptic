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

# Results scoring at or below this are dropped. BM25 scores depend on the query, and a
# high floor removes every result for short queries. The reranker filters relevance.
BM25_MIN_SCORE = float(os.environ.get("BM25_MIN_SCORE", "0"))


class BM25Retriever(BaseRetriever):
    """
    Sparse retrieval via pg_search's BM25 index, scored with paradedb.score().

    Async only. No in-process index: every query hits the shared BM25 index.

    The query is passed as raw text. The index uses pg_search's source_code
    tokenizer, which splits camelCase and snake_case natively.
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
                SELECT c.content, d.title, d.external_id, paradedb.score(c.id) AS score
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
                    metadata={
                        "title": title,
                        "external_id": external_id,
                        "bm25_score": float(score),
                    },
                )
                for content, title, external_id, score in rows
            ]
