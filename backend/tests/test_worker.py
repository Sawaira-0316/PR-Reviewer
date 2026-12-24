"""Tests for the worker and its job handlers."""

import asyncio
import json
import time
from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from conftest import create_database_if_missing, test_database_url
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.testing import capture_logs

from app.core.config import get_settings
from app.db.models import Base, Installation, Job, Repository, Review, WebhookEvent
from app.db.session import get_engine
from app.llm.anthropic_provider import AnthropicReviewer
from app.llm.base import (
    FoundProblem,
    LlmError,
    LlmRateLimited,
    ProviderResult,
    ReviewOutput,
)
from app.services.github_client import GitHubClient, GitHubRateLimited
from app.workers import handlers
from app.workers import main as worker


async def test_worker_runs_until_told_to_stop(monkeypatch):
    async def empty_queue(worker_id):
        return None

    async def nothing_to_rescue():
        return None

    # This test is about starting and stopping, so it does not need a database.
    monkeypatch.setattr(worker, "take_next_job", empty_queue)
    monkeypatch.setattr(worker, "rescue_stuck_jobs", nothing_to_rescue)

    stop = asyncio.Event()
    with capture_logs() as logs:
        task = asyncio.create_task(worker.run(stop))
        await asyncio.sleep(0.01)
        assert not task.done()

        stop.set()
        await asyncio.wait_for(task, timeout=1)

    assert [entry["event"] for entry in logs] == ["worker_started", "worker_stopped"]


# --- the handlers ---------------------------------------------------------------------


def test_the_menu_has_the_review_handler():
    assert handlers.get_handler("review") is handlers.review


def test_an_unknown_job_type_is_refused():
    with pytest.raises(handlers.UnknownJobType, match="pizza"):
        handlers.get_handler("pizza")


async def test_the_stand_in_review_can_pretend_to_work():
    started = time.monotonic()
    await handlers.review(Job(id=1, type="review", payload={"seconds": 0.3}, attempts=1))

    assert time.monotonic() - started >= 0.25


async def test_the_stand_in_review_does_not_wait_for_a_real_job():
    started = time.monotonic()
    await handlers.review(Job(id=1, type="review", payload={}, attempts=1))

    assert time.monotonic() - started < 0.2


async def test_the_stand_in_review_can_fail():
    with pytest.raises(RuntimeError, match="demo failure"):
        await handlers.review(Job(id=1, type="review", payload={"fail": True}, attempts=1))


# --- the worker, running against a real test database -----------------------------------


@pytest.fixture
def fast(monkeypatch):
    """Shorten the worker's waits so the tests run quickly."""
    monkeypatch.setattr(worker, "POLL_EVERY", 0.05)
    monkeypatch.setattr(worker, "RESCUE_EVERY", 0.2)
    monkeypatch.setattr(worker, "ERROR_PAUSE", 0.1)
    monkeypatch.setattr(worker, "HEARTBEAT_EVERY", timedelta(seconds=0.2))


@pytest.fixture
async def queue_db(monkeypatch, fast):
    """The app's own engine, pointed at the test database, with tables that really commit.

    The worker opens its own connections and commits, so the usual db_session cannot be used.
    """
    url = test_database_url()
    if not (url.database or "").endswith("_test"):
        pytest.fail("Refusing to run tests: the database name must end in _test")
    await create_database_if_missing(url)

    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fake-webhook-secret-for-tests-only")
    get_settings.cache_clear()
    get_engine.cache_clear()
    engine = get_engine()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
        await engine.dispose()
        get_engine.cache_clear()
        get_settings.cache_clear()


async def add_job(engine, **values) -> int:
    values.setdefault("type", "review")
    values.setdefault("payload", {})
    async with AsyncSession(engine, expire_on_commit=False) as session:
        job = Job(**values)
        session.add(job)
        await session.commit()
        return job.id


async def get_job(engine, job_id: int) -> Job:
    async with AsyncSession(engine) as session:
        return await session.get(Job, job_id)


def has_status(engine, job_id: int, status: str):
    async def check() -> bool:
        return (await get_job(engine, job_id)).status == status

    return check


def count_with_status(engine, status: str, wanted: int):
    async def check() -> bool:
        async with AsyncSession(engine) as session:
            found = await session.scalar(select(func.count()).where(Job.status == status))
        return found == wanted

    return check


async def wait_until(check, seconds: float = 8.0) -> bool:
    """Ask every 50 ms whether something has happened, instead of sleeping a fixed time."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if await check():
            return True
        await asyncio.sleep(0.05)
    return False


@asynccontextmanager
async def running_worker(worker_id: str = "worker-1"):
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop, worker_id))
    try:
        yield
    finally:
        stop.set()
        await asyncio.wait_for(task, timeout=5)


async def test_a_job_is_run_and_marked_done(queue_db):
    job_id = await add_job(queue_db)

    async with running_worker():
        assert await wait_until(has_status(queue_db, job_id, "done"))

    job = await get_job(queue_db, job_id)
    assert job.locked_by is None
    assert job.attempts == 1


async def test_a_failing_job_goes_back_to_the_queue_with_its_error(queue_db):
    job_id = await add_job(queue_db, payload={"fail": True})

    async def failed_once() -> bool:
        job = await get_job(queue_db, job_id)
        return job.status == "queued" and job.last_error is not None

    async with running_worker():
        assert await wait_until(failed_once)

    job = await get_job(queue_db, job_id)
    assert job.attempts == 1
    assert job.last_error == "RuntimeError: demo failure"
    assert job.run_at > datetime.now(UTC) + timedelta(seconds=20)


async def test_a_job_of_an_unknown_type_fails_with_a_clear_error(queue_db):
    job_id = await add_job(queue_db, type="pizza")

    async def failed_once() -> bool:
        return (await get_job(queue_db, job_id)).last_error is not None

    async with running_worker():
        assert await wait_until(failed_once)

    assert (await get_job(queue_db, job_id)).last_error == "UnknownJobType: pizza"


async def test_a_failed_job_does_not_hold_up_other_jobs(queue_db):
    failing = await add_job(queue_db, payload={"fail": True})

    async def failed_once() -> bool:
        return (await get_job(queue_db, failing)).last_error is not None

    async with running_worker():
        assert await wait_until(failed_once)
        for number in range(10):
            await add_job(queue_db, payload={"number": number})
        assert await wait_until(count_with_status(queue_db, "done", 10))

    still_waiting = await get_job(queue_db, failing)
    assert still_waiting.status == "queued"
    assert still_waiting.attempts == 1


async def test_a_long_job_keeps_sending_heartbeats(queue_db):
    job_id = await add_job(queue_db, payload={"seconds": 1.5})

    async with running_worker():
        assert await wait_until(has_status(queue_db, job_id, "running"))
        first = (await get_job(queue_db, job_id)).locked_at

        async def heartbeat_arrived() -> bool:
            return (await get_job(queue_db, job_id)).locked_at > first

        assert await wait_until(heartbeat_arrived)
        assert await wait_until(has_status(queue_db, job_id, "done"))


async def test_a_job_left_by_a_dead_worker_is_rescued_and_finished(queue_db):
    job_id = await add_job(
        queue_db,
        status="running",
        locked_by="dead-worker",
        locked_at=datetime.now(UTC) - timedelta(minutes=5),
        attempts=1,
    )

    async with running_worker():
        assert await wait_until(has_status(queue_db, job_id, "done"))

    assert (await get_job(queue_db, job_id)).attempts == 2


async def test_the_worker_survives_a_database_error(queue_db, monkeypatch):
    real_take_next_job = worker.take_next_job
    calls = 0

    async def fails_once(worker_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectionError("the database went away")
        return await real_take_next_job(worker_id)

    monkeypatch.setattr(worker, "take_next_job", fails_once)
    job_id = await add_job(queue_db)

    with capture_logs() as logs:
        async with running_worker():
            assert await wait_until(has_status(queue_db, job_id, "done"))

    assert [entry["event"] for entry in logs].count("worker_error") == 1


async def test_a_worker_told_to_stop_while_idle_stops_at_once(queue_db, monkeypatch):
    monkeypatch.setattr(worker, "POLL_EVERY", 30)  # it would sleep 30 seconds if not woken
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    await asyncio.sleep(0.3)

    started = time.monotonic()
    stop.set()
    await asyncio.wait_for(task, timeout=5)

    assert time.monotonic() - started < 1


async def test_a_worker_told_to_stop_finishes_its_job_first(queue_db):
    job_id = await add_job(queue_db, payload={"seconds": 1})
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run(stop))
    assert await wait_until(has_status(queue_db, job_id, "running"))

    stop.set()
    await asyncio.wait_for(task, timeout=5)

    assert (await get_job(queue_db, job_id)).status == "done"


async def test_two_workers_run_every_job_exactly_once(queue_db):
    for number in range(20):
        await add_job(queue_db, payload={"number": number})

    with capture_logs() as logs:
        async with running_worker("worker-1"), running_worker("worker-2"):
            assert await wait_until(count_with_status(queue_db, "done", 20))

    started = Counter(entry["job_id"] for entry in logs if entry["event"] == "review_started")
    assert len(started) == 20
    assert max(started.values()) == 1
    async with AsyncSession(queue_db) as session:
        assert set((await session.scalars(select(Job.attempts))).all()) == {1}


async def test_a_job_taken_away_while_running_is_not_marked_done(queue_db, monkeypatch):
    async def handler_that_loses_the_job(job):
        async with queue_db.begin() as connection:
            await connection.execute(
                update(Job).where(Job.id == job.id).values(locked_by="someone-else")
            )

    monkeypatch.setattr(worker, "get_handler", lambda job_type: handler_that_loses_the_job)
    job_id = await add_job(queue_db)

    with capture_logs() as logs:

        async def loss_was_logged() -> bool:
            return any(entry["event"] == "job_lost_before_finishing" for entry in logs)

        async with running_worker():
            assert await wait_until(loss_was_logged)

    job = await get_job(queue_db, job_id)
    assert job.status == "running"
    assert job.locked_by == "someone-else"


async def test_a_job_that_github_rate_limited_waits_as_long_as_github_said(queue_db, monkeypatch):
    async def handler_that_is_rate_limited(job):
        raise GitHubRateLimited("GitHub asked us to slow down", retry_after=300)

    monkeypatch.setattr(worker, "get_handler", lambda job_type: handler_that_is_rate_limited)
    job_id = await add_job(queue_db)

    async def waiting() -> bool:
        job = await get_job(queue_db, job_id)
        return job.status == "queued" and job.last_error is not None

    with capture_logs() as logs:
        async with running_worker():
            assert await wait_until(waiting)

    job = await get_job(queue_db, job_id)
    wait = (job.run_at - datetime.now(UTC)).total_seconds()
    assert 250 < wait < 350  # about 300 seconds, not our usual 30 to 90
    assert job.last_error.startswith("GitHubRateLimited:")
    assert "job_rate_limited" in [entry["event"] for entry in logs]


# --- the review handler talking to (a fake) GitHub ------------------------------------------


class StubAuth:
    """Hands out one token, and remembers which installations asked for it."""

    def __init__(self):
        self.installation_ids = []

    async def installation_token(self, http, installation_id):
        self.installation_ids.append(installation_id)
        return "token-1"

    def forget(self, installation_id):
        pass


class FakeGitHub:
    """Stands in for api.github.com. Remembers every request and answers like GitHub."""

    def __init__(self, files=None, review_status=200, files_status=200, headers=None):
        self.files = (
            files
            if files is not None
            else [
                {
                    "filename": "a.py",
                    "status": "modified",
                    "additions": 5,
                    "deletions": 2,
                    "patch": "@@ -1,2 +1,3 @@\n import os\n+import evil\n x = 1",
                },
                {
                    "filename": "b.py",
                    "status": "added",
                    "additions": 10,
                    "deletions": 0,
                    "patch": "@@ -0,0 +1,2 @@\n+a = 1\n+b = 2",
                },
            ]
        )
        self.files_status = files_status
        self.review_status = review_status
        self.headers = headers or {}
        self.requests: list[httpx.Request] = []
        self.auth = StubAuth()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/files"):
            if self.files_status != 200:
                return httpx.Response(
                    self.files_status, headers=self.headers, json={"message": "nope"}
                )
            return httpx.Response(200, json=self.files)
        if request.method == "GET":  # the list of reviews already on the pull request
            return httpx.Response(200, json=[])
        if self.review_status != 200:
            return httpx.Response(self.review_status, json={"message": "nope"})
        return httpx.Response(200, json={"id": 99})

    def posted_reviews(self):
        return [r for r in self.requests if r.method == "POST"]


@pytest.fixture
def fake_github(monkeypatch):
    """Make the handler use a FakeGitHub instead of the real one."""

    def install(github: FakeGitHub | None):
        @asynccontextmanager
        async def session():
            if github is None:
                yield None
                return
            async with httpx.AsyncClient(transport=httpx.MockTransport(github)) as http:
                yield GitHubClient(http, github.auth)

        monkeypatch.setattr(handlers, "github_session", session)
        return github

    return install


async def add_event(engine, payload: dict, delivery_id: str = "d-1") -> int:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        event = WebhookEvent(
            delivery_id=delivery_id,
            body_hash=delivery_id,
            event_type="pull_request",
            action=payload.get("action"),
            payload=payload,
            status="received",
        )
        session.add(event)
        await session.commit()
        return event.id


def pull_request_event(**overrides) -> dict:
    payload = {
        "action": "opened",
        "number": 7,
        "pull_request": {"number": 7, "head": {"sha": "abc1234def5678"}},
        "repository": {"full_name": "octo/repo"},
        "installation": {"id": 4242},
    }
    payload.update(overrides)
    return payload


async def run_review_job(engine, payload: dict, expect: str = "done") -> Job:
    event_id = await add_event(engine, payload)
    job_id = await add_job(engine, payload={"event_id": event_id})
    async with running_worker():
        if expect == "done":
            assert await wait_until(has_status(engine, job_id, "done"))
        else:

            async def failed_once() -> bool:
                return (await get_job(engine, job_id)).last_error is not None

            assert await wait_until(failed_once)
    return await get_job(engine, job_id)


class FakeModel:
    """A model that reports one problem on line 2 of a.py."""

    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.calls = []

    async def review(self, files, instructions=""):
        self.calls.append(files)
        if self.error:
            raise self.error
        return ProviderResult(
            ReviewOutput(
                summary="Adds an import.",
                findings=[
                    FoundProblem(
                        file_path="a.py",
                        line=2,
                        severity="high",
                        category="security",
                        message="Do not import evil.",
                    )
                ],
            ),
            500,
            100,
            "claude-haiku-5-5",
        )


@pytest.fixture
def fake_model(monkeypatch):
    """Make the handler use a FakeModel instead of the real one. Call it to change the model."""
    model = FakeModel()

    def install(replacement=None):
        nonlocal model
        model = replacement if replacement is not None else model
        monkeypatch.setattr(handlers, "make_provider", lambda: model)
        return model

    install()
    return install


async def test_the_review_job_reviews_the_pull_request_and_posts_it(
    queue_db, fake_github, fake_model
):
    github = fake_github(FakeGitHub())
    model = fake_model()

    with capture_logs() as logs:
        await run_review_job(queue_db, pull_request_event())

    assert github.requests[0].url.path == "/repos/octo/repo/pulls/7/files"
    assert github.auth.installation_ids == [4242] * len(github.requests)  # from the event
    (posted,) = github.posted_reviews()
    assert posted.url.path == "/repos/octo/repo/pulls/7/reviews"
    body = json.loads(posted.content)
    assert body["event"] == "COMMENT"
    assert body["commit_id"] == "abc1234def5678"
    assert [(c["path"], c["line"]) for c in body["comments"]] == [("a.py", 2)]
    assert len(model.calls) == 1
    async with AsyncSession(queue_db) as session:
        review = await session.scalar(select(Review))
    assert (review.repo, review.pr_number, review.status) == ("octo/repo", 7, "done")
    assert review.github_review_id == 99 and review.event_id is not None
    result = next(entry for entry in logs if entry["event"] == "review_result")
    assert result["status"] == "done"


async def test_a_job_that_runs_twice_posts_one_review(queue_db, fake_github, fake_model):
    github = fake_github(FakeGitHub())
    model = fake_model()
    event_id = await add_event(queue_db, pull_request_event())

    for _ in range(2):
        job_id = await add_job(queue_db, payload={"event_id": event_id})
        async with running_worker():
            assert await wait_until(has_status(queue_db, job_id, "done"))

    assert len(github.posted_reviews()) == 1
    assert len(model.calls) == 1


async def test_without_an_anthropic_key_the_review_is_skipped_before_calling_anyone(
    queue_db, fake_github, monkeypatch
):
    github = fake_github(FakeGitHub())
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with capture_logs() as logs:
        job = await run_review_job(queue_db, pull_request_event())

    assert job.status == "done"
    assert github.requests == []
    skipped = next(entry for entry in logs if entry["event"] == "review_skipped")
    assert skipped["reason"] == "no Anthropic key is set"


async def test_a_rate_limited_model_brings_the_job_back_when_the_provider_said(
    queue_db, fake_github, fake_model
):
    fake_github(FakeGitHub())
    fake_model(FakeModel(error=LlmRateLimited("slow down", 120)))

    job = await run_review_job(queue_db, pull_request_event(), expect="failed")

    assert job.status == "queued"
    assert 90 < (job.run_at - datetime.now(UTC)).total_seconds() < 150
    assert job.last_error.startswith("LlmRateLimited:")


async def test_a_failed_model_call_is_retried_later_and_posts_nothing(
    queue_db, fake_github, fake_model
):
    github = fake_github(FakeGitHub())
    fake_model(FakeModel(error=LlmError("overloaded")))

    job = await run_review_job(queue_db, pull_request_event(), expect="failed")

    assert job.status == "queued" and job.attempts == 1
    assert "overloaded" in job.last_error
    assert github.posted_reviews() == []


def full_pull_request_event() -> dict:
    return pull_request_event(
        repository={
            "id": 555,
            "full_name": "octo/repo",
            "owner": {"login": "octo", "type": "User"},
        }
    )


async def test_the_review_job_records_the_tenant_and_links_the_review_to_the_repository(
    queue_db, fake_github, fake_model
):
    fake_github(FakeGitHub())
    fake_model()

    await run_review_job(queue_db, full_pull_request_event())

    async with AsyncSession(queue_db) as session:
        review = await session.scalar(select(Review))
        repository = await session.scalar(select(Repository))
        installation = await session.scalar(select(Installation))
    assert (installation.github_installation_id, installation.account_login) == (4242, "octo")
    assert repository.full_name == "octo/repo" and repository.installation_id == installation.id
    assert review.repository_id == repository.id and review.status == "done"


async def test_a_repository_switched_off_in_the_dashboard_is_not_reviewed(
    queue_db, fake_github, fake_model
):
    github = fake_github(FakeGitHub())
    model = fake_model()
    async with AsyncSession(queue_db, expire_on_commit=False) as session:
        installation = Installation(
            github_installation_id=4242, account_login="octo", account_type="User"
        )
        session.add(installation)
        await session.flush()
        session.add(
            Repository(
                installation_id=installation.id,
                github_repo_id=555,
                full_name="octo/repo",
                enabled=False,
            )
        )
        await session.commit()

    await run_review_job(queue_db, full_pull_request_event())

    assert github.requests == [] and model.calls == []
    async with AsyncSession(queue_db) as session:
        review = await session.scalar(select(Review))
    assert review.status == "skipped" and "switched off" in review.error


async def test_the_review_job_passes_the_limits_from_the_settings_to_the_engine(
    queue_db, fake_github, fake_model, monkeypatch
):
    fake_github(FakeGitHub())
    monkeypatch.setenv("REVIEW_MAX_FINDINGS", "3")
    monkeypatch.setenv("REVIEW_MIN_SEVERITY", "high")
    get_settings.cache_clear()
    seen = []
    real = handlers.review_pull_request

    async def spy(*args, **kwargs):
        seen.append(kwargs["limits"])
        return await real(*args, **kwargs)

    monkeypatch.setattr(handlers, "review_pull_request", spy)

    await run_review_job(queue_db, pull_request_event())

    assert (seen[0].max_findings, seen[0].min_severity) == (3, "high")


def test_the_real_model_is_used_when_a_key_is_set_and_its_limits_come_from_the_settings(
    monkeypatch,
):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@127.0.0.1:1/none")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fake-webhook-secret-for-tests-only")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    get_settings.cache_clear()
    assert handlers.make_provider() is None

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-key-for-tests")
    monkeypatch.setenv("REVIEW_MODEL", "claude-sonnet-5-6")
    monkeypatch.setenv("REVIEW_MAX_FINDINGS", "4")
    get_settings.cache_clear()
    assert isinstance(handlers.make_provider(), AnthropicReviewer)
    assert handlers.make_provider()._model == "claude-sonnet-5-6"
    assert handlers.engine_limits().max_findings == 4
    get_settings.cache_clear()


async def test_an_event_without_pull_request_details_is_skipped_without_calling_github(
    queue_db, fake_github
):
    github = fake_github(FakeGitHub())

    with capture_logs() as logs:
        job = await run_review_job(queue_db, {"action": "opened", "number": 7})

    assert job.status == "done"
    assert github.requests == []
    assert "review_skipped" in [entry["event"] for entry in logs]


async def test_without_a_github_app_the_review_is_skipped(queue_db, fake_github):
    fake_github(None)

    with capture_logs() as logs:
        job = await run_review_job(queue_db, pull_request_event())

    assert job.status == "done"
    skipped = next(entry for entry in logs if entry["event"] == "review_skipped")
    assert skipped["reason"] == "no GitHub App is set up"


async def test_a_job_for_an_event_that_does_not_exist_fails(queue_db, fake_github):
    fake_github(FakeGitHub())
    job_id = await add_job(queue_db, payload={"event_id": 987654})

    async def failed_once() -> bool:
        return (await get_job(queue_db, job_id)).last_error is not None

    async with running_worker():
        assert await wait_until(failed_once)

    assert (await get_job(queue_db, job_id)).last_error.startswith("LookupError")


async def test_a_github_error_fails_the_job_so_it_is_tried_again(queue_db, fake_github, fake_model):
    fake_github(FakeGitHub(files_status=500))

    job = await run_review_job(queue_db, pull_request_event(), expect="failed")

    assert job.status == "queued"
    assert job.attempts == 1
    assert job.last_error.startswith("GitHubError:")
    assert "HTTP 500" in job.last_error


async def test_a_job_rate_limited_by_github_comes_back_when_github_said(
    queue_db, fake_github, fake_model
):
    fake_github(FakeGitHub(files_status=403, headers={"retry-after": "90"}))

    job = await run_review_job(queue_db, pull_request_event(), expect="failed")

    assert job.status == "queued"
    assert 60 < (job.run_at - datetime.now(UTC)).total_seconds() < 120


# --- the GitHub App's login ---------------------------------------------------------------


def configure_app(monkeypatch, key_file):
    monkeypatch.setenv("GITHUB_APP_CLIENT_ID", "Iv23fake")
    monkeypatch.setenv("GITHUB_PRIVATE_KEY_PATH", str(key_file))
    get_settings.cache_clear()
    handlers.github_login.cache_clear()


@pytest.fixture
def clean_login_cache():
    handlers.github_login.cache_clear()
    yield
    handlers.github_login.cache_clear()


def test_without_a_github_app_there_is_no_login(clean_login_cache, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fake-webhook-secret-for-tests-only")
    monkeypatch.delenv("GITHUB_APP_CLIENT_ID", raising=False)
    monkeypatch.delenv("GITHUB_PRIVATE_KEY_PATH", raising=False)
    get_settings.cache_clear()

    assert handlers.github_login() is None


def test_the_login_is_made_once_and_reused(clean_login_cache, monkeypatch, tmp_path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_file = tmp_path / "app.pem"
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fake-webhook-secret-for-tests-only")
    configure_app(monkeypatch, key_file)

    first = handlers.github_login()

    assert first is not None
    assert handlers.github_login() is first  # so its tokens are reused from job to job


async def test_the_worker_refuses_to_start_when_the_private_key_is_unusable(
    clean_login_cache, monkeypatch, tmp_path
):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fake-webhook-secret-for-tests-only")
    configure_app(monkeypatch, tmp_path / "missing.pem")

    with capture_logs() as logs, pytest.raises(SystemExit) as stopped:
        await worker.main()

    assert stopped.value.code == 1
    reason = next(entry for entry in logs if entry["event"] == "github_app_not_usable")["reason"]
    assert "Cannot read the private key file" in reason
    get_settings.cache_clear()
