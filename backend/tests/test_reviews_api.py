"""Tests for the reviews list and detail, re-run, and thumbs up/down."""

from decimal import Decimal

import pytest
from factories import (
    make_event,
    make_finding,
    make_installation,
    make_review,
    make_user,
)
from sqlalchemy import func, select

from app.db.models import Feedback, Finding, Job, Review


@pytest.fixture
async def world(db_session):
    alice = await make_user(db_session, "alice")
    bob = await make_user(db_session, "bob")
    carol = await make_user(db_session, "carol")
    mine = await make_installation(db_session, "alice", [(alice, "owner"), (bob, "member")])
    hers = await make_installation(db_session, "carol", [(carol, "owner")])
    return {"alice": alice, "bob": bob, "carol": carol, "mine": mine, "hers": hers}


# --- list ----------------------------------------------------------------------------------


async def test_the_list_shows_my_reviews_newest_first_and_never_anyone_elses(
    api, db_session, login, world
):
    first = await make_review(db_session, world["mine"], pr=1)
    second = await make_review(db_session, world["mine"], pr=2)
    await make_review(db_session, world["hers"], pr=3)
    await make_finding(db_session, second)
    await login(world["alice"])

    body = (await api.get("/api/v1/reviews")).json()

    assert [r["id"] for r in body["items"]] == [second.id, first.id]
    assert body["next_cursor"] is None
    assert body["items"][0]["findings"] == 1 and body["items"][1]["findings"] == 0
    assert body["items"][0]["repo"] == "alice/repo"


async def test_a_member_sees_the_reviews_of_the_installation_too(api, db_session, login, world):
    review = await make_review(db_session, world["mine"])
    await login(world["bob"])

    assert [r["id"] for r in (await api.get("/api/v1/reviews")).json()["items"]] == [review.id]


async def test_a_person_without_installations_sees_no_reviews(api, db_session, login, world):
    await make_review(db_session, world["mine"])
    stranger = await make_user(db_session, "stranger")
    await login(stranger)

    assert (await api.get("/api/v1/reviews")).json() == {"items": [], "next_cursor": None}


async def test_the_list_needs_a_login(api, world):
    assert (await api.get("/api/v1/reviews")).status_code == 401


async def test_the_list_can_be_filtered_by_repository_and_status(api, db_session, login, world):
    a = await make_review(db_session, world["mine"], "app", status="done")
    b = await make_review(db_session, world["mine"], "app", pr=2, status="failed")
    c = await make_review(db_session, world["mine"], "lib", status="done")
    await login(world["alice"])

    def ids(response):
        return {r["id"] for r in response.json()["items"]}

    assert ids(await api.get("/api/v1/reviews", params={"repo": "alice/app"})) == {a.id, b.id}
    assert ids(await api.get("/api/v1/reviews", params={"status": "done"})) == {a.id, c.id}
    both = await api.get("/api/v1/reviews", params={"repo": "alice/app", "status": "failed"})
    assert ids(both) == {b.id}
    assert (await api.get("/api/v1/reviews", params={"status": "bogus"})).status_code == 422


async def test_pages_follow_each_other_without_gaps_or_repeats(api, db_session, login, world):
    made = [await make_review(db_session, world["mine"], pr=n) for n in range(1, 6)]
    await login(world["alice"])

    seen, cursor = [], None
    for _ in range(5):
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        page = (await api.get("/api/v1/reviews", params=params)).json()
        seen += [r["id"] for r in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == [r.id for r in reversed(made)]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"cursor": 0}, {"cursor": "x"}])
async def test_a_bad_page_request_is_refused(api, login, world, params):
    await login(world["alice"])

    assert (await api.get("/api/v1/reviews", params=params)).status_code == 422


# --- detail --------------------------------------------------------------------------------


async def test_a_review_shows_its_findings_with_votes(api, db_session, login, world):
    review = await make_review(db_session, world["mine"])
    one = await make_finding(db_session, review, line=2, message="First", suggestion="Fix it")
    two = await make_finding(db_session, review, line=9, message="Second")
    db_session.add_all(
        [
            Feedback(finding_id=one.id, user_id=world["alice"].id, vote=1),
            Feedback(finding_id=one.id, user_id=world["bob"].id, vote=-1),
            Feedback(finding_id=two.id, user_id=world["bob"].id, vote=1),
        ]
    )
    await db_session.flush()
    await login(world["alice"])

    body = (await api.get(f"/api/v1/reviews/{review.id}")).json()

    first, second = body["findings_list"]
    assert (first["message"], first["suggestion"], first["votes_up"], first["votes_down"]) == (
        "First",
        "Fix it",
        1,
        1,
    )
    assert first["my_vote"] == 1 and second["my_vote"] is None and second["votes_up"] == 1
    assert body["findings"] == 2 and first["posted_inline"] is False


async def test_another_tenants_review_is_not_found(api, db_session, login, world):
    hers = await make_review(db_session, world["hers"])
    await login(world["alice"])

    theirs = await api.get(f"/api/v1/reviews/{hers.id}")
    missing = await api.get("/api/v1/reviews/999999")

    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json()


async def test_the_stream_address_is_not_mistaken_for_a_review_number(api, login, world):
    await login(world["alice"])

    response = await api.get("/api/v1/reviews/not-a-number")

    assert response.status_code == 422


# --- feedback ------------------------------------------------------------------------------


async def test_a_vote_is_saved_and_voting_again_changes_it(api, db_session, login, world):
    finding = await make_finding(db_session, await make_review(db_session, world["mine"]))
    await login(world["alice"])
    url = f"/api/v1/findings/{finding.id}/feedback"

    assert (await api.post(url, json={"vote": 1})).json() == {"finding_id": finding.id, "vote": 1}
    await api.post(url, json={"vote": -1})

    votes = (await db_session.scalars(select(Feedback.vote))).all()
    assert votes == [-1]  # one vote per person, the latest one


async def test_two_people_can_both_vote(api, db_session, login, world):
    finding = await make_finding(db_session, await make_review(db_session, world["mine"]))
    for person in (world["alice"], world["bob"]):
        await login(person)
        await api.post(f"/api/v1/findings/{finding.id}/feedback", json={"vote": 1})

    assert await db_session.scalar(select(func.count()).select_from(Feedback)) == 2


@pytest.mark.parametrize("vote", [0, 2, -2, "up", None])
async def test_only_plus_one_or_minus_one_is_a_vote(api, db_session, login, world, vote):
    finding = await make_finding(db_session, await make_review(db_session, world["mine"]))
    await login(world["alice"])

    response = await api.post(f"/api/v1/findings/{finding.id}/feedback", json={"vote": vote})

    assert response.status_code == 422


async def test_nobody_can_vote_on_another_tenants_finding(api, db_session, login, world):
    finding = await make_finding(db_session, await make_review(db_session, world["hers"]))
    await login(world["alice"])

    response = await api.post(f"/api/v1/findings/{finding.id}/feedback", json={"vote": 1})

    assert response.status_code == 404
    assert await db_session.scalar(select(func.count()).select_from(Feedback)) == 0


async def test_voting_needs_a_login_and_the_dashboard_origin(api, db_session, login, world):
    finding = await make_finding(db_session, await make_review(db_session, world["mine"]))
    url = f"/api/v1/findings/{finding.id}/feedback"
    assert (await api.post(url, json={"vote": 1})).status_code == 401
    await login(world["alice"])

    evil = await api.post(url, json={"vote": 1}, headers={"Origin": "https://evil.example"})

    assert evil.status_code == 403


# --- re-run --------------------------------------------------------------------------------


async def test_a_rerun_resets_the_review_and_queues_a_job(api, db_session, login, world):
    event = await make_event(db_session)
    review = await make_review(db_session, world["mine"], event=event, cost="0.020000")
    review.github_review_id = 77
    review.summary = "old"
    await make_finding(db_session, review)
    await login(world["alice"])

    response = await api.post(f"/api/v1/reviews/{review.id}/rerun")

    assert response.status_code == 202
    body = response.json()
    assert (body["status"], body["run"], body["findings"]) == ("queued", 2, 0)
    await db_session.refresh(review)
    assert review.github_review_id is None and review.summary is None
    assert review.analyzed_at is None and review.error is None
    assert review.cost_usd == Decimal("0.020000")  # money already spent is not forgotten
    assert await db_session.scalar(select(func.count()).select_from(Finding)) == 0
    job = await db_session.scalar(select(Job))
    assert (job.type, job.payload, job.status) == ("review", {"event_id": event.id}, "queued")


@pytest.mark.parametrize("status", ["queued", "running"])
async def test_a_review_that_is_being_worked_on_cannot_be_rerun(
    api, db_session, login, world, status
):
    review = await make_review(
        db_session, world["mine"], status=status, event=await make_event(db_session)
    )
    await login(world["alice"])

    response = await api.post(f"/api/v1/reviews/{review.id}/rerun")

    assert response.status_code == 409
    assert await db_session.scalar(select(func.count()).select_from(Job)) == 0
    await db_session.refresh(review)
    assert review.run == 1


@pytest.mark.parametrize("status", ["done", "failed", "skipped"])
async def test_finished_reviews_can_be_rerun(api, db_session, login, world, status):
    review = await make_review(
        db_session, world["mine"], status=status, event=await make_event(db_session)
    )
    await login(world["bob"])  # any member

    assert (await api.post(f"/api/v1/reviews/{review.id}/rerun")).status_code == 202


async def test_clicking_rerun_twice_queues_one_job(api, db_session, login, world):
    review = await make_review(db_session, world["mine"], event=await make_event(db_session))
    await login(world["alice"])

    first = await api.post(f"/api/v1/reviews/{review.id}/rerun")
    second = await api.post(f"/api/v1/reviews/{review.id}/rerun")

    assert (first.status_code, second.status_code) == (202, 409)
    assert await db_session.scalar(select(func.count()).select_from(Job)) == 1


async def test_a_review_whose_event_is_gone_cannot_be_rerun(api, db_session, login, world):
    review = await make_review(db_session, world["mine"], event=None)
    await login(world["alice"])

    assert (await api.post(f"/api/v1/reviews/{review.id}/rerun")).status_code == 409


async def test_nobody_can_rerun_another_tenants_review(api, db_session, login, world):
    review = await make_review(db_session, world["hers"], event=await make_event(db_session))
    await login(world["alice"])

    response = await api.post(f"/api/v1/reviews/{review.id}/rerun")

    assert response.status_code == 404
    assert await db_session.scalar(select(func.count()).select_from(Job)) == 0
    await db_session.refresh(review)
    assert (review.status, review.run) == ("done", 1)
    assert await db_session.scalar(select(func.count()).select_from(Review)) == 1
