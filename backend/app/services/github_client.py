"""The few GitHub REST calls the bot needs: read a pull request's files, write a review.

The bot only reads and comments. There is no call here that changes code, approves or merges.
"""

import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from app.services.github_auth import (
    API_URL,
    GitHubAppAuth,
    GitHubError,
    github_headers,
    github_message,
)

FILES_PER_PAGE = 100  # the most GitHub allows
MAX_FILE_PAGES = 30  # GitHub returns at most 3000 files for a pull request
MAX_REVIEW_PAGES = 20  # 2000 reviews on one pull request is already far beyond normal
WAIT_WHEN_NOT_TOLD = 60.0  # seconds. GitHub's advice when it gives no better hint

REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
COMMIT_SHA = re.compile(r"^[0-9a-f]{7,40}$")


class GitHubRateLimited(GitHubError):
    """GitHub asked us to slow down. `retry_after` is how many seconds to wait."""

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class GitHubRejected(GitHubError):
    """GitHub understood the request and refused its content (HTTP 422), for example a comment
    on a line that is not part of the diff. Sending the same thing again will not help."""


@dataclass(frozen=True)
class ExistingReview:
    id: int
    body: str
    author_type: str | None  # GitHub calls it the user's "type": "User", "Bot", ...


@dataclass(frozen=True)
class PullRequestFile:
    filename: str
    status: str
    additions: int
    deletions: int
    patch: str | None  # GitHub leaves it out for binary files and for very large changes


@dataclass(frozen=True)
class ReviewComment:
    path: str
    line: int
    body: str
    side: str = "RIGHT"  # RIGHT is the new version of the file, LEFT the old one


def check_repo(repo: str) -> None:
    if not isinstance(repo, str) or not REPO_NAME.match(repo) or ".." in repo:
        raise ValueError("repo must look like owner/name")


def check_number(number: int) -> None:
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        raise ValueError("pull request number must be a positive integer")


class GitHubClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        auth: GitHubAppAuth,
        *,
        base_url: str = API_URL,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._http = http
        self._auth = auth
        self._base_url = base_url
        self._clock = clock

    async def list_pull_request_files(
        self, installation_id: int, repo: str, number: int
    ) -> list[PullRequestFile]:
        """Every changed file of a pull request, up to the 3000 GitHub will give."""
        check_repo(repo)
        check_number(number)
        files: list[PullRequestFile] = []
        for page in range(1, MAX_FILE_PAGES + 1):
            response = await self._request(
                installation_id,
                "GET",
                f"/repos/{repo}/pulls/{number}/files",
                params={"per_page": FILES_PER_PAGE, "page": page},
            )
            items = response.json()
            if not isinstance(items, list):
                raise GitHubError("GitHub's list of changed files could not be understood")
            files += [self._file(item) for item in items]
            if len(items) < FILES_PER_PAGE:
                break
        return files

    async def list_reviews(
        self, installation_id: int, repo: str, number: int
    ) -> list[ExistingReview]:
        """The reviews already on a pull request (anyone's), oldest first."""
        check_repo(repo)
        check_number(number)
        reviews: list[ExistingReview] = []
        for page in range(1, MAX_REVIEW_PAGES + 1):
            response = await self._request(
                installation_id,
                "GET",
                f"/repos/{repo}/pulls/{number}/reviews",
                params={"per_page": FILES_PER_PAGE, "page": page},
            )
            items = response.json()
            if not isinstance(items, list):
                raise GitHubError("GitHub's list of reviews could not be understood")
            for item in items:
                try:
                    author = item.get("user") or {}
                    reviews.append(
                        ExistingReview(
                            id=int(item["id"]),
                            body=item["body"] or "",
                            author_type=author.get("type"),
                        )
                    )
                except (KeyError, TypeError, ValueError, AttributeError):
                    raise GitHubError("GitHub's list of reviews could not be understood") from None
            if len(items) < FILES_PER_PAGE:
                break
        return reviews

    async def create_review(
        self,
        installation_id: int,
        repo: str,
        number: int,
        *,
        commit_sha: str,
        body: str,
        comments: Sequence[ReviewComment] = (),
    ) -> int:
        """Post a review that only comments. Returns the review's id."""
        check_repo(repo)
        check_number(number)
        if not COMMIT_SHA.match(commit_sha):
            raise ValueError("commit_sha must be a hex commit id")
        if not body.strip():
            raise ValueError("a review needs a body")
        for comment in comments:
            if not comment.path or comment.line <= 0 or comment.side not in ("LEFT", "RIGHT"):
                raise ValueError("a review comment needs a path, a positive line and a side")

        payload: dict[str, Any] = {"commit_id": commit_sha, "body": body, "event": "COMMENT"}
        if comments:
            payload["comments"] = [
                {"path": c.path, "line": c.line, "side": c.side, "body": c.body} for c in comments
            ]
        response = await self._request(
            installation_id, "POST", f"/repos/{repo}/pulls/{number}/reviews", json=payload
        )
        try:
            return int(response.json()["id"])
        except (ValueError, KeyError, TypeError):
            raise GitHubError("GitHub's answer to the review could not be understood") from None

    @staticmethod
    def _file(item: Any) -> PullRequestFile:
        try:
            return PullRequestFile(
                filename=item["filename"],
                status=item["status"],
                additions=int(item.get("additions", 0)),
                deletions=int(item.get("deletions", 0)),
                patch=item.get("patch"),
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            raise GitHubError("GitHub's list of changed files could not be understood") from None

    async def _request(
        self, installation_id: int, method: str, path: str, **options: Any
    ) -> httpx.Response:
        for attempt in (1, 2):
            token = await self._auth.installation_token(self._http, installation_id)
            try:
                response = await self._http.request(
                    method, self._base_url + path, headers=github_headers(token), **options
                )
            except httpx.HTTPError as error:
                raise GitHubError(f"Could not reach GitHub: {error.__class__.__name__}") from None
            if response.status_code == 401 and attempt == 1:
                # The token may have been cancelled early. Get a new one and try once more.
                self._auth.forget(installation_id)
                continue
            break
        self._check(response, method, path)
        return response

    def _check(self, response: httpx.Response, method: str, path: str) -> None:
        status = response.status_code
        if status < 400:
            return
        message = github_message(response)
        if status in (403, 429):
            wait = self._how_long_to_wait(response, message)
            if wait is not None:
                raise GitHubRateLimited(
                    f"GitHub asked us to slow down (HTTP {status}): {message}", wait
                )
        if status == 422:
            raise GitHubRejected(
                f"GitHub answered HTTP 422 to {method} {path}: {message} (content refused)"
            )
        raise GitHubError(f"GitHub answered HTTP {status} to {method} {path}: {message}")

    def _how_long_to_wait(self, response: httpx.Response, message: str) -> float | None:
        """Follow GitHub's rules for rate limits. None means this is not a rate limit."""
        retry_after = response.headers.get("retry-after")
        if retry_after is not None:
            try:
                return max(float(retry_after), 0)
            except ValueError:
                return WAIT_WHEN_NOT_TOLD
        if response.headers.get("x-ratelimit-remaining") == "0":
            try:
                return max(float(response.headers["x-ratelimit-reset"]) - self._clock(), 0)
            except (KeyError, ValueError):
                return WAIT_WHEN_NOT_TOLD
        if response.status_code == 429 or "rate limit" in message.lower():
            return WAIT_WHEN_NOT_TOLD
        return None  # a plain 403, for example a missing permission
