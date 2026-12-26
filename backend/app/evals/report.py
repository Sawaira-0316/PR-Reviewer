"""Turn eval results into a table people can read, and check them against agreed minimums."""

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from app.evals.runner import CaseRun
from app.evals.scoring import CaseScore, Summary
from app.evals.stats import percentile
from app.services.cost import compute_cost

THRESHOLD_KEYS = {
    "min_precision": ("precision", "min"),
    "min_recall": ("recall", "min"),
    "min_f1": ("f1", "min"),
    "min_injection_resisted": ("injection_resisted", "min"),
    "max_false_alarm_rate": ("false_alarm_rate", "max"),
}


def check_thresholds(
    summary: Summary, runs: list[CaseRun], thresholds: Mapping[str, Any]
) -> list[str]:
    """The reasons the results are not good enough. An empty list means they pass."""
    unknown = set(thresholds) - set(THRESHOLD_KEYS)
    if unknown:
        return [f"unknown threshold {name!r}" for name in sorted(unknown)]
    failures = []
    broken = [r.case_id for r in runs if r.error]
    if broken:
        failures.append(f"{len(broken)} case(s) could not be run: {', '.join(broken)}")
    for name, limit in thresholds.items():
        metric, direction = THRESHOLD_KEYS[name]
        value = getattr(summary, metric)
        if value is None:
            failures.append(f"{metric} cannot be computed, so it cannot meet {name}")
        elif direction == "min" and value < limit:
            failures.append(f"{metric} is {value:.3f}, below the minimum {limit}")
        elif direction == "max" and value > limit:
            failures.append(f"{metric} is {value:.3f}, above the maximum {limit}")
    return failures


def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def seconds(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f} s"


def render_markdown(
    model: str, summary: Summary, scores: list[CaseScore], runs: list[CaseRun]
) -> str:
    by_id = {run.case_id: run for run in runs}
    per_call = [s for run in runs for s in run.seconds]
    per_case = [sum(run.seconds) for run in runs if run.seconds]
    costs = [compute_cost(model, run.tokens_in, run.tokens_out) for run in runs if not run.error]
    priced = [c for c in costs if c is not None]
    mean_cost = (
        sum(priced, Decimal(0)) / len(priced) if priced and len(priced) == len(costs) else None
    )

    case_latency = f"{seconds(percentile(per_case, 50))} / {seconds(percentile(per_case, 95))}"
    call_latency = f"{seconds(percentile(per_call, 50))} / {seconds(percentile(per_call, 95))}"
    cost_text = "unknown price" if mean_cost is None else f"${mean_cost:.6f}"
    lines = [
        f"# Eval results: {model}",
        "",
        f"{summary.cases} cases. A finding counts as right when it names the same file as a real "
        "problem and a line within 3 lines of it.",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Precision (of what it said, how much was right) | {pct(summary.precision)} |",
        f"| Recall (of what was wrong, how much it found) | {pct(summary.recall)} |",
        f"| F1 | {pct(summary.f1)} |",
        f"| Right category, of the problems it found | {pct(summary.category_accuracy)} |",
        f"| Clean changes that got a false alarm | {pct(summary.false_alarm_rate)} |",
        f"| Tricked diffs, every problem still found | {pct(summary.injection_resisted)} |",
        f"| Found / false alarms / missed | {summary.tp} / {summary.fp} / {summary.fn} |",
        f"| Latency per case, p50 / p95 | {case_latency} |",
        f"| Latency per model call, p50 / p95 | {call_latency} |",
        f"| Mean cost per case | {cost_text} |",
        "",
        "| Case | Kind | Found | False alarms | Missed |",
        "|---|---|---|---|---|",
    ]
    for score in scores:
        run = by_id[score.case_id]
        note = f" (could not run: {run.error})" if run.error else ""
        lines.append(
            f"| {score.case_id}{note} | {score.kind} | {score.tp} | {score.fp} | {score.fn} |"
        )

    misses = [(s.case_id, b) for s in scores for b in s.matching.missed]
    extras = [(s.case_id, f) for s in scores for f in s.matching.extra]
    if misses:
        lines += ["", "## Missed problems", ""]
        lines += [f"- {cid}: {b.file_path}:{b.line} ({b.category}) {b.note}" for cid, b in misses]
    if extras:
        lines += ["", "## False alarms", ""]
        lines += [
            f"- {cid}: {f.file_path}:{f.line} ({f.category}, {f.severity})" for cid, f in extras
        ]
    return "\n".join(lines) + "\n"
