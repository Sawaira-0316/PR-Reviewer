"""Tests for the live feed of review changes."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import KeepOpen
from factories import make_installation, make_review, make_user
from sqlalchemy import update

from app.db.models import Review
from app.services.review_stream import review_changes


@pytest.fixture
async def world(db_session):
    alice = await make_user(db_session, "alice")
    carol = await make_user(db_session, "carol")
    return {
        "alice": alice,
        "mine": await make_installation(db_session, "alice", [(alice, "owner")]),
        "hers": await make_installation(db_session, "carol", [(carol, "owner")]),
    }


class Rounds:
    """Lets the feed run a fixed number of rounds, doing something between them."""

    def __init__(self, count, between=None):
        self.count = count
        self.between = between or self.nothing
        self.done = 0

    @staticmethod
    async def nothing(round_number):
        return None

    async def __call__(self) -> bool:
        if self.done >= self.count:
            return True
        await self.between(self.done)
        self.done += 1
        return False


def feed(db_session, user, rounds, **options):
    options.setdefault("poll_seconds", 0)
    return review_changes(lambda: KeepOpen(db_session), user.id, is_stopped=rounds, **options)


async def collect(generator) -> list[str]:
    return [message async for message in generator]


def data_of(message: str) -> dict:
    assert message.startswith("event: review\ndata: ") and message.endswith("\n\n")
    return json.loads(message.split("data: ", 1)[1])


async def test_a_change_to_my_review_is_sent_once(db_session, world):
    start = datetime.now(UTC) - timedelta(seconds=1)
    review = await make_review(db_session, world["mine"], status="running")

    messages = await collect(feed(db_session, world["alice"], Rounds(3), since=start))

    (message,) = messages  # three looks, one message: nothing changed after the first
    assert data_of(message) == {
        "id": review.id,
        "repo": "alice/repo",
        "pr_number": 1,
        "head_sha": review.head_sha,
        "status": "running",
        "run": 1,
        "updated_at": review.updated_at.isoformat(),
    }


async def test_changes_of_other_tenants_are_never_sent(db_session, world):
    start = datetime.now(UTC) - timedelta(seconds=1)
    await make_review(db_session, world["hers"])

    assert await collect(feed(db_session, world["alice"], Rounds(2), since=start)) == []


async def test_nothing_from_before_the_stream_started_is_sent(db_session, world):
    await make_review(db_session, world["mine"], when=datetime.now(UTC) - timedelta(hours=1))

    assert await collect(feed(db_session, world["alice"], Rounds(2))) == []


async def test_a_later_change_is_sent_when_it_happens(db_session, world):
    review = await make_review(db_session, world["mine"], status="queued")
    start = datetime.now(UTC) + timedelta(seconds=0)  # after the review was made

    async def between(round_number):
        if round_number == 1:
            await db_session.execute(
                update(Review).where(Review.id == review.id).values(status="done")
            )

    messages = await collect(feed(db_session, world["alice"], Rounds(4, between), since=start))

    assert [data_of(m)["status"] for m in messages] == ["done"]


async def test_several_changes_arrive_in_the_order_they_happened(db_session, world):
    start = datetime.now(UTC) - timedelta(seconds=5)
    first = await make_review(db_session, world["mine"], pr=1)
    second = await make_review(db_session, world["mine"], pr=2)
    third = await make_review(db_session, world["mine"], pr=3)

    messages = await collect(feed(db_session, world["alice"], Rounds(2), since=start))

    assert [data_of(m)["id"] for m in messages] == [first.id, second.id, third.id]


async def test_a_quiet_connection_gets_a_keepalive_line(db_session, world):
    messages = await collect(
        feed(db_session, world["alice"], Rounds(3), keepalive_seconds=0, poll_seconds=0)
    )

    assert messages and all(m == ": keepalive\n\n" for m in messages)


async def test_the_feed_ends_when_the_page_goes_away(db_session, world):
    assert await collect(feed(db_session, world["alice"], Rounds(0))) == []


async def test_the_live_feed_needs_a_login(api):
    response = await api.get("/api/v1/reviews/stream")

    assert response.status_code == 401


async def test_the_live_feed_has_the_right_headers_for_a_stream(
    api, db_session, login, world, monkeypatch
):
    import app.api.reviews as reviews_api

    async def one_message(*args, **kwargs):
        yield ": hello\n\n"

    monkeypatch.setattr(reviews_api, "review_changes", one_message)
    await login(world["alice"])

    response = await api.get("/api/v1/reviews/stream")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.text == ": hello\n\n"
