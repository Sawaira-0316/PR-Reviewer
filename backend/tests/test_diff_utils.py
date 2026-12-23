"""Tests for choosing, numbering and grouping the changed files of a pull request."""

import pytest

from app.services.diff_utils import (
    commentable_lines,
    make_plan,
    matches_ignore,
    number_patch,
    why_skip,
)
from app.services.github_client import PullRequestFile

PATCH = "\n".join(
    [
        "@@ -1,4 +1,5 @@",
        " import os",
        "-import sys",
        "+import json",
        "+import re",
        " ",
        " def f():",
        "@@ -10,3 +11,4 @@ def g():",
        "     a = 1",
        "+    b = 2",
        "     return a",
        "\\ No newline at end of file",
    ]
)


def file(name="app/a.py", patch="@@ -1 +1 @@\n+x", status="modified") -> PullRequestFile:
    return PullRequestFile(name, status, additions=1, deletions=0, patch=patch)


# --- which lines can take a comment --------------------------------------------------------


def test_added_and_unchanged_lines_can_take_a_comment_but_removed_lines_cannot():
    assert commentable_lines(PATCH) == {1, 2, 3, 4, 5, 11, 12, 13}


def test_the_second_hunk_restarts_the_count_from_its_own_header():
    assert 11 in commentable_lines(PATCH)
    assert 6 not in commentable_lines(PATCH)  # between the hunks: not in the diff


def test_an_empty_or_odd_patch_has_no_lines():
    assert commentable_lines("") == frozenset()
    assert commentable_lines("not a diff at all") == frozenset()


def test_text_before_the_first_hunk_is_not_counted_as_a_line():
    assert commentable_lines("+looks like an added line\n@@ -1 +5 @@\n+real") == {5}


def test_a_trailing_newline_does_not_invent_a_line():
    assert commentable_lines("@@ -1 +1 @@\n+only\n") == {1}


def test_the_numbered_patch_counts_the_lines_for_the_model():
    numbered = number_patch(PATCH).split("\n")
    assert numbered[0] == "@@ -1,4 +1,5 @@"
    assert numbered[1] == "     1  import os"
    assert numbered[2] == "       -import sys"  # removed: no number
    assert numbered[3] == "     2 +import json"
    assert numbered[7] == "@@ -10,3 +11,4 @@ def g():"
    assert numbered[8] == "    11      a = 1"  # second hunk starts at its own number
    assert numbered[-1] == "\\ No newline at end of file"


# --- which files are worth reviewing -------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("package-lock.json", "lock file"),
        ("web/uv.lock", "lock file"),
        ("static/app.min.js", "generated or non-code file"),
        ("logo.PNG", "generated or non-code file"),
        ("node_modules/x/index.js", "generated or third-party folder"),
        ("src/vendor/lib.py", "generated or third-party folder"),
    ],
)
def test_files_nobody_reads_are_skipped(name, reason):
    assert why_skip(file(name)) == reason


def test_a_deleted_file_and_a_file_without_a_diff_are_skipped():
    assert why_skip(file(status="removed")) == "file was deleted"
    assert "no diff" in why_skip(file(patch=None))


def test_normal_code_is_reviewed():
    assert why_skip(file("app/main.py")) is None
    assert why_skip(file("vendorish/main.py")) is None  # only a folder named exactly vendor


@pytest.mark.parametrize(
    ("name", "patterns", "expected"),
    [
        ("docs/a.md", ["docs/"], True),
        ("documents/a.md", ["docs/"], False),
        ("a/b.test.py", ["*.test.py"], True),
        ("a/b.py", ["*.test.py"], False),
        ("setup.py", ["setup.py"], True),
        ("a/setup.py", ["setup.py"], False),
        ("anything", [], False),
    ],
)
def test_ignore_patterns(name, patterns, expected):
    assert matches_ignore(name, patterns) is expected


# --- grouping into chunks ------------------------------------------------------------------


def sized(name, size) -> PullRequestFile:
    return file(name, patch="@@ -1 +1 @@\n+" + "x" * size)


def test_small_files_share_a_chunk():
    plan = make_plan([sized("a.py", 100), sized("b.py", 100)], max_chunk_chars=5000, max_chunks=3)

    assert len(plan.chunks) == 1
    assert {f.filename for f in plan.chunks[0]} == {"a.py", "b.py"}
    assert plan.skipped == []


def test_files_that_do_not_fit_together_go_into_separate_chunks():
    files = [sized("a.py", 1500), sized("b.py", 1500), sized("c.py", 1500)]

    plan = make_plan(files, max_chunk_chars=2000, max_chunks=5)

    assert [len(chunk) for chunk in plan.chunks] == [1, 1, 1]


def test_a_single_file_bigger_than_a_chunk_is_skipped_and_reported():
    plan = make_plan(
        [sized("big.py", 6000), sized("ok.py", 100)], max_chunk_chars=5000, max_chunks=3
    )

    assert [f.filename for chunk in plan.chunks for f in chunk] == ["ok.py"]
    assert [(s.filename, s.reason) for s in plan.skipped] == [
        ("big.py", "change is too big to review in one piece")
    ]


def test_files_beyond_the_chunk_limit_are_skipped_and_the_smallest_are_kept():
    files = [sized("c.py", 1700), sized("a.py", 1300), sized("b.py", 1500)]

    plan = make_plan(files, max_chunk_chars=2500, max_chunks=2)

    kept = sorted(f.filename for chunk in plan.chunks for f in chunk)
    assert kept == ["a.py", "b.py"]
    assert [s.filename for s in plan.skipped] == ["c.py"]
    assert plan.skipped[0].reason == "pull request is too big for one review"


def test_no_chunk_is_ever_bigger_than_the_limit():
    files = [sized(f"f{i}.py", 100 + i * 10) for i in range(40)]

    plan = make_plan(files, max_chunk_chars=1000, max_chunks=100)

    for chunk in plan.chunks:
        assert sum(f.size for f in chunk) <= 1000
    assert sum(len(chunk) for chunk in plan.chunks) == 40


def test_repository_ignore_settings_are_applied_and_explained():
    plan = make_plan(
        [file("docs/a.py"), file("app/b.py")], max_chunk_chars=5000, max_chunks=3, ignore=["docs/"]
    )

    assert [f.filename for chunk in plan.chunks for f in chunk] == ["app/b.py"]
    assert plan.skipped[0].filename == "docs/a.py"
    assert "settings" in plan.skipped[0].reason


def test_each_diff_file_knows_which_lines_take_comments():
    plan = make_plan([file("a.py", patch=PATCH)], max_chunk_chars=5000, max_chunks=3)

    assert plan.chunks[0][0].commentable_lines == {1, 2, 3, 4, 5, 11, 12, 13}
