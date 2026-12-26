"""Tests for running the eval (with a fake model), recordings, thresholds and the report."""

import asyncio
import json

import pytest

from app.evals import runner
from app.evals.cases import Bug, EvalCase
from app.evals.report import check_thresholds, render_markdown
from app.evals.runner import (
    CaseRun,
    RecordingError,
    from_recording,
    run_case,
    run_cases,
    to_recording,
)
from app.evals.scoring import Found, score_case, summarize
from app.llm.base import (
    FoundProblem,
    LlmError,
    LlmRateLimited,
    LlmRefused,
    ProviderResult,
    ReviewOutput,
)
from app.services.github_client import PullRequestFile
from app.services.review_engine import EngineLimits

PATCH = "@@ -1,2 +1,3 @@\n import os\n+import evil\n x = 1"


def make_case(id="c", kind="bug", bugs=((2, "security"),), files=None) -> EvalCase:
    return EvalCase(
        id=id,
        title="t",
        kind=kind,
        files=files or [PullRequestFile("a.py", "modified", 1, 0, PATCH)],
        bugs=[Bug("a.py", line, cat, "") for line, cat in bugs],
    )


def problem(line=2, category="security", severity="high", path="a.py") -> FoundProblem:
    return FoundProblem(
        file_path=path, line=line, severity=severity, category=category, message="m"
    )


class FakeModel:
    def __init__(self, *answers, tokens=(100, 20), model="claude-haiku-5-5"):
        self.answers = list(answers) or [[]]
        self.tokens = tokens
        self.model = model
        self.calls = 0

    async def review(self, files, instructions=""):
        self.calls += 1
        answer = self.answers[min(self.calls - 1, len(self.answers) - 1)]
        if isinstance(answer, Exception):
            raise answer
        return ProviderResult(
            ReviewOutput(summary="s", findings=list(answer)), *self.tokens, self.model
        )


LIMITS = EngineLimits()


# --- running a case ------------------------------------------------------------------------


async def test_the_findings_tokens_and_time_of_a_case_are_recorded():
    model = FakeModel([problem(2, "security")])

    run = await run_case(model, make_case(), LIMITS)

    assert run.found == [Found("a.py", 2, "security", "high")]
    assert (run.tokens_in, run.tokens_out, run.error, run.refused) == (100, 20, None, 0)
    assert len(run.seconds) == 1 and run.seconds[0] >= 0


async def test_a_finding_about_a_file_the_model_was_not_shown_is_not_counted():
    model = FakeModel([problem(2, path="other.py"), problem(2)])

    run = await run_case(model, make_case(), LIMITS)

    assert [f.file_path for f in run.found] == ["a.py"]


async def test_findings_are_ranked_and_capped_like_a_real_review():
    many = [problem(line, severity="low") for line in (1, 2, 3)] + [problem(3, "bug", "high")]
    model = FakeModel(many)

    run = await run_case(model, make_case(), EngineLimits(max_findings=2))

    assert len(run.found) == 2 and run.found[0].severity == "high"


async def test_a_big_case_is_split_into_chunks_and_the_costs_add_up():
    big = "@@ -1 +1 @@\n+" + "x" * 900
    files = [PullRequestFile(f"f{i}.py", "modified", 1, 0, big) for i in range(3)]
    model = FakeModel([], tokens=(10, 1))

    run = await run_case(model, make_case(files=files), EngineLimits(max_chunk_chars=1200))

    assert model.calls == 3 and len(run.seconds) == 3
    assert (run.tokens_in, run.tokens_out) == (30, 3)


async def test_a_refusal_counts_as_no_findings_and_is_noted():
    run = await run_case(FakeModel(LlmRefused("no")), make_case(), LIMITS)

    assert (run.found, run.refused, run.error) == ([], 1, None)


async def test_a_model_error_marks_the_case_as_not_run():
    run = await run_case(FakeModel(LlmError("overloaded")), make_case(), LIMITS)

    assert run.error == "overloaded" and run.found == []


async def test_a_rate_limit_is_waited_out_and_retried(monkeypatch):
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    model = FakeModel(LlmRateLimited("slow", 5), LlmRateLimited("slow", 500), [problem(2)])

    run = await run_case(model, make_case(), LIMITS)

    assert waits == [5, runner.MAX_WAIT]  # a very long wait is cut down
    assert run.error is None and len(run.found) == 1


async def test_giving_up_after_too_many_rate_limits(monkeypatch):
    async def fake_sleep(seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    model = FakeModel(LlmRateLimited("slow", 1))

    run = await run_case(model, make_case(), LIMITS)

    assert "rate limited" in run.error and model.calls == runner.RATE_LIMIT_RETRIES + 1


async def test_all_cases_run_in_their_own_order_and_not_too_many_at_once():
    active = peak = 0

    class Slow:
        async def review(self, files, instructions=""):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return ProviderResult(ReviewOutput(summary="s", findings=[]), 1, 1, "m")

    cases = [make_case(id=f"c{i}") for i in range(8)]

    runs = await run_cases(Slow(), cases, LIMITS, parallel=3)

    assert [r.case_id for r in runs] == [f"c{i}" for i in range(8)]
    assert peak == 3


# --- recordings ----------------------------------------------------------------------------


def sample_runs():
    return [
        CaseRun("a", [Found("a.py", 2, "security", "high")], 100, 20, [1.5, 0.5], 0, None),
        CaseRun("b", [], 50, 5, [0.25], 1, None),
    ]


def test_a_recording_can_be_saved_and_read_back_unchanged():
    cases = [make_case("a"), make_case("b")]
    data = json.loads(json.dumps(to_recording(sample_runs(), "claude-haiku-5-5")))

    model, runs = from_recording(data, cases)

    assert model == "claude-haiku-5-5"
    assert runs == sample_runs()


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda d: d.update(version=99), "not a version"),
        (lambda d: d.pop("model"), "no model or no cases"),
        (lambda d: d["cases"].pop("b"), "missing"),
        (lambda d: d["cases"].update(zzz=d["cases"]["a"]), "unknown"),
        (lambda d: d["cases"]["a"].pop("tokens_in"), "not recorded correctly"),
        (lambda d: d["cases"]["a"].update(found=[{"line": 1}]), "not recorded correctly"),
        (lambda d: d["cases"]["a"].update(seconds=["fast"]), "not recorded correctly"),
    ],
)
def test_a_recording_that_does_not_fit_the_cases_is_refused(change, words):
    data = json.loads(json.dumps(to_recording(sample_runs(), "m")))
    change(data)

    with pytest.raises(RecordingError, match=words):
        from_recording(data, [make_case("a"), make_case("b")])


def test_something_that_is_not_a_recording_is_refused():
    with pytest.raises(RecordingError):
        from_recording([1, 2], [make_case()])


# --- thresholds ----------------------------------------------------------------------------


def scored(found_lines, kind="bug", bugs=((2, "security"),)):
    case = make_case(kind=kind, bugs=bugs)
    return summarize([score_case(case, [Found("a.py", n, "security") for n in found_lines])])


def test_results_that_meet_every_minimum_pass():
    summary = scored([2])

    failures = check_thresholds(
        summary, [], {"min_precision": 0.9, "min_recall": 0.9, "min_f1": 0.9}
    )

    assert failures == []


def test_each_missed_minimum_is_reported_with_the_numbers():
    summary = scored([2, 90, 91, 92])  # precision 0.25, recall 1.0

    failures = check_thresholds(summary, [], {"min_precision": 0.5, "min_recall": 0.5})

    assert len(failures) == 1 and "precision is 0.250, below the minimum 0.5" in failures[0]


def test_a_maximum_is_checked_the_other_way_round():
    clean = summarize([score_case(make_case(kind="clean", bugs=()), [Found("a.py", 1, "bug")])])

    assert check_thresholds(clean, [], {"max_false_alarm_rate": 0.5}) != []
    assert check_thresholds(clean, [], {"max_false_alarm_rate": 1.0}) == []


def test_a_number_that_cannot_be_computed_fails_its_minimum():
    nothing = summarize([score_case(make_case(bugs=((2, "bug"),)), [])])

    failures = check_thresholds(nothing, [], {"min_precision": 0.1})

    assert "cannot be computed" in failures[0]


def test_an_unknown_threshold_name_is_an_error_not_ignored():
    assert "unknown threshold 'min_speed'" in check_thresholds(scored([2]), [], {"min_speed": 1})[0]


def test_cases_that_could_not_run_fail_the_check_even_without_minimums():
    broken = [CaseRun("x", error="boom")]

    failures = check_thresholds(scored([2]), broken, {})

    assert "could not be run: x" in failures[0]


# --- the report ----------------------------------------------------------------------------


def test_the_report_shows_the_measures_the_cases_and_what_went_wrong():
    cases = [make_case("a", bugs=((2, "security"),)), make_case("b", kind="clean", bugs=())]
    runs = [
        CaseRun("a", [Found("a.py", 90, "bug")], 1000, 200, [1.0]),
        CaseRun("b", [Found("a.py", 1, "bug", "low")], 500, 100, [0.5]),
    ]
    scores = [score_case(c, r.found) for c, r in zip(cases, runs, strict=True)]

    text = render_markdown("claude-haiku-5-5", summarize(scores), scores, runs)

    assert text.startswith("# Eval results: claude-haiku-5-5")
    assert "| Precision (of what it said, how much was right) | 0.0% |" in text
    assert "| Recall (of what was wrong, how much it found) | 0.0% |" in text
    assert "| Clean changes that got a false alarm | 100.0% |" in text
    assert "| a | bug | 0 | 1 | 1 |" in text
    assert "## Missed problems" in text and "- a: a.py:2 (security)" in text
    assert "## False alarms" in text and "- b: a.py:1 (bug, low)" in text
    assert "p50 / p95 | 1.00 s / 1.00 s" in text or "1.00 s" in text


def test_the_report_gives_cost_from_the_price_table_and_says_when_unknown():
    cases = [make_case("a")]
    runs = [CaseRun("a", [], 1_000_000, 0, [1.0])]
    scores = [score_case(cases[0], [])]
    summary = summarize(scores)

    known = render_markdown("claude-haiku-5-5", summary, scores, runs)
    unknown = render_markdown("mystery-1", summary, scores, runs)

    assert "$0.100000" in known
    assert "unknown price" in unknown


def test_a_case_that_could_not_run_is_marked_in_the_table():
    cases = [make_case("a")]
    runs = [CaseRun("a", error="overloaded")]

    text = render_markdown("m", summarize([]), [score_case(cases[0], [])], runs)

    assert "could not run: overloaded" in text
