"""The benchmark question format, the rules a question file must follow, and the rank scores."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ABSENT_SLICE = "absent"
WRONG_CONTEXT_SLICE = "wrong_context"
SLICES = ("paraphrase", "identifier", "version", ABSENT_SLICE, WRONG_CONTEXT_SLICE)
LABEL_CHECKERS = ("nobody", "assistant", "person")

REQUIRED_FIELDS = (
    "query_id",
    "query",
    "slice",
    "answerable",
    "reference_answer",
    "relevant_document_ids",
    "misleading_document_ids",
    "checked_by",
)


class BenchmarkError(ValueError):
    pass


@dataclass(frozen=True)
class Query:
    query_id: str
    query: str
    slice_name: str
    answerable: bool
    reference_answer: str
    relevant_document_ids: tuple[str, ...]
    misleading_document_ids: tuple[str, ...]
    checked_by: str


def find_record_problems(record: dict) -> list[str]:
    missing = [f"missing {name}" for name in REQUIRED_FIELDS if name not in record]
    if missing:
        return missing

    problems = []
    if not isinstance(record["answerable"], bool):
        problems.append("answerable must be true or false")
    if record["checked_by"] not in LABEL_CHECKERS:
        problems.append(f"checked_by must be one of {', '.join(LABEL_CHECKERS)}")

    slice_name = record["slice"]
    relevant = record["relevant_document_ids"]
    misleading = record["misleading_document_ids"]

    if slice_name not in SLICES:
        problems.append(f"unknown slice {slice_name!r}")
    if record["answerable"]:
        if not relevant:
            problems.append("an answerable question needs at least one relevant document")
        if not record["reference_answer"]:
            problems.append("an answerable question needs a reference answer")
        if slice_name == ABSENT_SLICE:
            problems.append("the absent slice is only for questions that cannot be answered")
    else:
        if relevant:
            problems.append("an unanswerable question must not list relevant documents")
        if record["reference_answer"]:
            problems.append("an unanswerable question must not have a reference answer")
        if slice_name != ABSENT_SLICE:
            problems.append("an unanswerable question belongs in the absent slice")
    if slice_name == WRONG_CONTEXT_SLICE and not misleading:
        problems.append("a wrong_context question needs a misleading document")
    if set(relevant) & set(misleading):
        problems.append("a document cannot be both relevant and misleading")

    return problems


def build_query(record: dict) -> Query:
    return Query(
        query_id=record["query_id"],
        query=record["query"],
        slice_name=record["slice"],
        answerable=record["answerable"],
        reference_answer=record["reference_answer"],
        relevant_document_ids=tuple(record["relevant_document_ids"]),
        misleading_document_ids=tuple(record["misleading_document_ids"]),
        checked_by=record["checked_by"],
    )


def load_queries(path: Path) -> list[Query]:
    queries = []
    problems = []
    seen_ids = set()

    for line_number, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        record = json.loads(line)
        location = f"{path.name} line {line_number}"

        record_problems = find_record_problems(record)
        if record_problems:
            problems.extend(f"{location}: {problem}" for problem in record_problems)
            continue

        query = build_query(record)
        if query.query_id in seen_ids:
            problems.append(f"{location}: id {query.query_id} is used more than once")
        seen_ids.add(query.query_id)
        queries.append(query)

    if problems:
        raise BenchmarkError("; ".join(problems))
    return queries


def normalise_question(text: str) -> str:
    return " ".join(text.lower().split())


def find_shared_questions(first: Sequence[Query], second: Sequence[Query]) -> list[str]:
    shared_ids = {query.query_id for query in first} & {query.query_id for query in second}
    shared_questions = {normalise_question(query.query) for query in first} & {
        normalise_question(query.query) for query in second
    }
    return [f"id {query_id}" for query_id in sorted(shared_ids)] + [
        f"question {question!r}" for question in sorted(shared_questions)
    ]


def find_missing_document_ids(queries: Sequence[Query], stored_ids: set[str]) -> list[str]:
    labelled_ids = set()
    for query in queries:
        labelled_ids.update(query.relevant_document_ids)
        labelled_ids.update(query.misleading_document_ids)
    return sorted(labelled_ids - stored_ids)


def recall_at(ranked_ids: Sequence[str], relevant_ids: Sequence[str], k: int) -> float:
    found = set(ranked_ids[:k]) & set(relevant_ids)
    return len(found) / len(set(relevant_ids))


def reciprocal_rank(ranked_ids: Sequence[str], relevant_ids: Sequence[str]) -> float:
    for rank, document_id in enumerate(ranked_ids, start=1):
        if document_id in relevant_ids:
            return 1 / rank
    return 0.0
