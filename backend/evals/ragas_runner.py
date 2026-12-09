import argparse
import asyncio
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from datasets import Dataset
from langchain_core.globals import set_llm_cache
from langchain_core.runnables import Runnable
from langchain_huggingface import HuggingFaceEmbeddings
from ragas import evaluate
from ragas.llms import LangchainLLMWrapper
from ragas.metrics import (
    AnswerCorrectness,
    AnswerRelevancy,
    Faithfulness,
    LLMContextPrecisionWithoutReference,
    LLMContextRecall,
)
from ragas.run_config import RunConfig

from chain.rag_chain import RagChain, _RagPipelineState
from evals.llm_cache import CACHE_PATH, CompleteOnlyCache
from ingestion.stackoverflow_data_builder import (
    DATA_PATH,
    EVAL_IDS_PATH,
    STACKEXCHANGE_DIR,
    SODatasetBuilder,
)
from ingestion.stackoverflow_loader import CONN_STR
from llm import get_judge_llm, low_reasoning, main_llm
from retrieval.bm25_retriever import BM25_MIN_SCORE, BM25_TOP_K
from retrieval.chunks_retriever import (
    RETRIEVAL_SCORE_CUTOFF,
    RETRIEVAL_TOP_K,
    ChunksRetriever,
)
from retrieval.reranker import RERANK_SCORE_CUTOFF

REPORT_DIR = Path(__file__).resolve().parents[2] / "experiments"
# questions scored first, so a broken endpoint/model fails before the full spend
CANARY_SIZE = 2
ANSWER_ATTEMPTS = 3

# "full" is the default 5-metric suite. "precision-recall" is the reduced retrieval
# pair, for comparisons that do not need to pay for the answer-quality judge calls.
_METRIC_SETS = {
    "full": lambda: [
        Faithfulness(),
        AnswerRelevancy(),
        LLMContextPrecisionWithoutReference(),
        LLMContextRecall(),
        AnswerCorrectness(),
    ],
    "precision-recall": lambda: [
        LLMContextPrecisionWithoutReference(),
        LLMContextRecall(),
    ],
}


async def _run_pipeline(
    rag_chain: Runnable[_RagPipelineState, _RagPipelineState],
    questions: list[dict[str, str]],
    concurrency: int,
) -> list[dict[str, str | list[str]]]:
    semaphore = asyncio.Semaphore(concurrency)

    async def _run_one(q: dict[str, str]) -> dict[str, str | list[str]]:
        async with semaphore:
            for attempt in range(1, ANSWER_ATTEMPTS + 1):
                result = await rag_chain.ainvoke(
                    {"question": q["title"], "memory_context": ""}
                )
                if result.get("answer", "").strip():
                    break
                print(
                    f"Empty answer (attempt {attempt}/{ANSWER_ATTEMPTS}): {q['title']}"
                )
        return {
            "user_input": q["title"],
            "response": result.get("answer", ""),
            "retrieved_contexts": [
                doc.page_content for doc in result.get("source_documents", [])
            ],
            "reference": q["answer"],
        }

    return list(await asyncio.gather(*(_run_one(q) for q in questions)))


def _check_answers(rows: list[dict[str, str | list[str]]]) -> None:
    empty = sum(not str(r["response"]).strip() for r in rows)
    if empty:
        sys.exit(f"INVALID RUN: {empty} empty answers from LLM_MODEL")


"""

get the git commit hash so the eval report can be correlated with the changes during which the eval ran. each eval result will be different as new changes are added and may or may not improve the eval output
"""


def _get_commit_hash() -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], text=True
    ).strip()


async def main(
    sample_size: int,
    dense_only: bool,
    metrics: str,
    workers: int,
    pipeline_concurrency: int,
    use_cache: bool = True,
) -> None:
    judge_llm = get_judge_llm()

    if use_cache:
        CACHE_PATH.parent.mkdir(exist_ok=True)
        set_llm_cache(CompleteOnlyCache(database_path=str(CACHE_PATH)))

    builder = SODatasetBuilder(DATA_PATH, EVAL_IDS_PATH)
    questions = builder.eval_holdout_questions(STACKEXCHANGE_DIR)[:sample_size]

    # reasoning can use up the whole output cap and leave the answer empty.
    # Changes this process only, the app keeps the model default.
    main_llm.extra_body = low_reasoning(os.environ["LLM_BASE_URL"])

    embeddings = HuggingFaceEmbeddings(model=os.environ["EMBEDDING_MODEL"])
    rag_chain_builder = RagChain(embeddings)
    if dense_only:
        rag_chain_builder.retriever = ChunksRetriever(
            embeddings=embeddings, conn_str=CONN_STR, rerank=True
        )
    rag_chain = rag_chain_builder.build()

    metric_set = _METRIC_SETS[metrics]()

    def score(rows: list[dict[str, str | list[str]]], raise_exceptions: bool):
        return evaluate(
            Dataset.from_list(rows),
            metrics=metric_set,
            llm=LangchainLLMWrapper(judge_llm),
            embeddings=embeddings,
            run_config=RunConfig(max_workers=workers, timeout=300),
            raise_exceptions=raise_exceptions,
        )

    canary = await _run_pipeline(
        rag_chain=rag_chain,
        questions=questions[:CANARY_SIZE],
        concurrency=pipeline_concurrency,
    )
    _check_answers(canary)
    score(canary, raise_exceptions=True)

    rows = canary + await _run_pipeline(
        rag_chain=rag_chain,
        questions=questions[CANARY_SIZE:],
        concurrency=pipeline_concurrency,
    )
    _check_answers(rows)

    frame = score(rows, raise_exceptions=False).to_pandas()
    # mean() skips NaN, so a failed judge call would otherwise vanish from the score
    failed = {m.name: int(frame[m.name].isna().sum()) for m in metric_set}
    valid = not any(failed.values())

    REPORT_DIR.mkdir(exist_ok=True)

    report_path = (
        REPORT_DIR / f"ragas_run{datetime.now(UTC).strftime("%Y%m%d_%H%M%S")}.json"
    )

    report_path.write_text(
        json.dumps(
            {
                "valid": valid,
                "failed_scores": failed,
                "commit": _get_commit_hash(),
                "sample_size": len(rows),
                "zero_context_questions": sum(
                    not r["retrieved_contexts"] for r in rows
                ),
                "hybrid_search_enabled": "false" if dense_only else "true",
                "sparse_retriever": "none" if dense_only else "bm25",
                "metrics": metrics,
                "llm_cache": use_cache,
                "llm_model": os.environ["LLM_MODEL"],
                "eval_model": judge_llm.model_name,
                "answer_extra_body": main_llm.extra_body,
                "eval_extra_body": judge_llm.extra_body,
                "retrieval": {
                    "top_k": RETRIEVAL_TOP_K,
                    "dense_score_cutoff": RETRIEVAL_SCORE_CUTOFF,
                    "rerank_score_cutoff": RERANK_SCORE_CUTOFF,
                    "bm25_top_k": BM25_TOP_K,
                    "bm25_min_score": BM25_MIN_SCORE,
                },
                "scores": frame.mean(numeric_only=True).to_dict(),
            },
            indent=2,
        )
    )
    print(f"Wrote {report_path}")
    if not valid:
        sys.exit(f"INVALID RUN: judge calls failed, do not compare scores: {failed}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--sample-size",
        type=int,
        default=50,
        help="Number of held-out questions to evaluate (default 50; full set is 1000)",
    )
    parser.add_argument(
        "--dense-only",
        action="store_true",
        help="Bypass hybrid retrieval, use ChunksRetriever directly (dense-vs-hybrid comparison)",
    )
    parser.add_argument(
        "--metrics",
        choices=list(_METRIC_SETS),
        default="full",
        help="Metric suite to run (default: full 5-metric suite)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Ignore cached LLM replies and pay for a fresh sample",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=2,
        help="Concurrent judge model calls while scoring (default 2). Raise it slowly and watch for rate-limit errors.",
    )
    parser.add_argument(
        "--pipeline-concurrency",
        type=int,
        default=5,
        help="Concurrent questions while building the eval dataset (default 5).",
    )
    args = parser.parse_args()
    asyncio.run(
        main(
            args.sample_size,
            args.dense_only,
            args.metrics,
            args.workers,
            args.pipeline_concurrency,
            not args.no_cache,
        )
    )
