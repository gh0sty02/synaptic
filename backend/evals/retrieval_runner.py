"""Score retrieval on the benchmark questions, without a model judge.

Run from backend/:

    python -m evals.retrieval_runner --questions ../evals/queries.dev.jsonl

Pass --write-manifest once to record which stored documents the labels were made against.
"""

import argparse
import asyncio
import hashlib
import json
import subprocess
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import mean

import psycopg
from langchain_core.documents import Document

from evals.benchmark import (
    Query,
    find_missing_document_ids,
    load_queries,
    recall_at,
    reciprocal_rank,
)
from retrieval.hybrid import merge_candidates

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = REPOSITORY_ROOT / "evals" / "corpus-manifest.json"
OUTPUT_DIRECTORY = REPOSITORY_ROOT / "experiments"
SAVED_IDS_PER_STAGE = 20
RANKED_STAGES = ("bm25", "dense")


@dataclass(frozen=True)
class Searches:
    bm25: Callable[[str], Awaitable[list[Document]]]
    dense: Callable[[str], Awaitable[list[Document]]]
    rerank: Callable[[str, list[Document], int], list[Document]]
    final_top_k: int


def document_ids(documents: Sequence[Document]) -> list[str]:
    return [document.metadata["external_id"] for document in documents]


def found_any(ids: Sequence[str], relevant_ids: Sequence[str]) -> float:
    return float(bool(set(ids) & set(relevant_ids)))


def score_ranked_stage(query: Query, ids: list[str]) -> dict:
    stage = {"returned": len(ids), "document_ids": ids[:SAVED_IDS_PER_STAGE]}
    if query.answerable:
        stage["found_any"] = found_any(ids, query.relevant_document_ids)
        stage["recall_at_5"] = recall_at(ids, query.relevant_document_ids, 5)
        stage["recall_at_20"] = recall_at(ids, query.relevant_document_ids, 20)
        stage["reciprocal_rank"] = reciprocal_rank(ids, query.relevant_document_ids)
    return stage


def score_candidate_pool(query: Query, ids: list[str]) -> dict:
    stage = {"returned": len(ids)}
    if query.answerable:
        stage["found_any"] = found_any(ids, query.relevant_document_ids)
        stage["recall"] = recall_at(ids, query.relevant_document_ids, len(ids))
    return stage


def score_final_stage(query: Query, ids: list[str]) -> dict:
    stage = {"returned": len(ids), "document_ids": ids}
    if query.answerable:
        stage["found_any"] = found_any(ids, query.relevant_document_ids)
        stage["recall"] = recall_at(ids, query.relevant_document_ids, len(ids))
        stage["reciprocal_rank"] = reciprocal_rank(ids, query.relevant_document_ids)
    if query.misleading_document_ids:
        stage["included_misleading"] = bool(set(ids) & set(query.misleading_document_ids))
    return stage


async def evaluate_query(query: Query, searches: Searches) -> dict:
    started = time.perf_counter()
    bm25_documents, dense_documents = await asyncio.gather(
        searches.bm25(query.query), searches.dense(query.query)
    )
    candidates = merge_candidates(dense_documents, bm25_documents)
    final_documents = await asyncio.to_thread(
        searches.rerank, query.query, candidates, searches.final_top_k
    )

    return {
        "query_id": query.query_id,
        "query": query.query,
        "slice": query.slice_name,
        "answerable": query.answerable,
        "checked_by": query.checked_by,
        "seconds": round(time.perf_counter() - started, 3),
        "stages": {
            "bm25": score_ranked_stage(query, document_ids(bm25_documents)),
            "dense": score_ranked_stage(query, document_ids(dense_documents)),
            "candidates": score_candidate_pool(query, document_ids(candidates)),
            "final": score_final_stage(query, document_ids(final_documents)),
        },
    }


async def evaluate_all(queries: Sequence[Query], searches: Searches) -> list[dict]:
    results = []
    for query in queries:
        try:
            results.append(await evaluate_query(query, searches))
        except Exception as error:
            results.append(
                {"query_id": query.query_id, "error": f"{type(error).__name__}: {error}"}
            )
    return results


def average_stages(results: Sequence[dict]) -> dict:
    averages: dict[str, dict[str, float]] = {}
    for stage_name in ("bm25", "dense", "candidates", "final"):
        stages = [result["stages"][stage_name] for result in results]
        metric_names = sorted(
            {name for stage in stages for name in stage if name.startswith(("found", "recall", "recip"))}
        )
        averages[stage_name] = {
            name: round(mean(stage[name] for stage in stages), 4) for name in metric_names
        }
    return averages


def summarise(queries: Sequence[Query], results: Sequence[dict]) -> dict:
    scored = [result for result in results if "error" not in result]
    answerable = [result for result in scored if result["answerable"]]
    unanswerable = [result for result in scored if not result["answerable"]]
    slice_names = sorted({result["slice"] for result in answerable})

    return {
        "counts": {
            "total": len(queries),
            "scored": len(scored),
            "failed": len(results) - len(scored),
            "labels_checked_by": dict(Counter(query.checked_by for query in queries)),
        },
        "overall": average_stages(answerable) if answerable else {},
        "by_slice": {
            name: average_stages([result for result in answerable if result["slice"] == name])
            for name in slice_names
        },
        "absent": {
            "questions": len(unanswerable),
            "returned_nothing": sum(
                result["stages"]["final"]["returned"] == 0 for result in unanswerable
            ),
        },
    }


def manifest_differences(recorded: dict, current: dict) -> list[str]:
    return [
        f"{name}: {recorded.get(name)} then, {current.get(name)} now"
        for name in sorted(recorded.keys() | current.keys())
        if recorded.get(name) != current.get(name)
    ]


def read_corpus_manifest(connection_string: str) -> dict:
    with psycopg.connect(connection_string) as connection:
        indexed_documents, content_hash = connection.execute(
            """
            SELECT count(*),
                   md5(string_agg(d.external_id || ':' || c.content_hash, ','
                                  ORDER BY d.external_id))
            FROM chunks c
            JOIN documents d ON c.document_id = d.id
            """
        ).fetchone()
        embeddings = connection.execute(
            "SELECT DISTINCT embedding_model, embedding_version FROM chunks ORDER BY 1, 2"
        ).fetchall()

    return {
        "indexed_documents": indexed_documents,
        "content_hash": content_hash,
        "embeddings": [f"{model} {version}" for model, version in embeddings],
    }


def read_stored_ids(connection_string: str, queries: Sequence[Query]) -> set[str]:
    wanted = [
        document_id
        for query in queries
        for document_id in query.relevant_document_ids + query.misleading_document_ids
    ]
    with psycopg.connect(connection_string) as connection:
        rows = connection.execute(
            """
            SELECT d.external_id
            FROM documents d
            JOIN chunks c ON c.document_id = d.id
            WHERE d.external_id = ANY(%s)
            """,
            (wanted,),
        ).fetchall()
    return {row[0] for row in rows}


def check_corpus(connection_string: str, queries: Sequence[Query], write_manifest: bool) -> dict:
    missing = find_missing_document_ids(queries, read_stored_ids(connection_string, queries))
    if missing:
        raise SystemExit(f"Labelled documents are not in the database: {', '.join(missing)}")

    current = read_corpus_manifest(connection_string)
    if write_manifest:
        MANIFEST_PATH.write_text(json.dumps(current, indent=2) + "\n")
        return current
    if not MANIFEST_PATH.exists():
        raise SystemExit("No corpus manifest yet. Run once with --write-manifest.")

    differences = manifest_differences(json.loads(MANIFEST_PATH.read_text()), current)
    if differences:
        raise SystemExit("The database changed since labelling: " + "; ".join(differences))
    return current


def read_working_tree_state() -> dict:
    def git(*arguments: str) -> str:
        completed = subprocess.run(
            ["git", *arguments], cwd=REPOSITORY_ROOT, capture_output=True, text=True, check=True
        )
        return completed.stdout.strip()

    return {
        "commit": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain", "--untracked-files=no")),
    }


def build_searches(connection_string: str) -> tuple[Searches, dict]:
    from langchain_huggingface import HuggingFaceEmbeddings

    from ingestion.stackoverflow_loader import EMBEDDING_MODEL
    from retrieval import bm25_retriever, chunks_retriever, reranker

    embeddings = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)
    sparse = bm25_retriever.BM25Retriever(conn_str=connection_string)
    dense = chunks_retriever.ChunksRetriever(
        embeddings=embeddings, conn_str=connection_string, rerank=False
    )
    searches = Searches(
        bm25=sparse.ainvoke,
        dense=dense.ainvoke,
        rerank=reranker.rerank,
        final_top_k=chunks_retriever.RETRIEVAL_TOP_K,
    )
    settings = {
        "embedding_model": EMBEDDING_MODEL,
        "bm25_top_k": sparse.k,
        "bm25_min_score": bm25_retriever.BM25_MIN_SCORE,
        "dense_top_k": dense.k,
        "dense_similarity_cutoff": chunks_retriever.RETRIEVAL_SCORE_CUTOFF,
        "final_top_k": chunks_retriever.RETRIEVAL_TOP_K,
        "reranker_model": reranker.RERANKER_MODEL,
        "reranker_max_length": reranker.RERANKER_MAX_LENGTH,
        "rerank_score_cutoff": reranker.RERANK_SCORE_CUTOFF,
        "hosted_reranker_model": reranker.HOSTED_RERANKER_MODEL or None,
        "hosted_rerank_score_cutoff": reranker.HOSTED_RERANK_SCORE_CUTOFF,
    }
    return searches, settings


async def run(questions_path: Path, write_manifest: bool) -> Path:
    from settings import get_settings

    queries = load_queries(questions_path)
    connection_string = get_settings().database_url
    corpus = check_corpus(connection_string, queries, write_manifest)
    searches, retrieval_settings = build_searches(connection_string)

    results = await evaluate_all(queries, searches)
    report = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "questions_file": questions_path.name,
        "questions_hash": hashlib.sha256(questions_path.read_bytes()).hexdigest(),
        "corpus": corpus,
        "retrieval": retrieval_settings,
        "working_tree": read_working_tree_state(),
        "summary": summarise(queries, results),
        "results": results,
    }

    OUTPUT_DIRECTORY.mkdir(exist_ok=True)
    output_path = OUTPUT_DIRECTORY / f"retrieval_{datetime.now():%Y%m%d_%H%M%S}.json"
    output_path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report["summary"], indent=2))
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Score retrieval on the benchmark questions.")
    parser.add_argument("--questions", type=Path, required=True, help="A queries .jsonl file")
    parser.add_argument(
        "--write-manifest",
        action="store_true",
        help="Record the stored documents these labels were made against",
    )
    arguments = parser.parse_args()
    output_path = asyncio.run(run(arguments.questions.resolve(), arguments.write_manifest))
    print(f"Wrote {output_path}")


if __name__ == "__main__":
    main()
