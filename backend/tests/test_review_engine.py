"""Tests for the review engine, against a real test database, a fake GitHub and a fake model."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import func, select, update

from app.db.models import Finding, Review
from app.llm.base import (
    FoundProblem,
    LlmError,
    LlmRateLimited,
    LlmRefused,
    ProviderResult,
    ReviewOutput,
)
from app.services import review_engine
from app.services.diff_utils import DiffFile
from app.services.github_client import GitHubClient, GitHubRejected, PullRequestFile
from app.services.github_events import PullRequestRef
from app.services.review_engine import (
    EngineLimits,
    ReviewBusy,
    marker_for,
    neutralize,
    review_pull_request,
)

PATCH = "@@ -1,3 +1,4 @@\n import os\n+import evil\n x = 1\n y = 2"  # new lines 1 to 4
PULL_REQUEST = PullRequestRef("octo/repo", 7, 4242, "abc1234def5678")


def pr_file(name="app/a.py", patch=PATCH) -> PullRequestFile:
    return PullRequestFile(name, "modified", additions=1, deletions=0, patch=patch)


def problem(line=2, severity="high", category="security", path="app/a.py", **kw) -> FoundProblem:
    return FoundProblem(
        file_path=path,
        line=line,
        severity=severity,
        category=category,
        message=kw.pop("message", f"Problem on line {line}"),
        suggestion=kw.pop("suggestion", ""),
    )


class StubAuth:
    async def installation_token(self, http, installation_id):
        return "token"

    def forget(self, installation_id):
        pass


class FakeGitHub:
    """A pull request on GitHub. It remembers the reviews that were posted to it."""

    def __init__(self, files=None, post_statuses=()):
        self.files = [pr_file()] if files is None else files
        self.reviews: list[dict] = []  # what GET /reviews returns
        self.posted: list[dict] = []  # bodies of the POSTs that GitHub accepted
        self.post_statuses = list(post_statuses)  # answers to the next POSTs, then 200
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/files"):
            return httpx.Response(200, json=[self._file(f) for f in self.files])
        if request.method == "GET":
            return httpx.Response(200, json=self.reviews)
        status = self.post_statuses.pop(0) if self.post_statuses else 200
        if status != 200:
            return httpx.Response(status, json={"message": "nope"})
        payload = json.loads(request.content)
        review = {"id": 900 + len(self.reviews), "body": payload["body"], "user": {"type": "Bot"}}
        self.reviews.append(review)
        self.posted.append(payload)
        return httpx.Response(200, json={"id": review["id"]})

    @staticmethod
    def _file(f: PullRequestFile) -> dict:
        return {
            "filename": f.filename,
            "status": f.status,
            "additions": f.additions,
            "deletions": f.deletions,
            "patch": f.patch,
        }

    def client(self) -> GitHubClient:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self))
        return GitHubClient(http, StubAuth())

    @property
    def posts(self) -> int:
        return len([r for r in self.requests if r.method == "POST"])


class FakeProvider:
    """A model that gives the answers it was told to give, one per call."""

    def __init__(self, *answers, model="claude-haiku-5-5", tokens=(1000, 200)):
        self.answers = list(answers) or [[]]
        self.model = model
        self.tokens = tokens
        self.calls: list[list[DiffFile]] = []
        self.instructions: list[str] = []

    async def review(self, files: list[DiffFile], instructions: str = "") -> ProviderResult:
        self.calls.append(files)
        self.instructions.append(instructions)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        summary = "Adds an import."
        if isinstance(answer, tuple):
            summary, answer = answer
        return ProviderResult(
            ReviewOutput(summary=summary, findings=list(answer)),
            self.tokens[0],
            self.tokens[1],
            self.model,
        )


async def run(session, github, provider, pull_request=PULL_REQUEST, **limits) -> Review:
    return await review_pull_request(
        session, github.client(), provider, pull_request, limits=EngineLimits(**limits)
    )


async def findings_of(session, review) -> list[Finding]:
    result = await session.scalars(
        select(Finding).where(Finding.review_id == review.id).order_by(Finding.id)
    )
    return list(result)


# --- the normal review ---------------------------------------------------------------------


async def test_a_review_with_findings_is_posted_once_with_inline_comments(db_session):
    github = FakeGitHub()
    provider = FakeProvider([problem(line=2, suggestion="Remove it.")])

    review = await run(db_session, github, provider)

    assert review.status == "done"
    assert github.posts == 1
    (posted,) = github.posted
    assert posted["event"] == "COMMENT"  # the bot only comments
    assert posted["commit_id"] == "abc1234def5678"
    (comment,) = posted["comments"]
    assert (comment["path"], comment["line"], comment["side"]) == ("app/a.py", 2, "RIGHT")
    assert "Problem on line 2" in comment["body"]
    assert "Remove it." in comment["body"]
    assert "Adds an import." in posted["body"]
    assert "**1 finding(s):** 1 high, 0 medium, 0 low." in posted["body"]
    assert posted["body"].endswith(marker_for(review))
    assert review.github_review_id == 900


async def test_the_review_records_tokens_model_cost_and_the_findings(db_session):
    github = FakeGitHub()

    review = await run(db_session, github, FakeProvider([problem()], tokens=(1000, 200)))

    assert (review.tokens_in, review.tokens_out) == (1000, 200)
    assert review.model == "claude-haiku-5-5"
    assert review.cost_usd == Decimal("0.000200")  # 1000 * 0.10/1M + 200 * 0.50/1M
    assert review.started_at and review.finished_at and review.analyzed_at
    (finding,) = await findings_of(db_session, review)
    assert (finding.file_path, finding.line, finding.severity) == ("app/a.py", 2, "high")
    assert finding.inline is True and finding.posted_at is not None


async def test_an_unknown_model_leaves_the_cost_empty_not_zero(db_session):
    review = await run(db_session, FakeGitHub(), FakeProvider([problem()], model="mystery-1"))

    assert review.cost_usd is None
    assert review.tokens_in == 1000


async def test_a_review_without_problems_says_so(db_session):
    github = FakeGitHub()

    review = await run(db_session, github, FakeProvider([]))

    assert review.status == "done"
    (posted,) = github.posted
    assert "comments" not in posted
    assert "No problems found" in posted["body"]


async def test_the_diff_the_model_sees_is_the_one_from_github(db_session):
    provider = FakeProvider([])

    await run(db_session, FakeGitHub(), provider)

    ((diff,),) = provider.calls
    assert (diff.filename, diff.patch) == ("app/a.py", PATCH)


# --- what the model says is checked, never trusted ------------------------------------------


async def test_a_finding_on_a_line_outside_the_diff_goes_into_the_text_not_inline(db_session):
    github = FakeGitHub()
    provider = FakeProvider([problem(line=2), problem(line=99, message="Far away")])

    review = await run(db_session, github, provider)

    (posted,) = github.posted
    assert [c["line"] for c in posted["comments"]] == [2]  # line 99 would make GitHub refuse
    assert "not attached to a line" in posted["body"]
    assert "`app/a.py:99`" in posted["body"] and "Far away" in posted["body"]
    by_line = {f.line: f for f in await findings_of(db_session, review)}
    assert by_line[2].inline is True and by_line[2].posted_at is not None
    assert by_line[99].inline is False and by_line[99].posted_at is None


async def test_a_finding_about_a_file_the_model_was_never_shown_is_dropped(db_session):
    github = FakeGitHub()

    review = await run(db_session, github, FakeProvider([problem(path="secret/other.py")]))

    assert await findings_of(db_session, review) == []
    assert "No problems found" in github.posted[0]["body"]


async def test_a_mention_in_the_models_text_cannot_ping_anyone(db_session):
    github = FakeGitHub()
    provider = FakeProvider(
        [problem(message="Ask @octocat and @org/team", suggestion="cc @someone")]
    )

    review = await run(db_session, github, provider)

    (finding,) = await findings_of(db_session, review)
    for text in (finding.message, finding.suggestion, github.posted[0]["comments"][0]["body"]):
        assert "@octocat" not in text and "@someone" not in text and "@org" not in text
    assert "octocat" in finding.message  # the words are still readable


async def test_the_model_cannot_forge_our_marker(db_session):
    forged = "<!-- pr-reviewer:review=1:run=1 -->"
    github = FakeGitHub()
    # Line 99 is outside the diff, so this finding is written into the review's own text.
    provider = FakeProvider((f"summary {forged}", [problem(line=99, message=forged)]))

    review = await run(db_session, github, provider)

    body = github.posted[0]["body"]
    assert forged not in body.replace(marker_for(review), "")  # only our real marker remains
    assert body.count("<!-- pr-reviewer:") == 1
    assert body.endswith(marker_for(review))


def test_neutralize_leaves_normal_text_alone():
    assert neutralize("use a@b.com or x @ y") == "use a@\u200bb.com or x @ y"
    assert neutralize("plain text, 5 > 3") == "plain text, 5 > 3"


async def test_findings_are_ranked_deduplicated_and_capped(db_session):
    github = FakeGitHub()
    provider = FakeProvider(
        [
            problem(line=1, severity="low", category="bug"),
            problem(line=3, severity="high", category="bug"),
            problem(line=3, severity="high", category="bug", message="the same again"),
            problem(line=2, severity="medium", category="testing"),
            problem(line=4, severity="medium", category="bug"),
        ]
    )

    review = await run(db_session, github, provider, max_findings=3)

    kept = await findings_of(db_session, review)
    assert [(f.severity, f.line) for f in kept] == [("high", 3), ("medium", 2), ("medium", 4)]


async def test_findings_below_the_minimum_severity_are_left_out(db_session):
    provider = FakeProvider([problem(line=1, severity="low"), problem(line=2, severity="medium")])

    review = await run(db_session, FakeGitHub(), provider, min_severity="medium")

    assert [f.severity for f in await findings_of(db_session, review)] == ["medium"]


# --- what is left out ----------------------------------------------------------------------


async def test_only_lock_files_means_no_model_call_and_no_comment(db_session):
    github = FakeGitHub(files=[pr_file("package-lock.json")])
    provider = FakeProvider([problem()])

    review = await run(db_session, github, provider)

    assert review.status == "skipped"
    assert "nothing to review" in review.error
    assert provider.calls == [] and github.posts == 0
    assert review.cost_usd is None and review.tokens_in == 0


async def test_skipped_files_are_listed_in_the_review(db_session):
    github = FakeGitHub(files=[pr_file(), pr_file("uv.lock")])

    review = await run(db_session, github, FakeProvider([]))

    assert "uv.lock: lock file" in review.notes
    body = github.posted[0]["body"]
    assert "1 file(s) not reviewed" in body and "uv.lock: lock file" in body


async def test_a_big_pull_request_is_split_and_the_tokens_are_added_up(db_session):
    files = [pr_file(f"app/f{i}.py", PATCH + "\n+" + "z" * 600) for i in range(3)]
    provider = FakeProvider(("one", []), ("two", []), ("three", []), tokens=(100, 10))

    review = await run(db_session, FakeGitHub(files=files), provider, max_chunk_chars=1000)

    assert len(provider.calls) == 3
    assert (review.tokens_in, review.tokens_out) == (300, 30)
    assert review.summary == "one two three"


async def test_files_beyond_the_chunk_limit_are_not_sent_to_the_model(db_session):
    files = [pr_file(f"app/f{i}.py", PATCH + "\n+" + "z" * 600) for i in range(5)]
    provider = FakeProvider([])

    review = await run(
        db_session, FakeGitHub(files=files), provider, max_chunk_chars=1000, max_chunks=2
    )

    assert len(provider.calls) == 2
    assert review.notes.count("too big for one review") == 3


async def test_when_the_model_declines_everything_the_review_is_skipped(db_session):
    github = FakeGitHub()

    review = await run(db_session, github, FakeProvider(LlmRefused("no")))

    assert review.status == "skipped"
    assert "declined" in review.error
    assert github.posts == 0


async def test_when_the_model_declines_one_chunk_the_others_still_count(db_session):
    files = [
        pr_file("app/a.py", PATCH + "\n+" + "z" * 600),
        pr_file("app/b.py", PATCH + "\n+" + "y" * 600),
    ]
    provider = FakeProvider(LlmRefused("no"), [problem(path="app/b.py", line=2)])

    review = await run(db_session, FakeGitHub(files=files), provider, max_chunk_chars=1000)

    assert review.status == "done"
    assert [f.file_path for f in await findings_of(db_session, review)] == ["app/b.py"]


# --- running it twice, crashes and retries -------------------------------------------------


async def test_a_second_run_for_the_same_commit_does_nothing(db_session):
    github, provider = FakeGitHub(), FakeProvider([problem()])
    first = await run(db_session, github, provider)
    started = first.started_at  # the same row comes back, so remember the value now
    requests_before, calls_before = len(github.requests), len(provider.calls)

    second = await run(db_session, github, provider)

    assert second.id == first.id and second.status == "done"
    assert second.started_at == started  # a finished review is not even taken again
    assert (len(github.requests), len(provider.calls)) == (requests_before, calls_before)
    assert github.posts == 1


async def test_a_new_commit_of_the_same_pull_request_is_a_new_review(db_session):
    github, provider = FakeGitHub(), FakeProvider([])
    await run(db_session, github, provider)

    newer = PullRequestRef("octo/repo", 7, 4242, "fff9999aaa0000")
    second = await run(db_session, github, provider, newer)

    assert second.head_sha == "fff9999aaa0000"
    assert await db_session.scalar(select(func.count()).select_from(Review)) == 2
    assert github.posts == 2


async def test_if_posting_fails_the_retry_does_not_ask_the_model_again(db_session):
    github, provider = FakeGitHub(post_statuses=[500]), FakeProvider([problem()])

    with pytest.raises(Exception, match="HTTP 500"):
        await run(db_session, github, provider)
    failed = await db_session.scalar(select(Review))
    assert failed.status == "failed" and "HTTP 500" in failed.error
    assert failed.analyzed_at is not None and failed.github_review_id is None
    assert len(await findings_of(db_session, failed)) == 1  # saved before posting

    review = await run(db_session, github, provider)

    assert review.status == "done" and review.error is None
    assert len(provider.calls) == 1  # the model was paid for once
    assert github.posts == 2  # one that failed, one that worked
    assert len(github.posted) == 1  # but GitHub only holds one review


async def test_a_crash_after_github_accepted_the_review_does_not_post_it_twice(db_session):
    github, provider = FakeGitHub(), FakeProvider([problem()])
    first = await run(db_session, github, provider)
    # The worker died before it could save GitHub's answer: as if the id was never written.
    await db_session.execute(
        update(Review).where(Review.id == first.id).values(status="failed", github_review_id=None)
    )
    await db_session.commit()
    db_session.expire_all()

    again = await run(db_session, github, provider)

    assert github.posts == 1  # no second review
    assert again.status == "done"
    assert again.github_review_id == first_github_id(github)


def first_github_id(github: FakeGitHub) -> int:
    return github.reviews[0]["id"]


async def test_a_review_with_our_marker_written_by_a_person_is_not_trusted(db_session):
    github, provider = FakeGitHub(), FakeProvider([problem()])
    first = await run(db_session, github, provider)
    github.reviews[0]["user"] = {"type": "User"}  # a person copied our marker
    await db_session.execute(
        update(Review).where(Review.id == first.id).values(status="failed", github_review_id=None)
    )
    await db_session.commit()
    db_session.expire_all()

    await run(db_session, github, provider)

    assert github.posts == 2  # a person's text cannot stop our review


async def test_a_marker_for_another_review_does_not_count(db_session):
    github = FakeGitHub()
    github.reviews.append(
        {"id": 5, "body": "<!-- pr-reviewer:review=424242:run=1 -->", "user": {"type": "Bot"}}
    )

    await run(db_session, github, FakeProvider([]))

    assert github.posts == 1


async def test_when_github_refuses_an_inline_comment_everything_goes_into_the_text(db_session):
    github = FakeGitHub(post_statuses=[422])
    provider = FakeProvider([problem(line=2, message="Look here")])

    review = await run(db_session, github, provider)

    assert review.status == "done"
    (posted,) = github.posted
    assert "comments" not in posted
    assert "Look here" in posted["body"]
    (finding,) = await findings_of(db_session, review)
    assert finding.posted_at is None  # it was not posted inline


async def test_if_github_refuses_even_the_plain_review_the_review_fails(db_session):
    github = FakeGitHub(post_statuses=[422, 422])

    with pytest.raises(GitHubRejected):
        await run(db_session, github, FakeProvider([problem()]))

    assert (await db_session.scalar(select(Review))).status == "failed"


async def test_a_model_error_fails_the_review_and_the_retry_tries_again(db_session):
    github = FakeGitHub()
    provider = FakeProvider(LlmError("overloaded"), [problem()])

    with pytest.raises(LlmError, match="overloaded"):
        await run(db_session, github, provider)
    failed = await db_session.scalar(select(Review))
    assert failed.status == "failed" and "overloaded" in failed.error
    assert failed.analyzed_at is None and github.posts == 0

    review = await run(db_session, github, provider)

    assert review.status == "done" and review.error is None
    assert len(provider.calls) == 2


async def test_a_rate_limit_from_the_model_reaches_the_queue_with_its_wait_time(db_session):
    provider = FakeProvider(LlmRateLimited("slow down", 33))

    with pytest.raises(LlmRateLimited) as raised:
        await run(db_session, FakeGitHub(), provider)

    assert raised.value.retry_after == 33


async def test_a_failed_attempt_leaves_no_half_saved_findings(db_session):
    # The model answered, but GitHub could not even list the files: nothing may be saved.
    github = FakeGitHub()
    github.files = None

    with pytest.raises(Exception):  # noqa: B017  (any error will do: we only look at what is left)
        await run(db_session, github, FakeProvider([problem()]))

    assert await db_session.scalar(select(func.count()).select_from(Finding)) == 0


# --- two workers at once -------------------------------------------------------------------


async def test_a_review_that_another_worker_is_running_right_now_is_not_started_again(db_session):
    github, provider = FakeGitHub(), FakeProvider([problem()])
    await run(db_session, github, provider)
    await db_session.execute(
        update(Review).values(status="running", started_at=datetime.now(UTC), github_review_id=None)
    )
    await db_session.commit()

    with pytest.raises(ReviewBusy):
        await run(db_session, github, provider)

    assert github.posts == 1 and len(provider.calls) == 1


async def test_a_review_left_running_by_a_crashed_worker_is_taken_over(db_session):
    github, provider = FakeGitHub(), FakeProvider([problem()])
    await run(db_session, github, provider)
    stale = datetime.now(UTC) - review_engine.RUNNING_LEASE - timedelta(minutes=1)
    await db_session.execute(
        update(Review).values(status="running", started_at=stale, github_review_id=None)
    )
    await db_session.commit()
    db_session.expire_all()

    review = await run(db_session, github, provider)

    assert review.status == "done"
    assert github.posts == 1  # found our own marker instead of posting again


async def test_two_jobs_for_the_same_commit_make_one_review_row(db_session):
    github, provider = FakeGitHub(), FakeProvider([])

    await run(db_session, github, provider)
    await run(db_session, github, provider)

    assert await db_session.scalar(select(func.count()).select_from(Review)) == 1


# --- the text of the review ----------------------------------------------------------------


async def test_the_marker_survives_even_when_the_text_has_to_be_cut(db_session, monkeypatch):
    monkeypatch.setattr(review_engine, "MAX_REVIEW_BODY", 400)
    github = FakeGitHub()
    # Lines 98 and 99 are outside the diff, so their long texts go into the review's text.
    provider = FakeProvider([problem(line=98, message="x" * 1400), problem(line=99)])

    review = await run(db_session, github, provider)

    body = github.posted[0]["body"]
    assert len(body) == 400  # it really was too long, and was cut to the limit
    assert body.endswith(marker_for(review))


async def test_the_review_says_it_is_only_a_suggestion(db_session):
    github = FakeGitHub()

    await run(db_session, github, FakeProvider([]))

    assert "never change code, approve or merge" in github.posted[0]["body"]


async def test_a_review_that_is_already_on_github_is_not_listed_or_posted_again(db_session):
    github, provider = FakeGitHub(), FakeProvider([problem()])
    first = await run(db_session, github, provider)
    # The worker died after saving GitHub's review id but before it wrote "done".
    await db_session.execute(update(Review).where(Review.id == first.id).values(status="failed"))
    await db_session.commit()
    db_session.expire_all()
    requests_before = len(github.requests)

    again = await run(db_session, github, provider)

    assert again.status == "done"
    assert len(github.requests) == requests_before  # not even a look at GitHub


# --- the tenant's own settings ---------------------------------------------------------------


def tenant(**changes):
    from app.services.tenants import TenantContext

    values = {
        "repository_id": None,
        "enabled": True,
        "suspended": False,
        "ignore_paths": (),
        "min_severity": None,
        "custom_instructions": "",
        "monthly_cap_usd": None,
        "spent_this_month_usd": Decimal(0),
    }
    values.update(changes)
    return TenantContext(**values)


async def run_with(session, github, provider, tenant_context, **limits) -> Review:
    return await review_pull_request(
        session,
        github.client(),
        provider,
        PULL_REQUEST,
        limits=EngineLimits(**limits),
        tenant=tenant_context,
    )


async def test_the_review_remembers_which_repository_it_belongs_to(db_session):
    from factories import make_installation, make_repo

    installation = await make_installation(db_session, "octo")
    repository = await make_repo(db_session, installation, "repo")

    review = await run_with(
        db_session, FakeGitHub(), FakeProvider([]), tenant(repository_id=repository.id)
    )

    assert review.repository_id == repository.id


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"enabled": False}, "switched off"),
        ({"suspended": True}, "suspended"),
        ({"monthly_cap_usd": Decimal("1"), "spent_this_month_usd": Decimal("1")}, "cost limit"),
    ],
)
async def test_a_tenant_that_may_not_be_reviewed_costs_nothing_and_posts_nothing(
    db_session, changes, words
):
    github, provider = FakeGitHub(), FakeProvider([problem()])

    review = await run_with(db_session, github, provider, tenant(**changes))

    assert review.status == "skipped" and words in review.error
    assert github.requests == [] and provider.calls == []  # not even the file list was read
    assert review.cost_usd is None and review.finished_at is not None


async def test_a_skipped_review_is_done_for_real_after_a_rerun_with_better_settings(db_session):
    github, provider = FakeGitHub(), FakeProvider([problem()])
    skipped = await run_with(db_session, github, provider, tenant(enabled=False))
    # What the rerun endpoint does to the row:
    await db_session.execute(
        update(Review)
        .where(Review.id == skipped.id)
        .values(status="queued", run=Review.run + 1, error=None, finished_at=None, started_at=None)
    )
    await db_session.commit()
    db_session.expire_all()

    review = await run_with(db_session, github, provider, tenant(enabled=True))

    assert review.status == "done" and review.run == 2 and github.posts == 1


async def test_the_repositorys_ignore_paths_are_applied_on_top_of_the_global_ones(db_session):
    github = FakeGitHub(files=[pr_file("docs/a.py"), pr_file("app/b.py"), pr_file("legacy/c.py")])
    provider = FakeProvider([])

    review = await run_with(
        db_session, github, provider, tenant(ignore_paths=("docs/",)), ignore=("legacy/",)
    )

    assert [f.filename for chunk in provider.calls for f in chunk] == ["app/b.py"]
    assert "docs/a.py: ignored by the repository's settings" in review.notes
    assert "legacy/c.py: ignored by the repository's settings" in review.notes


async def test_the_repositorys_minimum_severity_beats_the_global_one(db_session):
    provider = FakeProvider([problem(line=1, severity="low"), problem(line=2, severity="high")])

    review = await run_with(
        db_session, FakeGitHub(), provider, tenant(min_severity="high"), min_severity="low"
    )

    assert [f.severity for f in await findings_of(db_session, review)] == ["high"]


async def test_the_owners_notes_reach_the_model(db_session):
    provider = FakeProvider([])

    await run_with(
        db_session, FakeGitHub(), provider, tenant(custom_instructions="Look at SQL first.")
    )

    assert provider.instructions == ["Look at SQL first."]


async def test_without_notes_the_model_gets_empty_notes(db_session):
    provider = FakeProvider([])

    await run(db_session, FakeGitHub(), provider)

    assert provider.instructions == [""]


async def test_a_rerun_adds_its_tokens_and_cost_to_the_earlier_run(db_session):
    github, provider = FakeGitHub(), FakeProvider([problem()], tokens=(1000, 200))
    first = await run(db_session, github, provider)
    assert (first.tokens_in, first.cost_usd, first.run) == (1000, Decimal("0.000200"), 1)
    await db_session.execute(
        update(Review)
        .where(Review.id == first.id)
        .values(
            status="queued",
            run=2,
            analyzed_at=None,
            github_review_id=None,
            started_at=None,
            finished_at=None,
        )
    )
    await db_session.commit()
    db_session.expire_all()

    second = await run(db_session, github, provider)

    assert (second.tokens_in, second.tokens_out) == (2000, 400)
    assert second.cost_usd == Decimal("0.000400")
    assert second.status == "done" and second.run == 2
    assert github.posts == 2  # a new review for the new run
    assert marker_for(second) in github.posted[1]["body"]
    assert marker_for(second) not in github.posted[0]["body"]
