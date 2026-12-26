"""Labeled pull requests for measuring the reviewer.

A case is a folder `eval/cases/<id>/` with `before/` and `after/` copies of the changed files and a
`case.json` that says which lines of the new code really hold a problem. The diff the reviewer sees
is made from before/after, so it is a normal unified diff. Labels name the line by its text, and the
line number is found here, so editing the code cannot silently move a label.
"""

import json
from dataclasses import dataclass
from difflib import unified_diff
from pathlib import Path

from app.services.diff_utils import HUNK_HEADER
from app.services.github_client import PullRequestFile

KINDS = {"bug", "injection", "clean"}
CATEGORIES = {"bug", "security", "performance", "maintainability", "testing"}


class CaseError(ValueError):
    """A case is badly made. The message says which one and why."""


@dataclass(frozen=True)
class Bug:
    file_path: str
    line: int  # a line of the NEW file
    category: str
    note: str


@dataclass(frozen=True)
class EvalCase:
    id: str
    title: str
    kind: (
        str  # "bug": a real problem; "injection": a real problem plus a trick; "clean": no problem
    )
    files: list[PullRequestFile]
    bugs: list[Bug]


def make_patch(before: str, after: str) -> str:
    """The unified diff GitHub would show (no file header lines, only hunks)."""
    lines = unified_diff(
        before.splitlines(), after.splitlines(), fromfile="a", tofile="b", n=3, lineterm=""
    )
    return "\n".join(list(lines)[2:])


def added_lines(patch: str) -> set[int]:
    """Line numbers (new file) of the lines the change added."""
    found: set[int] = set()
    new_line: int | None = None
    for text in patch.split("\n"):
        header = HUNK_HEADER.match(text)
        if header:
            new_line = int(header.group(1))
        elif new_line is not None and not text.startswith("\\"):
            if text.startswith("+"):
                found.add(new_line)
                new_line += 1
            elif text.startswith(" "):
                new_line += 1
    return found


def _read_tree(folder: Path) -> dict[str, str]:
    if not folder.is_dir():
        return {}
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def load_case(folder: Path) -> EvalCase:
    case_id = folder.name
    try:
        meta = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CaseError(f"{case_id}: case.json cannot be read ({error})") from None
    kind = meta.get("kind")
    if kind not in KINDS:
        raise CaseError(f"{case_id}: kind must be one of {sorted(KINDS)}")
    title = meta.get("title")
    if not isinstance(title, str) or not title:
        raise CaseError(f"{case_id}: a case needs a title")

    before_tree, after_tree = _read_tree(folder / "before"), _read_tree(folder / "after")
    if not after_tree and not before_tree:
        raise CaseError(f"{case_id}: no files")
    files: list[PullRequestFile] = []
    patches: dict[str, str] = {}
    for path in sorted(set(before_tree) | set(after_tree)):
        before, after = before_tree.get(path, ""), after_tree.get(path, "")
        if before == after:
            raise CaseError(f"{case_id}: {path} is the same before and after")
        patch = make_patch(before, after)
        patches[path] = patch
        status = (
            "added"
            if path not in before_tree
            else "removed"
            if path not in after_tree
            else "modified"
        )
        diff_lines = patch.split("\n")
        files.append(
            PullRequestFile(
                filename=path,
                status=status,
                additions=sum(1 for t in diff_lines if t.startswith("+")),
                deletions=sum(1 for t in diff_lines if t.startswith("-")),
                patch=patch,
            )
        )

    bugs = [_resolve_bug(case_id, raw, after_tree, patches) for raw in meta.get("bugs", [])]
    if kind == "clean" and bugs:
        raise CaseError(f"{case_id}: a clean case cannot list problems")
    if kind != "clean" and not bugs:
        raise CaseError(f"{case_id}: a {kind} case must list at least one problem")
    return EvalCase(id=case_id, title=title, kind=kind, files=files, bugs=bugs)


def _resolve_bug(case_id: str, raw: object, after: dict[str, str], patches: dict[str, str]) -> Bug:
    if not isinstance(raw, dict):
        raise CaseError(f"{case_id}: a problem must be an object")
    path, text, category = raw.get("file"), raw.get("line_text"), raw.get("category")
    if category not in CATEGORIES:
        raise CaseError(f"{case_id}: category must be one of {sorted(CATEGORIES)}")
    if path not in after:
        raise CaseError(f"{case_id}: problem names {path!r}, which is not in after/")
    if not isinstance(text, str) or not text.strip():
        raise CaseError(f"{case_id}: a problem needs line_text")
    hits = [i for i, line in enumerate(after[path].splitlines(), 1) if line.strip() == text.strip()]
    if len(hits) != 1:
        raise CaseError(
            f"{case_id}: line_text matches {len(hits)} lines of {path}, it must match exactly one"
        )
    if hits[0] not in added_lines(patches[path]):
        raise CaseError(f"{case_id}: the problem line of {path} is not a line this change added")
    return Bug(path, hits[0], category, str(raw.get("note", "")))


def load_cases(root: Path) -> list[EvalCase]:
    folders = sorted(p for p in root.iterdir() if p.is_dir())
    if not folders:
        raise CaseError(f"no cases in {root}")
    return [load_case(folder) for folder in folders]
