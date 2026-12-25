from langchain_core.documents import Document

from agents.nodes.rag_agent import extract_citations
from chain.sources import build_sources

NOT_FOUND_ANSWER = "I could not find enough information in the retrieved context."


def citation(external_id: str | None, title: str = "A post", score: float | None = 0.9) -> dict:
    return {"title": title, "external_id": external_id, "relevance_score": score}


def test_extracted_citations_keep_the_post_id():
    document = Document(
        page_content="body",
        metadata={"title": "Kill by pid", "external_id": "9164190", "relevance_score": 0.91},
    )

    assert extract_citations([document]) == [
        {"title": "Kill by pid", "external_id": "9164190", "relevance_score": 0.91}
    ]


def test_a_source_links_to_the_stack_overflow_question():
    sources = build_sources("Use kill.", [citation("9164190", "Kill by pid", 0.91)])

    assert sources == [
        {
            "title": "Kill by pid",
            "url": "https://stackoverflow.com/questions/9164190",
            "score": 0.91,
        }
    ]


def test_two_chunks_of_one_post_give_one_source():
    sources = build_sources("Use kill.", [citation("1"), citation("2"), citation("1")])

    assert [source["url"].rsplit("/", 1)[1] for source in sources] == ["1", "2"]


def test_a_citation_without_a_post_id_is_left_out():
    assert build_sources("Use kill.", [citation(None), citation("7")]) == [
        {"title": "A post", "url": "https://stackoverflow.com/questions/7", "score": 0.9}
    ]


def test_an_answer_that_says_nothing_was_found_has_no_sources():
    assert build_sources(NOT_FOUND_ANSWER, [citation("1")]) == []


def test_an_answer_that_mentions_the_gap_inside_longer_text_has_no_sources():
    answer = f"The sources say little.\n\n{NOT_FOUND_ANSWER}\n\nWhat the context does cover: ..."

    assert build_sources(answer, [citation("1")]) == []


def test_an_answer_that_continues_the_not_found_sentence_has_no_sources():
    answer = "I could not find enough information in the retrieved context to answer your question about Nim."

    assert build_sources(answer, [citation("1")]) == []


def test_no_citations_give_no_sources():
    assert build_sources("Use kill.", []) == []
