"""Turn a pull request's changed files into pieces small enough to send to the model.

Everything here is plain functions on text, with no network and no database.

Three jobs:
  1. Leave out files that are not worth a review (lock files, generated code, deleted files...).
  2. Work out which lines of the new file a comment can be attached to. GitHub refuses an inline
     comment on a line that is not part of the diff, and that would fail the whole review.
  3. Group the files into chunks of limited size, so one pull request can never cost unlimited
     tokens. Whatever does not fit is skipped and reported, never cut off quietly.
"""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from app.services.github_client import PullRequestFile

HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")

# Files whose changes nobody reads: the machine writes them.
IGNORED_NAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "uv.lock",
    "pipfile.lock",
    "cargo.lock",
    "go.sum",
    "composer.lock",
    "gemfile.lock",
}
IGNORED_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".map",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".pdf",
    ".zip",
    ".woff",
    ".woff2",
    ".snap",
    "_pb2.py",
)
IGNORED_FOLDERS = {"node_modules", "vendor", "dist", "build", "__pycache__", ".venv"}


@dataclass(frozen=True)
class Skipped:
    filename: str
    reason: str


@dataclass(frozen=True)
class DiffFile:
    filename: str
    patch: str
    commentable_lines: frozenset[int]  # lines of the new file that a comment can be put on

    @property
    def size(self) -> int:
        return len(self.filename) + len(self.patch)


@dataclass(frozen=True)
class ReviewPlan:
    chunks: list[list[DiffFile]]
    skipped: list[Skipped]


def commentable_lines(patch: str) -> frozenset[int]:
    """The line numbers (in the new version of the file) that appear in a unified diff.

    These are the added lines and the unchanged lines around them. A removed line has no number
    in the new file, so it is not in the set.
    """
    lines: set[int] = set()
    new_line: int | None = None
    for text in patch.split("\n"):
        header = HUNK_HEADER.match(text)
        if header:
            new_line = int(header.group(1))
            continue
        if new_line is None or text.startswith("\\"):  # "\ No newline at end of file"
            continue
        # Removed lines ("-") have no number in the new file, so they fall through unnoticed.
        # A blank context line is a single space in a diff, so a truly empty text is not a line.
        if text.startswith(("+", " ")):
            lines.add(new_line)
            new_line += 1
    return frozenset(lines)


def number_patch(patch: str) -> str:
    """The diff with the new file's line number in front of each line the model may comment on.

    Models are bad at counting lines from a hunk header, so we count for them:
    `  42 +added line`, `  43  unchanged line`, and `     -removed line` (no number).
    """
    out: list[str] = []
    new_line: int | None = None
    for text in patch.split("\n"):
        header = HUNK_HEADER.match(text)
        if header:
            new_line = int(header.group(1))
            out.append(text)
        elif new_line is None or text.startswith("\\"):
            out.append(text)
        elif text.startswith("-"):
            out.append(f"{'':>6} {text}")
        elif text.startswith(("+", " ")):
            out.append(f"{new_line:>6} {text}")
            new_line += 1
        else:
            out.append(text)
    return "\n".join(out)


def why_skip(file: PullRequestFile) -> str | None:
    """The reason a file is not reviewed, or None when it should be."""
    if file.status == "removed":
        return "file was deleted"
    if not file.patch:
        return "no diff available (binary or too large for GitHub to show)"
    path = PurePosixPath(file.filename)
    name = path.name.lower()
    if name in IGNORED_NAMES:
        return "lock file"
    if name.endswith(IGNORED_SUFFIXES):
        return "generated or non-code file"
    if IGNORED_FOLDERS.intersection(path.parts):
        return "generated or third-party folder"
    return None


def matches_ignore(filename: str, patterns: list[str]) -> bool:
    """True if the path starts with one of the folder prefixes or ends with one of the suffixes."""
    for pattern in patterns:
        if pattern.endswith("/") and filename.startswith(pattern):
            return True
        if pattern.startswith("*") and filename.endswith(pattern[1:]):
            return True
        if filename == pattern:
            return True
    return False


def make_plan(
    files: list[PullRequestFile],
    *,
    max_chunk_chars: int,
    max_chunks: int,
    ignore: list[str] | None = None,
) -> ReviewPlan:
    """Choose what to review and group it into chunks.

    A file bigger than one chunk is skipped (the model would see half a file and guess). When
    there are more chunks than `max_chunks`, the files that did not fit are skipped too. The
    smaller files go first so that the most files get reviewed within the budget.
    """
    skipped: list[Skipped] = []
    candidates: list[DiffFile] = []
    for file in files:
        reason = why_skip(file)
        if reason is None and ignore and matches_ignore(file.filename, ignore):
            reason = "ignored by the repository's settings"
        if reason is None and file.patch is not None and len(file.patch) + 200 > max_chunk_chars:
            reason = "change is too big to review in one piece"
        if reason is not None:
            skipped.append(Skipped(file.filename, reason))
            continue
        patch = file.patch or ""  # never empty here: why_skip() skips a file without a patch
        candidates.append(DiffFile(file.filename, patch, commentable_lines(patch)))

    chunks: list[list[DiffFile]] = []
    sizes: list[int] = []
    for diff in sorted(candidates, key=lambda d: d.size):
        for index, size in enumerate(sizes):
            if size + diff.size <= max_chunk_chars:
                chunks[index].append(diff)
                sizes[index] += diff.size
                break
        else:
            if len(chunks) >= max_chunks:
                skipped.append(Skipped(diff.filename, "pull request is too big for one review"))
                continue
            chunks.append([diff])
            sizes.append(diff.size)
    return ReviewPlan(chunks=chunks, skipped=skipped)
