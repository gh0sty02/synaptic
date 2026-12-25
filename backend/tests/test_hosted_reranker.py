import importlib
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.documents import Document

from retrieval import reranker

SETTING_NAMES = (
    "RERANKER_MODEL",
    "RERANKER_MAX_LENGTH",
    "RERANK_SCORE_CUTOFF",
    "HOSTED_RERANKER_MODEL",
    "HOSTED_RERANK_SCORE_CUTOFF",
    "HOSTED_RERANK_TIMEOUT_SECONDS",
    "HOSTED_RERANK_MAX_CHARACTERS",
)
HOSTED_MODEL = "cohere/rerank-5-fast"
ENDPOINT = SimpleNamespace(
    llm=SimpleNamespace(base_url="https://openrouter.test/api/v1/", api_key="test-key")
)


class FakeEncoder:
    scores: list[float] = []

    def __init__(self, model_name, model_kwargs=None):
        self.max_length = 8192

    def predict(self, pairs):
        return self.scores[: len(pairs)]


class FakeNetwork:
    def __init__(self):
        self.calls = []
        self.outcome = None

    def reply_with_scores(self, scores):
        results = [{"index": index, "relevance_score": score} for index, score in enumerate(scores)]
        self.outcome = (200, {"results": results})

    def post(self, url, *, headers, json, timeout):
        self.calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        if isinstance(self.outcome, Exception):
            raise self.outcome
        status, body = self.outcome
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))


@pytest.fixture
def load_reranker(monkeypatch):
    def load(**settings):
        for name in SETTING_NAMES:
            monkeypatch.delenv(name, raising=False)
        for name, value in settings.items():
            monkeypatch.setenv(name, value)
        module = importlib.reload(reranker)
        network = FakeNetwork()
        monkeypatch.setattr(module.httpx, "post", network.post)
        monkeypatch.setattr(module, "get_settings", lambda: ENDPOINT)
        monkeypatch.setattr(module, "CrossEncoder", FakeEncoder)
        monkeypatch.setattr(FakeEncoder, "scores", [])
        return module, network

    yield load
    monkeypatch.undo()
    importlib.reload(reranker)


def posts(*names):
    return [Document(page_content=name, metadata={"title": name}) for name in names]


def titles(documents):
    return [document.metadata["title"] for document in documents]


def test_sends_the_question_and_the_cut_posts_to_the_hosted_model(load_reranker):
    module, network = load_reranker(
        HOSTED_RERANKER_MODEL=HOSTED_MODEL, HOSTED_RERANK_MAX_CHARACTERS="10"
    )
    network.reply_with_scores([0.9, 0.9])
    long_post = Document(page_content="x" * 50, metadata={"title": "long"})
    short_post = Document(page_content="short", metadata={"title": "short"})

    module.rerank("how do I undo a commit", [long_post, short_post], 3)

    call = network.calls[0]
    assert call["url"] == "https://openrouter.test/api/v1/rerank"
    assert call["headers"]["Authorization"] == "Bearer test-key"
    assert call["json"] == {
        "model": HOSTED_MODEL,
        "query": "how do I undo a commit",
        "documents": ["x" * 10, "short"],
        "top_n": 2,
    }


def test_keeps_posts_at_or_above_the_hosted_cutoff_best_first(load_reranker):
    module, network = load_reranker(HOSTED_RERANKER_MODEL=HOSTED_MODEL)
    network.reply_with_scores([0.2, 0.9, 0.5, 0.7])

    kept = module.rerank("question", posts("a", "b", "c", "d"), 3)

    assert titles(kept) == ["b", "d", "c"]
    assert [document.metadata["relevance_score"] for document in kept] == [0.9, 0.7, 0.5]
    assert titles(module.rerank("question", posts("a", "b", "c", "d"), 2)) == ["b", "d"]


def test_scores_are_matched_to_posts_by_index_not_by_reply_order(load_reranker):
    module, network = load_reranker(HOSTED_RERANKER_MODEL=HOSTED_MODEL)
    network.outcome = (
        200,
        {
            "results": [
                {"index": 2, "relevance_score": 0.9},
                {"index": 0, "relevance_score": 0.6},
                {"index": 1, "relevance_score": 0.1},
            ]
        },
    )

    kept = module.rerank("question", posts("a", "b", "c"), 3)

    assert titles(kept) == ["c", "a"]


def test_returns_nothing_when_every_post_is_below_the_hosted_cutoff(load_reranker):
    module, network = load_reranker(HOSTED_RERANKER_MODEL=HOSTED_MODEL)
    network.reply_with_scores([0.1, 0.49])

    assert module.rerank("question", posts("a", "b"), 3) == []


def test_hosted_success_never_loads_the_local_model(load_reranker):
    module, network = load_reranker(HOSTED_RERANKER_MODEL=HOSTED_MODEL)
    network.reply_with_scores([0.9])

    module.rerank("question", posts("a"), 3)

    assert module._encoder is None


def test_hosted_cutoff_timeout_and_post_length_come_from_their_own_settings(load_reranker):
    module, network = load_reranker(
        HOSTED_RERANKER_MODEL=HOSTED_MODEL,
        HOSTED_RERANK_SCORE_CUTOFF="0.8",
        HOSTED_RERANK_TIMEOUT_SECONDS="3",
    )
    network.reply_with_scores([0.7, 0.85])

    kept = module.rerank("question", posts("a", "b"), 3)

    assert titles(kept) == ["b"]
    assert network.calls[0]["timeout"] == 3.0
    assert module.HOSTED_RERANK_MAX_CHARACTERS == 4000


def test_hosted_reranker_is_off_unless_a_model_is_set(load_reranker, monkeypatch):
    module, network = load_reranker()
    monkeypatch.setattr(FakeEncoder, "scores", [0.9, 0.6])

    kept = module.rerank("question", posts("a", "b"), 3)

    assert titles(kept) == ["a"]
    assert network.calls == []


def test_no_posts_means_no_request(load_reranker):
    module, network = load_reranker(HOSTED_RERANKER_MODEL=HOSTED_MODEL)

    assert module.rerank("question", [], 3) == []
    assert network.calls == []


FAILURES = {
    "timeout": httpx.ReadTimeout("too slow"),
    "connection": httpx.ConnectError("down"),
    "server_error": (500, {"error": "unavailable"}),
    "rate_limited": (429, {"error": "slow down"}),
    "no_results": (200, {"unexpected": []}),
    "missing_score": (200, {"results": [{"index": 0, "relevance_score": 0.9}]}),
    "repeated_index": (
        200,
        {"results": [{"index": 0, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.9}]},
    ),
    "unknown_index": (
        200,
        {"results": [{"index": 0, "relevance_score": 0.9}, {"index": 5, "relevance_score": 0.9}]},
    ),
}


@pytest.mark.parametrize("failure", FAILURES.values(), ids=FAILURES.keys())
def test_falls_back_to_the_local_model_and_its_own_cutoff(
    load_reranker, monkeypatch, caplog, failure
):
    module, network = load_reranker(HOSTED_RERANKER_MODEL=HOSTED_MODEL)
    network.outcome = failure
    monkeypatch.setattr(FakeEncoder, "scores", [0.6, 0.9])

    with caplog.at_level("WARNING"):
        kept = module.rerank("question", posts("a", "b"), 3)

    assert titles(kept) == ["b"]
    assert any("hosted reranker failed" in record.message for record in caplog.records)
