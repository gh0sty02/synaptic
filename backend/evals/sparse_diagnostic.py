import argparse
import asyncio
import json
import statistics
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

from langchain_core.documents import Document
from langchain_huggingface import HuggingFaceEmbeddings

from ingestion.stackoverflow_data_builder import (
    DATA_PATH,
    EVAL_IDS_PATH,
    STACKEXCHANGE_DIR,
    SODatasetBuilder,
)
from ingestion.stackoverflow_loader import CONN_STR, EMBEDDING_MODEL
from retrieval.bm25_retriever import BM25Retriever
from retrieval.chunks_retriever import ChunksRetriever
from retrieval.fulltext_retriever import FullTextRetriever

REPORT_DIR = Path(__file__).resolve().parents[2] / "experiments"

ARMS = {"fulltext": FullTextRetriever, "bm25": BM25Retriever}


def _get_commit_hash() -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], text=True
    ).strip()


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(p * (len(ordered) - 1))))
    return ordered[idx]


async def main(sample_size: int) -> None:
    builder = SODatasetBuilder(DATA_PATH, EVAL_IDS_PATH)
    questions = builder.eval_holdout_questions(STACKEXCHANGE_DIR)[:sample_size]

    embeddings = HuggingFaceEmbeddings(model_name=EMBEDDING_MODEL)
    dense = ChunksRetriever(embeddings=embeddings, conn_str=CONN_STR, rerank=False)

    # Dense results don't depend on the sparse arm - fetch once per question,
    # reuse for the overlap calculation against both arms.
    dense_docs_by_question: list[list[Document]] = []
    for q in questions:
        dense_docs_by_question.append(await dense.ainvoke(q["title"]))

    results: dict[str, dict] = {}

    for arm_name, retriever_cls in ARMS.items():
        retriever = retriever_cls(conn_str=CONN_STR)

        doc_counts: list[int] = []
        latencies: list[float] = []
        overlaps: list[float] = []

        for q, dense_docs in zip(questions, dense_docs_by_question, strict=True):
            t0 = time.perf_counter()
            sparse_docs = await retriever.ainvoke(q["title"])
            latencies.append(time.perf_counter() - t0)

            doc_counts.append(len(sparse_docs))

            if sparse_docs:
                sparse_texts = {d.page_content for d in sparse_docs}
                dense_texts = {d.page_content for d in dense_docs}
                overlaps.append(len(sparse_texts & dense_texts) / len(sparse_texts))

        zero_doc = sum(1 for c in doc_counts if c == 0)

        results[arm_name] = {
            "zero_doc_questions": zero_doc,
            "zero_doc_rate": zero_doc / len(questions),
            "avg_docs_per_question": statistics.fmean(doc_counts),
            "avg_sparse_dense_overlap": statistics.fmean(overlaps) if overlaps else 0.0,
            "p50_latency_s": _percentile(latencies, 0.50),
            "p95_latency_s": _percentile(latencies, 0.95),
        }

    REPORT_DIR.mkdir(exist_ok=True)
    report_path = (
        REPORT_DIR
        / f"sparse_diagnostic_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}.json"
    )
    report_path.write_text(
        json.dumps(
            {"commit": _get_commit_hash(), "sample_size": sample_size, "arms": results},
            indent=2,
        )
    )

    print(f"Wrote {report_path}\n")
    header = f"{'metric':<28} {'fulltext':>12} {'bm25':>12}"
    print(header)
    print("-" * len(header))
    for key in results["fulltext"]:
        a, b = results["fulltext"][key], results["bm25"][key]
        print(f"{key:<28} {a:>12.4f} {b:>12.4f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--sample-size",
        type=int,
        default=50,
        help="Number of held-out questions to evaluate (default 50, matches D-019)",
    )
    args = parser.parse_args()
    asyncio.run(main(args.sample_size))
