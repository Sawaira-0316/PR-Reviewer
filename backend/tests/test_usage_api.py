"""Tests for the cost and usage numbers."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from factories import (
    days_ago,
    make_finding,
    make_installation,
    make_review,
    make_user,
)

from app.db.models import Feedback


@pytest.fixture
async def world(db_session):
    alice = await make_user(db_session, "alice")
    carol = await make_user(db_session, "carol")
    return {
        "alice": alice,
        "mine": await make_installation(db_session, "alice", [(alice, "owner")]),
        "other_mine": await make_installation(db_session, "alice-org", [(alice, "member")]),
        "hers": await make_installation(db_session, "carol", [(carol, "owner")]),
    }


async def test_the_summary_adds_up_my_reviews_only(api, db_session, login, world):
    await make_review(db_session, world["mine"], cost="0.010000", tokens=(1000, 100))
    await make_review(db_session, world["mine"], pr=2, cost="0.030000", tokens=(3000, 300))
    await make_review(
        db_session, world["mine"], pr=3, status="failed", cost=None, model=None, tokens=(0, 0)
    )
    await make_review(db_session, world["hers"], cost="50.000000", tokens=(9, 9))
    await login(world["alice"])

    body = (await api.get("/api/v1/usage/summary")).json()

    assert body["reviews"] == {"done": 2, "failed": 1}
    assert (body["tokens_in"], body["tokens_out"]) == (4000, 400)
    assert Decimal(body["cost_usd"]) == Decimal("0.04")
    assert body["unpriced_reviews"] == 0  # the failed one never reached a model


async def test_a_review_with_an_unknown_price_is_counted_not_hidden(api, db_session, login, world):
    await make_review(db_session, world["mine"], cost=None, model="mystery-1")
    await login(world["alice"])

    body = (await api.get("/api/v1/usage/summary")).json()

    assert body["unpriced_reviews"] == 1 and Decimal(body["cost_usd"]) == 0


async def test_old_reviews_are_outside_the_window(api, db_session, login, world):
    await make_review(db_session, world["mine"], cost="1.000000", when=days_ago(40))
    await make_review(db_session, world["mine"], pr=2, cost="2.000000", when=days_ago(3))
    await login(world["alice"])

    last_30 = (await api.get("/api/v1/usage/summary")).json()
    last_7 = (await api.get("/api/v1/usage/summary", params={"days": 7})).json()
    last_60 = (await api.get("/api/v1/usage/summary", params={"days": 60})).json()

    assert [Decimal(b["cost_usd"]) for b in (last_30, last_7, last_60)] == [2, 2, 3]


async def test_the_summary_can_be_limited_to_one_installation(api, db_session, login, world):
    await make_review(db_session, world["mine"], cost="1.000000")
    await make_review(db_session, world["other_mine"], cost="4.000000")
    await login(world["alice"])

    one = (
        await api.get("/api/v1/usage/summary", params={"installation_id": world["mine"].id})
    ).json()
    both = (await api.get("/api/v1/usage/summary")).json()

    assert (Decimal(one["cost_usd"]), Decimal(both["cost_usd"])) == (1, 5)


async def test_asking_about_another_tenants_installation_is_not_found(
    api, db_session, login, world
):
    await make_review(db_session, world["hers"], cost="50.000000")
    await login(world["alice"])

    for path in ("summary", "daily"):
        response = await api.get(
            f"/api/v1/usage/{path}", params={"installation_id": world["hers"].id}
        )
        assert response.status_code == 404


async def test_thumbs_are_counted(api, db_session, login, world):
    finding = await make_finding(db_session, await make_review(db_session, world["mine"]))
    bob = await make_user(db_session, "bob")
    carol = await make_user(db_session, "carol2")
    db_session.add_all(
        [
            Feedback(finding_id=finding.id, user_id=world["alice"].id, vote=1),
            Feedback(finding_id=finding.id, user_id=bob.id, vote=1),
            Feedback(finding_id=finding.id, user_id=carol.id, vote=-1),
        ]
    )
    await db_session.flush()
    await login(world["alice"])

    body = (await api.get("/api/v1/usage/summary")).json()

    assert (body["thumbs_up"], body["thumbs_down"]) == (2, 1)


async def test_the_month_to_date_ignores_last_month(api, db_session, login, world):
    await make_review(db_session, world["mine"], cost="1.000000")
    await make_review(db_session, world["mine"], pr=2, cost="7.000000", when=days_ago(45))
    await login(world["alice"])

    body = (await api.get("/api/v1/usage/summary", params={"days": 90})).json()

    assert Decimal(body["cost_usd"]) == 8
    assert Decimal(body["spent_this_month_usd"]) == 1


async def test_the_daily_numbers_have_one_row_per_day_with_zeros_for_quiet_days(
    api, db_session, login, world
):
    await make_review(db_session, world["mine"], cost="1.000000", tokens=(10, 1))
    await make_review(db_session, world["mine"], pr=2, cost="2.000000", tokens=(20, 2))
    await make_review(
        db_session, world["mine"], pr=3, cost="4.000000", tokens=(40, 4), when=days_ago(2)
    )
    await login(world["alice"])

    rows = (await api.get("/api/v1/usage/daily", params={"days": 5})).json()

    assert len(rows) == 5
    today = datetime.now(UTC).date().isoformat()
    assert rows[-1]["date"] == today
    assert [r["reviews"] for r in rows] == [0, 0, 1, 0, 2]
    assert (rows[-1]["tokens_in"], rows[-1]["tokens_out"]) == (30, 3)
    assert Decimal(rows[-1]["cost_usd"]) == 3 and Decimal(rows[2]["cost_usd"]) == 4
    assert Decimal(rows[0]["cost_usd"]) == 0
    assert [r["date"] for r in rows] == sorted(r["date"] for r in rows)


@pytest.mark.parametrize("days", [0, 366, "x"])
async def test_a_silly_number_of_days_is_refused(api, login, world, days):
    await login(world["alice"])

    for path in ("summary", "daily"):
        assert (await api.get(f"/api/v1/usage/{path}", params={"days": days})).status_code == 422


async def test_usage_needs_a_login(api, world):
    for path in ("summary", "daily"):
        assert (await api.get(f"/api/v1/usage/{path}")).status_code == 401
