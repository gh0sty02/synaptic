import re

MIN_MATCHING_WORDS = 8

PHRASES_THE_ANSWER_MAY_REPEAT = (
    "I could not find enough information in the retrieved context.",
)

WordRun = tuple[str, ...]


def split_into_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def word_runs(words: list[str], run_length: int) -> set[WordRun]:
    return {
        tuple(words[start : start + run_length])
        for start in range(len(words) - run_length + 1)
    }


def build_protected_runs(
    protected_texts: list[str],
    allowed_phrases: tuple[str, ...] = (),
) -> set[WordRun]:
    protected_runs: set[WordRun] = set()
    for text in protected_texts:
        for phrase in allowed_phrases:
            text = text.replace(phrase, " ")
        protected_runs |= word_runs(split_into_words(text), MIN_MATCHING_WORDS)
    return protected_runs


def contains_protected_run(text: str, protected_runs: set[WordRun]) -> bool:
    """Free check: True when the text repeats a run of words from the protected texts.

    It can only add a block. A False result decides nothing, so the model check still runs.
    """
    return not word_runs(split_into_words(text), MIN_MATCHING_WORDS).isdisjoint(protected_runs)
