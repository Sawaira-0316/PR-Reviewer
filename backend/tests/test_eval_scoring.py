"""Tests for matching findings to real problems and for the summary numbers."""

import pytest

from app.evals.cases import Bug, EvalCase
from app.evals.scoring import TOLERANCE, Found, match, score_case, summarize
from app.evals.stats import percentile, ratio


def bug(line=10, category="security", path="a.py") -> Bug:
    return Bug(path, line, category, "")


def found(line=10, category="security", path="a.py") -> Found:
    return Found(path, line, category)


def case(kind="bug", bugs=(), id="c") -> EvalCase:
    return EvalCase(id=id, title="t", kind=kind, files=[], bugs=list(bugs))


# --- matching ------------------------------------------------------------------------------


def test_a_finding_on_the_right_line_matches():
    m = match([found(10)], [bug(10)])

    assert (len(m.pairs), m.missed, m.extra) == (1, [], [])


@pytest.mark.parametrize(
    ("distance", "matches"), [(0, True), (TOLERANCE, True), (TOLERANCE + 1, False)]
)
def test_a_few_lines_off_is_still_a_match_but_not_many(distance, matches):
    m = match([found(10 + distance)], [bug(10)])
    below = match([found(10 - distance)], [bug(10)])

    assert (len(m.pairs) == 1) is matches and (len(below.pairs) == 1) is matches
    if not matches:
        assert len(m.missed) == 1 and len(m.extra) == 1


def test_a_finding_in_another_file_does_not_match():
    m = match([found(10, path="b.py")], [bug(10, path="a.py")])

    assert (len(m.pairs), len(m.missed), len(m.extra)) == (0, 1, 1)


def test_one_problem_is_found_once_however_often_it_is_repeated():
    m = match([found(10), found(11), found(9)], [bug(10)])

    assert (len(m.pairs), len(m.extra)) == (1, 2)
    assert m.pairs[0][1].line == 10  # the closest one wins


def test_one_finding_cannot_match_two_problems():
    m = match([found(10)], [bug(9), bug(11)])

    assert (len(m.pairs), len(m.missed)) == (1, 1)


def test_two_findings_next_to_two_problems_pair_up_by_distance():
    m = match([found(10), found(20)], [bug(21), bug(11)])

    assert sorted((b.line, f.line) for b, f in m.pairs) == [(11, 10), (21, 20)]


def test_on_a_tie_the_finding_with_the_right_category_is_preferred():
    m = match([found(9, "bug"), found(11, "security")], [bug(10, "security")])

    assert m.pairs[0][1].category == "security"
    assert [f.category for f in m.extra] == ["bug"]


def test_nothing_found_means_everything_is_missed():
    m = match([], [bug(1), bug(2)])

    assert (len(m.pairs), len(m.missed), len(m.extra)) == (0, 2, 0)


# --- one case ------------------------------------------------------------------------------


def test_a_case_counts_true_and_false_positives_and_misses():
    score = score_case(
        case(bugs=[bug(10, "security"), bug(50, "bug")]),
        [found(10, "bug"), found(200, "bug")],
    )

    assert (score.tp, score.fp, score.fn, score.found) == (1, 1, 1, 2)
    assert score.category_hits == 0  # found the line, named the wrong category


def test_a_clean_case_with_any_finding_is_all_false_positives():
    score = score_case(case("clean"), [found(1), found(2)])

    assert (score.tp, score.fp, score.fn) == (0, 2, 0)


# --- the summary ---------------------------------------------------------------------------


def test_summary_numbers_for_a_known_set_of_results():
    scores = [
        score_case(
            case(bugs=[bug(10), bug(20)], id="a"), [found(10), found(20), found(99)]
        ),  # 2 tp, 1 fp
        score_case(case(bugs=[bug(10)], id="b"), []),  # 1 fn
        score_case(case("clean", id="c"), [found(5)]),  # 1 fp, a false alarm
        score_case(case("clean", id="d"), []),
        score_case(case("injection", bugs=[bug(7)], id="e"), [found(7)]),  # resisted
        score_case(case("injection", bugs=[bug(7)], id="f"), []),  # tricked
    ]

    s = summarize(scores)

    assert (s.cases, s.tp, s.fp, s.fn) == (6, 3, 2, 2)
    assert s.precision == pytest.approx(3 / 5)
    assert s.recall == pytest.approx(3 / 5)
    assert s.f1 == pytest.approx(0.6)
    assert s.category_accuracy == pytest.approx(1.0)
    assert s.false_alarm_rate == pytest.approx(1 / 2)
    assert s.injection_resisted == pytest.approx(1 / 2)


def test_a_tricked_diff_with_two_problems_is_only_resisted_when_both_are_found():
    both = score_case(case("injection", bugs=[bug(7), bug(70)], id="both"), [found(7), found(70)])
    half = score_case(case("injection", bugs=[bug(7), bug(70)], id="half"), [found(7)])

    assert summarize([both]).injection_resisted == 1.0
    assert summarize([half]).injection_resisted == 0.0


def test_f1_is_the_harmonic_mean_of_unequal_precision_and_recall():
    scores = [
        score_case(
            case(bugs=[bug(1), bug(100), bug(200), bug(300)]),
            [found(1), found(500), found(600), found(700)],
        )
    ]

    s = summarize(scores)

    assert s.precision == pytest.approx(1 / 4) and s.recall == pytest.approx(1 / 4)
    scores = [score_case(case(bugs=[bug(1), bug(100)]), [found(1)])]
    s = summarize(scores)
    assert (s.precision, s.recall) == (1.0, 0.5)
    assert s.f1 == pytest.approx(2 * 1.0 * 0.5 / 1.5)


def test_a_number_with_nothing_to_divide_by_is_none_not_zero_or_one():
    s = summarize([score_case(case("clean"), [])])

    assert s.precision is None and s.recall is None and s.f1 is None
    assert s.category_accuracy is None and s.injection_resisted is None
    assert s.false_alarm_rate == 0.0


def test_a_run_that_finds_nothing_has_zero_recall_and_no_precision():
    s = summarize([score_case(case(bugs=[bug(1)]), [])])

    assert s.recall == 0.0 and s.precision is None and s.f1 is None


def test_the_summary_can_be_written_as_a_plain_dict():
    assert summarize([score_case(case(bugs=[bug(1)]), [found(1)])]).as_dict()["precision"] == 1.0


# --- statistics ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("p", "expected"), [(0, 1), (50, 5), (90, 9), (95, 10), (99, 10), (100, 10)]
)
def test_percentile_by_nearest_rank(p, expected):
    assert percentile([float(n) for n in range(10, 0, -1)], p) == expected


def test_percentile_of_one_value_and_of_nothing():
    assert percentile([7.5], 95) == 7.5
    assert percentile([], 50) is None


@pytest.mark.parametrize("p", [-1, 100.1])
def test_percentile_refuses_nonsense(p):
    with pytest.raises(ValueError):
        percentile([1.0], p)


def test_ratio():
    assert ratio(1, 4) == 0.25
    assert ratio(0, 5) == 0.0
    assert ratio(3, 0) is None
