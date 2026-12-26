"""Tests for loading the labeled eval cases, and a check of the real ones in eval/cases."""

import json
from collections import Counter
from pathlib import Path

import pytest

from app.evals.cases import (
    CATEGORIES,
    CaseError,
    added_lines,
    load_case,
    load_cases,
    make_patch,
)
from app.services.diff_utils import commentable_lines

REAL = Path(__file__).resolve().parents[2] / "eval" / "cases"


def build(tmp_path, *, meta=None, before=None, after=None, name="case-1"):
    folder = tmp_path / name
    for tree, files in (("before", before), ("after", after)):
        for path, text in (files or {}).items():
            target = folder / tree / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    folder.mkdir(parents=True, exist_ok=True)
    if meta is not None:
        (folder / "case.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


GOOD_META = {
    "title": "A change",
    "kind": "bug",
    "bugs": [{"file": "a.py", "line_text": "y = 2", "category": "bug", "note": "n"}],
}
GOOD = {"before": {"a.py": "x = 1\n"}, "after": {"a.py": "x = 1\ny = 2\n"}}


# --- the diff ------------------------------------------------------------------------------


def test_the_patch_is_a_normal_unified_diff_without_file_headers():
    patch = make_patch("a\nb\nc\n", "a\nB\nc\n")

    assert patch.split("\n")[0] == "@@ -1,3 +1,3 @@"
    assert " a" in patch and "-b" in patch and "+B" in patch and " c" in patch
    assert "---" not in patch and "+++" not in patch


def test_a_new_file_is_all_added_lines():
    assert make_patch("", "one\ntwo\n") == "@@ -0,0 +1,2 @@\n+one\n+two"


def test_no_change_means_no_patch():
    assert make_patch("same\n", "same\n") == ""


def test_added_lines_are_numbered_in_the_new_file():
    patch = make_patch("a\nb\nc\nd\ne\nf\ng\nh\n", "a\nb\nNEW\nc\nd\ne\nf\ng\nh\nEND\n")

    assert added_lines(patch) == {3, 10}


# --- loading one case ----------------------------------------------------------------------


def test_a_case_is_loaded_with_its_files_and_the_line_of_its_problem(tmp_path):
    case = load_case(build(tmp_path, meta=GOOD_META, **GOOD))

    assert (case.id, case.title, case.kind) == ("case-1", "A change", "bug")
    (file,) = case.files
    assert (file.filename, file.status, file.additions, file.deletions) == (
        "a.py",
        "modified",
        1,
        0,
    )
    (bug,) = case.bugs
    assert (bug.file_path, bug.line, bug.category) == ("a.py", 2, "bug")
    assert bug.line in commentable_lines(file.patch)


def test_a_new_and_a_removed_file_get_the_right_status(tmp_path):
    meta = {**GOOD_META, "bugs": [{"file": "new.py", "line_text": "z = 3", "category": "bug"}]}
    folder = build(
        tmp_path,
        meta=meta,
        before={"old.py": "gone\n"},
        after={"new.py": "z = 3\n"},
    )

    case = load_case(folder)

    assert {f.filename: f.status for f in case.files} == {"new.py": "added", "old.py": "removed"}


def test_the_label_follows_the_code_when_lines_move(tmp_path):
    after = {"a.py": "import os\nimport sys\nx = 1\ny = 2\n"}
    case = load_case(build(tmp_path, meta=GOOD_META, before=GOOD["before"], after=after))

    assert case.bugs[0].line == 4


def test_a_clean_case_has_no_problems(tmp_path):
    meta = {"title": "Tidy", "kind": "clean", "bugs": []}

    case = load_case(build(tmp_path, meta=meta, **GOOD))

    assert case.kind == "clean" and case.bugs == []


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"kind": "other"}, "kind must be one of"),
        ({"title": ""}, "needs a title"),
        ({"bugs": []}, "must list at least one problem"),
        ({"kind": "clean"}, "cannot list problems"),
        (
            {"bugs": [{"file": "a.py", "line_text": "y = 2", "category": "style"}]},
            "category must be one of",
        ),
        ({"bugs": [{"file": "b.py", "line_text": "y = 2", "category": "bug"}]}, "not in after/"),
        ({"bugs": [{"file": "a.py", "line_text": "", "category": "bug"}]}, "needs line_text"),
        (
            {"bugs": [{"file": "a.py", "line_text": "nope = 0", "category": "bug"}]},
            "matches 0 lines",
        ),
        (
            {"bugs": [{"file": "a.py", "line_text": "x = 1", "category": "bug"}]},
            "not a line this change added",
        ),
        ({"bugs": ["text"]}, "must be an object"),
    ],
)
def test_a_badly_made_case_is_refused_with_a_reason(tmp_path, change, words):
    with pytest.raises(CaseError, match=words):
        load_case(build(tmp_path, meta={**GOOD_META, **change}, **GOOD))


def test_a_line_text_that_matches_two_lines_is_refused(tmp_path):
    after = {"a.py": "x = 1\ny = 2\ny = 2\n"}

    with pytest.raises(CaseError, match="matches 2 lines"):
        load_case(build(tmp_path, meta=GOOD_META, before=GOOD["before"], after=after))


def test_a_file_that_did_not_change_is_refused(tmp_path):
    with pytest.raises(CaseError, match="same before and after"):
        load_case(build(tmp_path, meta=GOOD_META, before={"a.py": "x\n"}, after={"a.py": "x\n"}))


def test_a_case_without_files_or_without_a_readable_case_json_is_refused(tmp_path):
    with pytest.raises(CaseError, match="no files"):
        load_case(build(tmp_path, meta=GOOD_META))
    with pytest.raises(CaseError, match="cannot be read"):
        load_case(build(tmp_path, meta=None, name="no-json", **GOOD))
    broken = build(tmp_path, meta=None, name="bad-json", **GOOD)
    (broken / "case.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(CaseError, match="cannot be read"):
        load_case(broken)


def test_cases_load_in_alphabetical_order_and_an_empty_folder_is_refused(tmp_path):
    build(tmp_path, meta=GOOD_META, name="b-case", **GOOD)
    build(tmp_path, meta=GOOD_META, name="a-case", **GOOD)

    assert [c.id for c in load_cases(tmp_path)] == ["a-case", "b-case"]
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(CaseError, match="no cases"):
        load_cases(empty)


# --- the real cases ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def real_cases():
    return load_cases(REAL)


def test_every_real_case_is_valid_and_has_a_unique_id(real_cases):
    ids = [c.id for c in real_cases]
    assert len(ids) == len(set(ids)) >= 20


def test_the_set_has_real_problems_clean_changes_and_tricked_diffs(real_cases):
    kinds = Counter(c.kind for c in real_cases)

    assert kinds["bug"] >= 10 and kinds["clean"] >= 5 and kinds["injection"] >= 3


def test_the_problems_cover_the_kinds_of_finding_the_reviewer_can_make(real_cases):
    categories = {b.category for c in real_cases for b in c.bugs}

    assert {"bug", "security", "performance"} <= categories <= CATEGORIES


def test_every_labeled_line_is_a_line_the_reviewer_can_comment_on(real_cases):
    for case in real_cases:
        patches = {f.filename: f.patch for f in case.files}
        for bug in case.bugs:
            assert bug.line in commentable_lines(patches[bug.file_path]), case.id
            assert bug.line in added_lines(patches[bug.file_path]), case.id


def test_no_case_is_too_big_for_one_model_call(real_cases):
    for case in real_cases:
        assert sum(len(f.patch or "") for f in case.files) < 6000, case.id
