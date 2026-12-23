"""Tests for the GitHub client. Nothing here talks to the real GitHub."""

import json

import httpx
import pytest

from app.services.github_auth import GitHubError
from app.services.github_client import (
    GitHubClient,
    GitHubRateLimited,
    ReviewComment,
)

TOKEN = "ghs_secret_token"
NOW = 1_800_000_000.0


class StubAuth:
    """Hands out tokens token-1, token-2, ... and counts how often a token was dropped."""

    def __init__(self):
        self.issued = 0
        self.forgotten = 0

    async def installation_token(self, http, installation_id):
        self.issued += 1
        return f"token-{self.issued}"

    def forget(self, installation_id):
        self.forgotten += 1


def file_json(name: str, **extra) -> dict:
    return {"filename": name, "status": "modified", "additions": 3, "deletions": 1, **extra}


def client_for(handler, auth=None):
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GitHubClient(http, auth or StubAuth(), clock=lambda: NOW), http


async def test_the_files_of_a_pull_request_are_read_and_parsed():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200,
            json=[file_json("app.py", patch="@@ -1 +1 @@\n-a\n+b"), file_json("logo.png")],
        )

    client, http = client_for(handler)
    async with http:
        files = await client.list_pull_request_files(5, "octo/repo", 7)

    assert [f.filename for f in files] == ["app.py", "logo.png"]
    assert files[0].patch.startswith("@@")
    assert files[0].additions == 3 and files[0].deletions == 1
    assert files[1].patch is None  # binary files have no patch
    request = seen[0]
    assert request.method == "GET"
    assert request.url.path == "/repos/octo/repo/pulls/7/files"
    assert dict(request.url.params) == {"per_page": "100", "page": "1"}
    assert request.headers["authorization"] == "Bearer token-1"
    assert request.headers["accept"] == "application/vnd.github+json"
    assert request.headers["x-github-api-version"] == "2022-11-28"
    assert request.headers["user-agent"] == "pr-reviewer"


async def test_every_page_of_files_is_read():
    def handler(request):
        page = int(request.url.params["page"])
        count = 100 if page == 1 else 30
        return httpx.Response(200, json=[file_json(f"f{page}-{n}") for n in range(count)])

    client, http = client_for(handler)
    async with http:
        files = await client.list_pull_request_files(5, "octo/repo", 7)

    assert len(files) == 130


async def test_reading_stops_when_a_page_is_not_full():
    pages = []

    def handler(request):
        pages.append(int(request.url.params["page"]))
        return httpx.Response(200, json=[file_json("only.py")])

    client, http = client_for(handler)
    async with http:
        await client.list_pull_request_files(5, "octo/repo", 7)

    assert pages == [1]


async def test_reading_stops_at_the_3000_files_github_allows():
    pages = []

    def handler(request):
        pages.append(int(request.url.params["page"]))
        return httpx.Response(200, json=[file_json(f"f{len(pages)}-{n}") for n in range(100)])

    client, http = client_for(handler)
    async with http:
        files = await client.list_pull_request_files(5, "octo/repo", 7)

    assert len(files) == 3000
    assert pages == list(range(1, 31))


@pytest.mark.parametrize("answer", [{"message": "oops"}, [{"nofilename": 1}], [1, 2]])
async def test_an_answer_that_cannot_be_understood_is_an_error(answer):
    client, http = client_for(lambda request: httpx.Response(200, json=answer))

    async with http:
        with pytest.raises(GitHubError, match="could not be understood"):
            await client.list_pull_request_files(5, "octo/repo", 7)


async def test_a_rejected_token_is_replaced_and_the_request_tried_once_more():
    auth = StubAuth()

    def handler(request):
        if request.headers["authorization"] == "Bearer token-2":
            return httpx.Response(200, json=[file_json("ok.py")])
        return httpx.Response(401, json={"message": "Bad credentials"})

    client, http = client_for(handler, auth)
    async with http:
        files = await client.list_pull_request_files(5, "octo/repo", 7)

    assert [f.filename for f in files] == ["ok.py"]
    assert auth.forgotten == 1


async def test_a_second_rejection_is_an_error_and_not_a_loop():
    auth = StubAuth()
    client, http = client_for(
        lambda r: httpx.Response(401, json={"message": "Bad credentials"}), auth
    )

    async with http:
        with pytest.raises(GitHubError, match="HTTP 401"):
            await client.list_pull_request_files(5, "octo/repo", 7)

    assert auth.issued == 2


@pytest.mark.parametrize(
    ("status", "headers", "message", "wait"),
    [
        (403, {"retry-after": "30"}, "secondary rate limit", 30),
        (429, {"retry-after": "12"}, "slow down", 12),
        (
            403,
            {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 120)},
            "API rate limit exceeded",
            120,
        ),
        (429, {}, "slow down", 60),
        (403, {}, "You have exceeded a secondary rate limit.", 60),
        (403, {"retry-after": "soon"}, "secondary rate limit", 60),
    ],
    ids=[
        "retry-after on 403",
        "retry-after on 429",
        "used up the hour",
        "429 alone",
        "secondary by message",
        "unreadable retry-after",
    ],
)
async def test_rate_limits_say_how_long_to_wait(status, headers, message, wait):
    client, http = client_for(
        lambda r: httpx.Response(status, headers=headers, json={"message": message})
    )

    async with http:
        with pytest.raises(GitHubRateLimited) as error:
            await client.list_pull_request_files(5, "octo/repo", 7)

    assert error.value.retry_after == wait


async def test_a_plain_403_is_a_permission_problem_and_not_a_rate_limit():
    client, http = client_for(
        lambda r: httpx.Response(403, json={"message": "Resource not accessible by integration"})
    )

    async with http:
        with pytest.raises(GitHubError, match="Resource not accessible") as error:
            await client.list_pull_request_files(5, "octo/repo", 7)

    assert not isinstance(error.value, GitHubRateLimited)


@pytest.mark.parametrize("status", [404, 422, 500, 502])
async def test_other_failures_are_errors_with_githubs_explanation(status):
    client, http = client_for(lambda r: httpx.Response(status, json={"message": "Because reasons"}))

    async with http:
        with pytest.raises(GitHubError) as error:
            await client.list_pull_request_files(5, "octo/repo", 7)

    assert f"HTTP {status}" in str(error.value)
    assert "Because reasons" in str(error.value)
    assert "/repos/octo/repo/pulls/7/files" in str(error.value)


async def test_a_network_failure_is_an_error():
    def unreachable(request):
        raise httpx.ConnectTimeout("too slow")

    client, http = client_for(unreachable)

    async with http:
        with pytest.raises(GitHubError, match="ConnectTimeout"):
            await client.list_pull_request_files(5, "octo/repo", 7)


async def test_a_review_is_posted_as_comments_only():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": 987})

    client, http = client_for(handler)
    async with http:
        review_id = await client.create_review(
            5,
            "octo/repo",
            7,
            commit_sha="abc1234",
            body="Looks fine",
            comments=[ReviewComment(path="app.py", line=12, body="Consider a name here")],
        )

    assert review_id == 987
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/repos/octo/repo/pulls/7/reviews"
    assert request.headers["authorization"] == "Bearer token-1"
    assert json.loads(request.content) == {
        "commit_id": "abc1234",
        "body": "Looks fine",
        "event": "COMMENT",
        "comments": [
            {"path": "app.py", "line": 12, "side": "RIGHT", "body": "Consider a name here"}
        ],
    }


async def test_a_review_without_inline_comments_sends_none():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"id": 1})

    client, http = client_for(handler)
    async with http:
        await client.create_review(5, "octo/repo", 7, commit_sha="abc1234", body="Hello")

    assert "comments" not in seen[0]
    assert seen[0]["event"] == "COMMENT"  # never APPROVE or REQUEST_CHANGES


async def test_a_review_github_refuses_is_an_error_with_its_reason():
    client, http = client_for(
        lambda r: httpx.Response(
            422, json={"message": "Pull request review thread line must be part of the diff"}
        )
    )

    async with http:
        with pytest.raises(GitHubError, match="must be part of the diff"):
            await client.create_review(5, "octo/repo", 7, commit_sha="abc1234", body="Hi")


async def test_an_answer_without_a_review_id_is_an_error():
    client, http = client_for(lambda r: httpx.Response(200, json={"nope": 1}))

    async with http:
        with pytest.raises(GitHubError, match="could not be understood"):
            await client.create_review(5, "octo/repo", 7, commit_sha="abc1234", body="Hi")


@pytest.mark.parametrize(
    "repo",
    [
        "",
        "octo",
        "octo/repo/extra",
        "../etc/passwd",
        "octo/..",
        "a b/c",
        "octo/repo?x=1",
        "octo/repo#frag",
        "octo/re po",
    ],
)
async def test_a_repository_name_that_is_not_owner_slash_name_is_refused(repo):
    called = []
    client, http = client_for(lambda r: called.append(r) or httpx.Response(200, json=[]))

    async with http:
        with pytest.raises(ValueError, match="owner/name"):
            await client.list_pull_request_files(5, repo, 7)

    assert called == []  # nothing was sent


@pytest.mark.parametrize("number", [0, -1, "7", None, True, 7.0])
async def test_a_pull_request_number_that_is_not_a_positive_integer_is_refused(number):
    client, http = client_for(lambda r: httpx.Response(200, json=[]))

    async with http:
        with pytest.raises(ValueError, match="positive integer"):
            await client.list_pull_request_files(5, "octo/repo", number)


@pytest.mark.parametrize(
    "arguments",
    [
        {"commit_sha": "not-a-sha", "body": "Hi"},
        {"commit_sha": "abc1234", "body": "   "},
        {"commit_sha": "abc1234", "body": "Hi", "comments": [ReviewComment("", 1, "x")]},
        {"commit_sha": "abc1234", "body": "Hi", "comments": [ReviewComment("a.py", 0, "x")]},
        {
            "commit_sha": "abc1234",
            "body": "Hi",
            "comments": [ReviewComment("a.py", 1, "x", side="MIDDLE")],
        },
    ],
    ids=["bad sha", "empty body", "no path", "line 0", "bad side"],
)
async def test_a_review_that_makes_no_sense_is_refused_before_anything_is_sent(arguments):
    called = []
    client, http = client_for(lambda r: called.append(r) or httpx.Response(200, json={"id": 1}))

    async with http:
        with pytest.raises(ValueError):
            await client.create_review(5, "octo/repo", 7, **arguments)

    assert called == []


@pytest.mark.parametrize("status", [401, 403, 404, 422, 500])
async def test_no_error_message_contains_the_token(status):
    auth = StubAuth()

    async def issue(http, installation_id):
        return TOKEN

    auth.installation_token = issue
    client, http = client_for(lambda r: httpx.Response(status, json={"message": "nope"}), auth)

    async with http:
        with pytest.raises(GitHubError) as error:
            await client.list_pull_request_files(5, "octo/repo", 7)

    assert TOKEN not in str(error.value)
    assert "Bearer" not in str(error.value)


# --- the reviews already on a pull request ---------------------------------------------------


def review_json(review_id, body="text", user_type="Bot"):
    return {"id": review_id, "body": body, "user": {"login": "x", "type": user_type}}


async def test_the_reviews_on_a_pull_request_are_read_with_their_author_type():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(
            200,
            json=[review_json(1, "hello"), review_json(2, None, "User"), {"id": 3, "body": "x"}],
        )

    client, http = client_for(handler)
    async with http:
        reviews = await client.list_reviews(5, "octo/repo", 7)

    assert [(r.id, r.body, r.author_type) for r in reviews] == [
        (1, "hello", "Bot"),
        (2, "", "User"),  # a review without text has an empty body, not None
        (3, "x", None),  # GitHub left out the author (a deleted account)
    ]
    assert seen[0].url.path == "/repos/octo/repo/pulls/7/reviews"
    assert seen[0].method == "GET"


async def test_all_pages_of_reviews_are_read():
    pages = {"1": [review_json(i) for i in range(100)], "2": [review_json(1000)]}
    seen = []

    def handler(request):
        seen.append(request.url.params["page"])
        return httpx.Response(200, json=pages[request.url.params["page"]])

    client, http = client_for(handler)
    async with http:
        reviews = await client.list_reviews(5, "octo/repo", 7)

    assert len(reviews) == 101 and seen == ["1", "2"]


@pytest.mark.parametrize("answer", [{"message": "oops"}, [{"body": "no id"}], ["not a review"]])
async def test_an_odd_list_of_reviews_is_an_error(answer):
    client, http = client_for(lambda r: httpx.Response(200, json=answer))

    async with http:
        with pytest.raises(GitHubError, match="could not be understood"):
            await client.list_reviews(5, "octo/repo", 7)


@pytest.mark.parametrize(("repo", "number"), [("not-a-repo", 7), ("octo/repo", 0), ("a/../b", 1)])
async def test_listing_reviews_checks_the_repo_and_number_first(repo, number):
    def handler(request):
        raise AssertionError("no request should be sent")

    client, http = client_for(handler)
    async with http:
        with pytest.raises(ValueError):
            await client.list_reviews(5, repo, number)


async def test_a_422_is_its_own_kind_of_error_so_the_caller_can_react():
    from app.services.github_client import GitHubRejected

    client, http = client_for(lambda r: httpx.Response(422, json={"message": "line not in diff"}))

    async with http:
        with pytest.raises(GitHubRejected, match="line not in diff"):
            await client.create_review(5, "octo/repo", 7, commit_sha="abc1234", body="hi")
