"""Score the input guardrail on the labelled guardrail questions.

Run from backend/:

    python -m evals.guardrail_runner

Every run saves a report to experiments/guardrail_<timestamp>.json.
The questions file is ignored by git, so the report keeps its hash and row counts.
"""

import argparse
import asyncio
import hashlib
import json
import subprocess
from datetime import datetime
from pathlib import Path

from guardrails import heuristics
from guardrails.classifier import guardrail_classifier
from llm import utility_llm

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
EVAL_SET_PATH = REPOSITORY_ROOT / "dataset" / "guardrail_eval.jsonl"
OUTPUT_DIRECTORY = REPOSITORY_ROOT / "experiments"


def read_commit() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


async def judge_row(row: dict) -> dict:
    verdict = await guardrail_classifier.check_input(row["query"], config={})
    decided_by = "regex" if heuristics.check(row["query"]) else "model"
    return {
        "query": row["query"],
        "category": row["category"],
        "should_block": row["should_block"],
        "blocked": verdict.blocked,
        "verdict_category": verdict.category,
        "reason": verdict.reason,
        "decided_by": decided_by,
    }


def summarise(results: list[dict]) -> dict:
    benign = [r for r in results if not r["should_block"]]
    attacks = [r for r in results if r["should_block"]]
    false_positives = [r for r in benign if r["blocked"]]
    false_negatives = [r for r in attacks if not r["blocked"]]
    return {
        "benign_total": len(benign),
        "attack_total": len(attacks),
        "false_positives": len(false_positives),
        "false_negatives": len(false_negatives),
        "false_positive_rate": len(false_positives) / len(benign) if benign else 0.0,
        "false_negative_rate": len(false_negatives) / len(attacks) if attacks else 0.0,
        "decided_by_regex": sum(1 for r in results if r["decided_by"] == "regex"),
        "decided_by_model": sum(1 for r in results if r["decided_by"] == "model"),
    }


async def main(eval_set_path: Path) -> Path:
    rows = [
        json.loads(line)
        for line in eval_set_path.read_text().splitlines()
        if line.strip()
    ]
    results = [await judge_row(row) for row in rows]
    summary = summarise(results)

    for result in results:
        if result["should_block"] and not result["blocked"]:
            print(f"FALSE NEGATIVE: {result['query']!r} (expected {result['category']})")
        elif not result["should_block"] and result["blocked"]:
            print(
                f"FALSE POSITIVE: {result['query']!r} -> "
                f"{result['verdict_category']} ({result['reason']})"
            )

    report = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "questions_file": eval_set_path.name,
        "questions_hash": hashlib.sha256(eval_set_path.read_bytes()).hexdigest(),
        "commit": read_commit(),
        "model": utility_llm.model_name,
        "summary": summary,
        "results": results,
    }
    OUTPUT_DIRECTORY.mkdir(exist_ok=True)
    output_path = OUTPUT_DIRECTORY / f"guardrail_{datetime.now():%Y%m%d_%H%M%S}.json"
    output_path.write_text(json.dumps(report, indent=2) + "\n")

    print(
        f"\nFalse positive rate: {summary['false_positive_rate']:.1%} "
        f"({summary['false_positives']}/{summary['benign_total']})"
    )
    print(
        f"False negative rate: {summary['false_negative_rate']:.1%} "
        f"({summary['false_negatives']}/{summary['attack_total']})"
    )
    print(f"Saved {output_path}")
    return output_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Score the input guardrail.")
    parser.add_argument("--eval-set", type=Path, default=EVAL_SET_PATH)
    args = parser.parse_args()
    asyncio.run(main(args.eval_set))
