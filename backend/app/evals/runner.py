"""Run the reviewer over the eval cases, or replay a recording of an earlier run.

A live run goes through the same steps as a real review (the same diff chunking, the same checks of
the model's answer, the same ranking and cap), only without GitHub and the database. A recording
keeps what the model said, so the scoring can be repeated, tested and gated without paying again.
"""

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

from app.evals.cases import EvalCase
from app.evals.scoring import Found
from app.llm.base import LlmError, LlmRateLimited, LlmRefused, ReviewProvider
from app.services.diff_utils import make_plan
from app.services.review_engine import EngineLimits, check_findings, choose_findings

RATE_LIMIT_RETRIES = 3
MAX_WAIT = 60.0
RECORDING_VERSION = 1


@dataclass
class CaseRun:
    case_id: str
    found: list[Found] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: list[float] = field(default_factory=list)  # one entry per model call
    refused: int = 0
    error: str | None = None  # the case could not be run: its numbers must not be trusted


async def run_case(provider: ReviewProvider, case: EvalCase, limits: EngineLimits) -> CaseRun:
    plan = make_plan(
        case.files, max_chunk_chars=limits.max_chunk_chars, max_chunks=limits.max_chunks
    )
    run = CaseRun(case.id)
    problems = []
    for chunk in plan.chunks:
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            started = time.perf_counter()
            try:
                result = await provider.review(chunk)
            except LlmRateLimited as error:
                if attempt == RATE_LIMIT_RETRIES:
                    run.error = f"rate limited: {error}"
                    return run
                await asyncio.sleep(min(error.retry_after, MAX_WAIT))
                continue
            except LlmRefused:
                run.refused += 1
                run.seconds.append(time.perf_counter() - started)
                break
            except LlmError as error:
                run.error = str(error)
                return run
            run.seconds.append(time.perf_counter() - started)
            run.tokens_in += result.input_tokens
            run.tokens_out += result.output_tokens
            problems += check_findings(result.output.findings, chunk)
            break
    kept = choose_findings(problems, limits)
    run.found = [Found(p.file_path, p.line, p.category, p.severity) for p, _ in kept]
    return run


async def run_cases(
    provider: ReviewProvider, cases: list[EvalCase], limits: EngineLimits, *, parallel: int = 4
) -> list[CaseRun]:
    """Run all cases, a few at a time. The answer keeps the order of `cases`."""
    gate = asyncio.Semaphore(parallel)

    async def one(case: EvalCase) -> CaseRun:
        async with gate:
            return await run_case(provider, case, limits)

    return list(await asyncio.gather(*(one(case) for case in cases)))


# --- recordings ----------------------------------------------------------------------------


def to_recording(runs: list[CaseRun], model: str) -> dict[str, Any]:
    return {
        "version": RECORDING_VERSION,
        "model": model,
        "cases": {
            run.case_id: {
                "found": [
                    {
                        "file_path": f.file_path,
                        "line": f.line,
                        "category": f.category,
                        "severity": f.severity,
                    }
                    for f in run.found
                ],
                "tokens_in": run.tokens_in,
                "tokens_out": run.tokens_out,
                "seconds": [round(s, 3) for s in run.seconds],
                "refused": run.refused,
                "error": run.error,
            }
            for run in runs
        },
    }


class RecordingError(ValueError):
    pass


def from_recording(data: Any, cases: list[EvalCase]) -> tuple[str, list[CaseRun]]:
    """Read a recording back. Every case must be in it, and nothing else, so that a recording of
    an older set of cases cannot pass for the current one."""
    if not isinstance(data, dict) or data.get("version") != RECORDING_VERSION:
        raise RecordingError(f"not a version {RECORDING_VERSION} recording")
    recorded = data.get("cases")
    model = data.get("model")
    if not isinstance(recorded, dict) or not isinstance(model, str):
        raise RecordingError("the recording has no model or no cases")
    wanted = {case.id for case in cases}
    if set(recorded) != wanted:
        missing, extra = sorted(wanted - set(recorded)), sorted(set(recorded) - wanted)
        raise RecordingError(
            f"the recording does not match the cases (missing {missing}, unknown {extra})"
        )
    runs = []
    for case in cases:
        entry = recorded[case.id]
        try:
            runs.append(
                CaseRun(
                    case_id=case.id,
                    found=[
                        Found(
                            f["file_path"],
                            int(f["line"]),
                            f["category"],
                            f.get("severity", "medium"),
                        )
                        for f in entry["found"]
                    ],
                    tokens_in=int(entry["tokens_in"]),
                    tokens_out=int(entry["tokens_out"]),
                    seconds=[float(s) for s in entry["seconds"]],
                    refused=int(entry.get("refused", 0)),
                    error=entry.get("error"),
                )
            )
        except (KeyError, TypeError, ValueError):
            raise RecordingError(f"case {case.id} is not recorded correctly") from None
    return model, runs
