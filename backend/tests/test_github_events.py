"""Tests for reading a pull request out of a webhook payload."""

import pytest

from app.services.github_events import PullRequestRef, pull_request_from_payload


def event(**overrides) -> dict:
    payload = {
        "action": "opened",
        "number": 7,
        "pull_request": {"number": 7, "head": {"sha": "abc1234def5678"}},
        "repository": {"full_name": "octo/repo"},
        "installation": {"id": 4242},
    }
    payload.update(overrides)
    return payload


def test_a_normal_pull_request_event_is_read():
    assert pull_request_from_payload(event()) == PullRequestRef(
        repo="octo/repo", number=7, installation_id=4242, head_sha="abc1234def5678"
    )


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"action": "opened", "number": 7},  # what our own test script sends
        event(repository={}),
        event(repository=None),
        event(installation={}),
        event(installation=None),
        event(pull_request={"number": 7}),
        event(pull_request={"head": {}}),
        event(number=None),
        "not a dict",
        None,
        [1, 2],
    ],
    ids=[
        "empty",
        "test script",
        "no repo name",
        "repo is null",
        "no installation id",
        "installation is null",
        "no head",
        "no sha",
        "no number",
        "a string",
        "none",
        "a list",
    ],
)
def test_an_event_that_does_not_say_clearly_gives_none(payload):
    assert pull_request_from_payload(payload) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"number": 0},
        {"number": -3},
        {"number": "7"},
        {"number": True},
        {"installation": {"id": 0}},
        {"installation": {"id": "4242"}},
        {"repository": {"full_name": "../../etc/passwd"}},
        {"repository": {"full_name": "octo"}},
        {"repository": {"full_name": "octo/repo/extra"}},
        {"repository": {"full_name": "octo/.."}},
        {"repository": {"full_name": 5}},
        {"pull_request": {"head": {"sha": "not-a-sha"}}},
        {"pull_request": {"head": {"sha": ""}}},
        {"pull_request": {"head": {"sha": 123}}},
    ],
)
def test_values_that_could_not_come_from_github_are_refused(overrides):
    assert pull_request_from_payload(event(**overrides)) is None
