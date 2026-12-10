import asyncio
import json
from pathlib import Path

import pytest
from langchain_core.documents import Document

from evals.benchmark import (
    BenchmarkError,
    find_missing_document_ids,
    find_shared_questions,
    load_queries,
    recall_at,
    reciprocal_rank,
)
from evals.retrieval_runner import (
    Searches,
    evaluate_all,
    manifest_differences,
    summarise,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def record(**changes: object) -> dict:
    base = {
        "query_id": "q1",
        "query": "how do I reverse a list",
        "slice": "paraphrase",
        "answerable": True,
        "reference_answer": "Use reversed or slicing.",
        "relevant_document_ids": ["100"],
        "misleading_document_ids": [],
        "checked_by": "nobody",
    }
    return {**base, **changes}


def write_queries(path: Path, *records: dict) -> Path:
    path.write_text("".join(json.dumps(item) + "\n" for item in records))
    return path


def documents(*external_ids: str) -> list[Document]:
    return [
        Document(page_content=f"content {external_id}", metadata={"external_id": external_id})
        for external_id in external_ids
    ]


def fixed_searches(bm25: list[str], dense: list[str]) -> Searches:
    async def search_bm25(query: str) -> list[Document]:
        return documents(*bm25)

    async def search_dense(query: str) -> list[Document]:
        return documents(*dense)

    def keep_order(query: str, candidates: list[Document], top_k: int) -> list[Document]:
        return candidates[:top_k]

    return Searches(bm25=search_bm25, dense=search_dense, rerank=keep_order, final_top_k=2)


def test_loads_a_valid_question(tmp_path: Path) -> None:
    path = write_queries(tmp_path / "queries.jsonl", record())

    queries = load_queries(path)

    assert [query.query_id for query in queries] == ["q1"]
    assert queries[0].relevant_document_ids == ("100",)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"relevant_document_ids": []}, "needs at least one relevant document"),
        ({"reference_answer": ""}, "needs a reference answer"),
        ({"answerable": False, "slice": "absent"}, "must not list relevant documents"),
        ({"slice": "absent"}, "absent slice"),
        ({"slice": "something_else"}, "unknown slice"),
        ({"slice": "wrong_context"}, "needs a misleading document"),
        ({"misleading_document_ids": ["100"]}, "both relevant and misleading"),
        ({"checked_by": "yes"}, "checked_by must be one of"),
    ],
)
def test_rejects_an_invalid_question(tmp_path: Path, changes: dict, message: str) -> None:
    path = write_queries(tmp_path / "queries.jsonl", record(**changes))

    with pytest.raises(BenchmarkError, match=message):
        load_queries(path)


def test_rejects_a_missing_field(tmp_path: Path) -> None:
    incomplete = record()
    del incomplete["answerable"]
    path = write_queries(tmp_path / "queries.jsonl", incomplete)

    with pytest.raises(BenchmarkError, match="missing answerable"):
        load_queries(path)


def test_rejects_a_repeated_id_in_one_file(tmp_path: Path) -> None:
    path = write_queries(tmp_path / "queries.jsonl", record(), record(query="another question"))

    with pytest.raises(BenchmarkError, match="used more than once"):
        load_queries(path)


def test_finds_questions_shared_between_two_sets(tmp_path: Path) -> None:
    development = load_queries(write_queries(tmp_path / "dev.jsonl", record()))
    held_back = load_queries(
        write_queries(tmp_path / "test.jsonl", record(query="  How do I REVERSE a list "))
    )

    shared = find_shared_questions(development, held_back)

    assert shared == ["id q1", "question 'how do i reverse a list'"]


def test_finds_labelled_documents_that_are_not_stored(tmp_path: Path) -> None:
    queries = load_queries(
        write_queries(tmp_path / "queries.jsonl", record(relevant_document_ids=["100", "999"]))
    )

    assert find_missing_document_ids(queries, stored_ids={"100"}) == ["999"]


def test_scores_use_the_rank_of_the_relevant_documents() -> None:
    ranked = ["7", "100", "8", "200"]

    assert recall_at(ranked, ("100", "200"), 2) == 0.5
    assert recall_at(ranked, ("100", "200"), 4) == 1.0
    assert reciprocal_rank(ranked, ("100", "200")) == 0.5
    assert reciprocal_rank(ranked, ("missing",)) == 0.0


def test_separates_a_retrieval_miss_from_absent_evidence(tmp_path: Path) -> None:
    absent = record(
        query_id="q2",
        query="how do I tune a quantum annealer",
        slice="absent",
        answerable=False,
        reference_answer="",
        relevant_document_ids=[],
    )
    queries = load_queries(write_queries(tmp_path / "queries.jsonl", record(), absent))

    results = asyncio.run(evaluate_all(queries, fixed_searches(bm25=["5", "100"], dense=["6", "5"])))
    summary = summarise(queries, results)

    answerable, unanswerable = results
    assert answerable["stages"]["bm25"]["reciprocal_rank"] == 0.5
    assert answerable["stages"]["dense"]["recall_at_5"] == 0.0
    assert answerable["stages"]["candidates"]["recall"] == 1.0
    assert answerable["stages"]["final"]["recall"] == 0.0
    assert "recall" not in unanswerable["stages"]["final"]
    assert summary["counts"] == {"total": 2, "scored": 2, "failed": 0, "labels_checked_by": {"nobody": 2}}
    assert summary["overall"]["bm25"]["reciprocal_rank"] == 0.5
    assert summary["absent"] == {"questions": 1, "returned_nothing": 0}


def test_records_a_failed_question_without_stopping_the_run(tmp_path: Path) -> None:
    queries = load_queries(write_queries(tmp_path / "queries.jsonl", record()))

    async def broken(query: str) -> list[Document]:
        raise ConnectionError("database is down")

    searches = fixed_searches(bm25=[], dense=[])
    broken_searches = Searches(
        bm25=broken, dense=searches.dense, rerank=searches.rerank, final_top_k=2
    )

    results = asyncio.run(evaluate_all(queries, broken_searches))

    assert results[0]["error"] == "ConnectionError: database is down"
    assert summarise(queries, results)["counts"]["failed"] == 1


def test_reports_how_the_stored_documents_changed() -> None:
    recorded = {"indexed_documents": 10, "content_hash": "abc"}
    current = {"indexed_documents": 11, "content_hash": "abc"}

    assert manifest_differences(recorded, current) == ["indexed_documents: 10 then, 11 now"]


def test_committed_question_files_are_valid_and_separate() -> None:
    paths = sorted((REPOSITORY_ROOT / "evals").glob("queries.*.jsonl"))
    assert paths, "no question files found in evals/"

    question_sets = [load_queries(path) for path in paths]

    for position, earlier in enumerate(question_sets):
        for later in question_sets[position + 1 :]:
            assert find_shared_questions(earlier, later) == []
