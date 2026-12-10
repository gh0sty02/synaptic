import importlib

import pytest
import torch
from langchain_core.documents import Document

from retrieval import reranker

SETTING_NAMES = ("RERANKER_MODEL", "RERANKER_MAX_LENGTH", "RERANK_SCORE_CUTOFF")


class FakeEncoder:
    own_limit = 8192
    scores: list[float] = []

    def __init__(self, model_name, model_kwargs=None):
        self.model_name = model_name
        self.model_kwargs = model_kwargs
        self.max_length = self.own_limit

    def predict(self, pairs):
        return self.scores[: len(pairs)]


@pytest.fixture
def load_reranker(monkeypatch):
    def load(**settings):
        for name in SETTING_NAMES:
            monkeypatch.delenv(name, raising=False)
        for name, value in settings.items():
            monkeypatch.setenv(name, value)
        module = importlib.reload(reranker)
        monkeypatch.setattr(module, "CrossEncoder", FakeEncoder)
        return module

    yield load
    monkeypatch.undo()
    importlib.reload(reranker)


def posts(*names):
    return [Document(page_content=name, metadata={"title": name}) for name in names]


def test_defaults_are_the_chosen_model_input_limit_and_minimum_score(load_reranker):
    module = load_reranker()

    encoder = module._get_encoder()

    assert encoder.model_name == "Alibaba-NLP/gte-reranker-modernbert-base"
    assert encoder.max_length == 1024
    assert module.RERANK_SCORE_CUTOFF == 0.82


def test_settings_replace_the_model_input_limit_and_minimum_score(load_reranker):
    module = load_reranker(
        RERANKER_MODEL="another/model", RERANKER_MAX_LENGTH="256", RERANK_SCORE_CUTOFF="0"
    )

    encoder = module._get_encoder()

    assert encoder.model_name == "another/model"
    assert encoder.max_length == 256
    assert module.RERANK_SCORE_CUTOFF == 0


def test_input_limit_never_exceeds_what_the_model_can_read(load_reranker, monkeypatch):
    monkeypatch.setattr(FakeEncoder, "own_limit", 512)
    module = load_reranker()

    assert module._get_encoder().max_length == 512


@pytest.mark.parametrize(
    ("has_graphics_card", "precision"), [(True, torch.float16), (False, torch.float32)]
)
def test_half_precision_is_used_only_with_a_graphics_card(
    load_reranker, monkeypatch, has_graphics_card, precision
):
    monkeypatch.setattr(torch.cuda, "is_available", lambda: has_graphics_card)
    module = load_reranker()

    assert module._get_encoder().model_kwargs == {"dtype": precision}


def test_only_the_best_posts_at_or_above_the_minimum_score_are_kept(load_reranker, monkeypatch):
    monkeypatch.setattr(FakeEncoder, "scores", [0.5, 0.9, 0.82, 0.95])
    module = load_reranker()

    kept = module.rerank("question", posts("weak", "good", "on the line", "best"), top_k=3)

    assert [post.page_content for post in kept] == ["best", "good", "on the line"]


def test_nothing_is_returned_when_every_post_is_below_the_minimum_score(
    load_reranker, monkeypatch
):
    monkeypatch.setattr(FakeEncoder, "scores", [0.81, 0.70])
    module = load_reranker()

    assert module.rerank("question", posts("first", "second"), top_k=3) == []
