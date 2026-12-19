"""Reading the details of a pull request out of a GitHub webhook payload."""

from dataclasses import dataclass
from typing import Any

from app.services.github_client import COMMIT_SHA, REPO_NAME


@dataclass(frozen=True)
class PullRequestRef:
    repo: str  # owner/name
    number: int
    installation_id: int
    head_sha: str  # the newest commit of the pull request


def pull_request_from_payload(payload: Any) -> PullRequestRef | None:
    """The pull request an event is about, or None if the event does not say clearly.

    Events made by our own test script have no repository or installation, so None is normal.
    """
    try:
        repo = payload["repository"]["full_name"]
        number = payload["number"]
        installation_id = payload["installation"]["id"]
        head_sha = payload["pull_request"]["head"]["sha"]
    except (KeyError, TypeError):
        return None

    is_number = lambda value: isinstance(value, int) and not isinstance(value, bool) and value > 0  # noqa: E731
    if not (isinstance(repo, str) and REPO_NAME.match(repo) and ".." not in repo):
        return None
    if not (is_number(number) and is_number(installation_id)):
        return None
    if not (isinstance(head_sha, str) and COMMIT_SHA.match(head_sha)):
        return None
    return PullRequestRef(repo, number, installation_id, head_sha)
