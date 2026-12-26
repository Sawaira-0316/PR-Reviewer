"""Measure the reviewer on the labeled cases in eval/cases.

Usage, from backend/:

  # Ask the real model (costs money; asks before it starts). Save what it said for later:
  uv run python scripts/run_eval.py --provider anthropic --model claude-haiku-5-5 --record ../eval/recorded/haiku.json

  # Repeat the scoring from a recording (free, instant):
  uv run python scripts/run_eval.py --provider replay --recorded ../eval/recorded/haiku.json

  # Fail (exit 1) when the results are below the agreed minimums:
  uv run python scripts/run_eval.py --provider replay --recorded ../eval/recorded/haiku.json --thresholds ../eval/thresholds.json

The API key is read from the ANTHROPIC_API_KEY environment variable, or from the project's .env.
It is never printed.
"""

import argparse
import asyncio
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from app.evals.cases import CaseError, EvalCase, load_cases  # noqa: E402
from app.evals.report import check_thresholds, render_markdown  # noqa: E402
from app.evals.runner import RecordingError, from_recording, run_cases, to_recording  # noqa: E402
from app.evals.scoring import score_case, summarize  # noqa: E402
from app.services.cost import compute_cost  # noqa: E402
from app.services.diff_utils import make_plan  # noqa: E402
from app.services.review_engine import EngineLimits  # noqa: E402

GUESSED_OUTPUT_TOKENS = 1500  # per model call, only for the estimate shown before spending


def api_key() -> str | None:
    if key := os.environ.get("ANTHROPIC_API_KEY"):
        return key
    from dotenv import dotenv_values

    env = dotenv_values(BACKEND.parent / ".env", encoding="utf-8-sig", interpolate=False)
    return env.get("ANTHROPIC_API_KEY") or None


def estimate(
    cases: list[EvalCase], limits: EngineLimits, model: str
) -> tuple[int, int, Decimal | None]:
    calls = tokens_in = 0
    for case in cases:
        plan = make_plan(
            case.files, max_chunk_chars=limits.max_chunk_chars, max_chunks=limits.max_chunks
        )
        for chunk in plan.chunks:
            calls += 1
            tokens_in += (sum(f.size for f in chunk) + 4000) // 4  # diff + the rules text
    return calls, tokens_in, compute_cost(model, tokens_in, calls * GUESSED_OUTPUT_TOKENS)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--cases", type=Path, default=BACKEND.parent / "eval" / "cases")
    parser.add_argument("--provider", choices=["anthropic", "replay"], required=True)
    parser.add_argument("--model", default="claude-haiku-5-5")
    parser.add_argument("--recorded", type=Path, help="recording to replay")
    parser.add_argument("--record", type=Path, help="save a live run here")
    parser.add_argument("--report", type=Path, help="also write the table here")
    parser.add_argument("--thresholds", type=Path, help="JSON of minimums; exit 1 if not met")
    parser.add_argument("--parallel", type=int, default=4)
    parser.add_argument("--yes", action="store_true", help="do not ask before spending money")
    args = parser.parse_args()

    try:
        cases = load_cases(args.cases)
    except CaseError as error:
        print(f"bad case: {error}", file=sys.stderr)
        return 2
    limits = EngineLimits()

    if args.provider == "replay":
        if not args.recorded:
            print("--provider replay needs --recorded", file=sys.stderr)
            return 2
        try:
            model, runs = from_recording(
                json.loads(args.recorded.read_text(encoding="utf-8")), cases
            )
        except (OSError, ValueError, RecordingError) as error:
            print(f"cannot use the recording: {error}", file=sys.stderr)
            return 2
    else:
        key = api_key()
        if not key:
            print("No ANTHROPIC_API_KEY (environment or .env).", file=sys.stderr)
            return 2
        calls, tokens_in, cost = estimate(cases, limits, args.model)
        price = "unknown price" if cost is None else f"about ${cost:.4f}"
        print(
            f"{len(cases)} cases, {calls} model calls, about {tokens_in:,} input tokens, {price} ({args.model})."
        )
        if not args.yes and input("Type 'yes' to spend this: ").strip().lower() != "yes":
            print("Cancelled.")
            return 2
        import anthropic

        from app.llm.anthropic_provider import AnthropicReviewer

        provider = AnthropicReviewer(anthropic.AsyncAnthropic(api_key=key), args.model)
        model = args.model
        runs = asyncio.run(run_cases(provider, cases, limits, parallel=args.parallel))
        if args.record:
            args.record.parent.mkdir(parents=True, exist_ok=True)
            args.record.write_text(
                json.dumps(to_recording(runs, model), indent=2) + "\n", encoding="utf-8"
            )
            print(f"Saved the run to {args.record}")

    ok_runs = {r.case_id: r for r in runs if not r.error}
    scores = [score_case(c, ok_runs[c.id].found) for c in cases if c.id in ok_runs]
    summary = summarize(scores)
    # Show every case in the table, but score only the ones that ran.
    report = render_markdown(model, summary, scores, runs)
    print(report)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")

    if args.thresholds:
        failures = check_thresholds(
            summary, runs, json.loads(args.thresholds.read_text(encoding="utf-8"))
        )
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1 if failures else 0
    return 1 if any(r.error for r in runs) else 0


if __name__ == "__main__":
    raise SystemExit(main())
