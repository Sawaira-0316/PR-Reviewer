"""Tests for installations and repositories, above all: nobody sees or changes another tenant."""

from decimal import Decimal

import pytest
from factories import make_installation, make_repo, make_review, make_user
from sqlalchemy import select

from app.db.models import Installation, Repository


@pytest.fixture
async def world(db_session):
    """Alice owns one installation, Bob is only a member of it. Carol has her own."""
    alice = await make_user(db_session, "alice")
    bob = await make_user(db_session, "bob")
    carol = await make_user(db_session, "carol")
    mine = await make_installation(db_session, "alice", [(alice, "owner"), (bob, "member")])
    hers = await make_installation(db_session, "carol", [(carol, "owner")], cap="5.00")
    return {
        "alice": alice,
        "bob": bob,
        "carol": carol,
        "mine": mine,
        "hers": hers,
        "repo": await make_repo(db_session, mine, "app"),
        "her_repo": await make_repo(db_session, hers, "secret-project"),
    }


# --- reading -------------------------------------------------------------------------------


async def test_installations_lists_only_the_ones_the_person_belongs_to(api, login, world):
    await login(world["alice"])

    body = (await api.get("/api/v1/installations")).json()

    assert [i["account_login"] for i in body] == ["alice"]
    assert body[0]["role"] == "owner" and body[0]["monthly_cost_cap_usd"] is None
    assert body[0]["suspended"] is False


async def test_a_member_sees_the_installation_with_the_member_role(api, login, world):
    await login(world["bob"])

    (item,) = (await api.get("/api/v1/installations")).json()

    assert (item["account_login"], item["role"]) == ("alice", "member")


async def test_the_installation_shows_the_cap_and_what_was_spent_this_month(
    api, db_session, login, world
):
    await make_review(db_session, world["hers"], cost="1.250000")
    await make_review(db_session, world["hers"], cost="0.500000", pr=2)
    await make_review(db_session, world["mine"], cost="9.000000")  # someone else's money
    await login(world["carol"])

    (item,) = (await api.get("/api/v1/installations")).json()

    assert Decimal(item["monthly_cost_cap_usd"]) == Decimal("5.00")
    assert Decimal(item["spent_this_month_usd"]) == Decimal("1.75")


async def test_repositories_of_my_installation_are_listed_with_their_settings(
    api, db_session, login, world
):
    await make_repo(
        db_session,
        world["mine"],
        "lib",
        ignore_paths=["docs/"],
        min_severity="high",
        custom_instructions="Focus on auth.",
    )
    await login(world["alice"])

    body = (await api.get(f"/api/v1/installations/{world['mine'].id}/repos")).json()

    assert [r["full_name"] for r in body] == ["alice/app", "alice/lib"]
    assert body[1]["ignore_paths"] == ["docs/"] and body[1]["min_severity"] == "high"
    assert body[1]["custom_instructions"] == "Focus on auth."
    assert body[0]["ignore_paths"] == [] and body[0]["enabled"] is True


# --- nobody sees another tenant ------------------------------------------------------------


async def test_another_tenants_repositories_answer_not_found_like_a_missing_one(api, login, world):
    await login(world["alice"])

    theirs = await api.get(f"/api/v1/installations/{world['hers'].id}/repos")
    missing = await api.get("/api/v1/installations/999999/repos")

    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json()  # no way to tell "exists" from "does not exist"


@pytest.mark.parametrize("method", ["get", "patch"])
async def test_every_installation_endpoint_needs_a_login(api, world, method):
    path = f"/api/v1/installations/{world['mine'].id}"
    calls = [
        getattr(api, method)(f"{path}/repos") if method == "get" else None,
        getattr(api, method)(f"{path}/settings", json={}) if method == "patch" else None,
    ]
    for call in calls:
        if call is not None:
            assert (await call).status_code == 401


async def test_a_stranger_cannot_change_settings_and_nothing_changes(api, db_session, login, world):
    await login(world["alice"])

    response = await api.patch(
        f"/api/v1/installations/{world['hers'].id}/settings", json={"monthly_cost_cap_usd": "999"}
    )
    repo_response = await api.patch(
        f"/api/v1/repos/{world['her_repo'].id}/settings", json={"enabled": False}
    )

    assert response.status_code == repo_response.status_code == 404
    await db_session.refresh(world["hers"])
    await db_session.refresh(world["her_repo"])
    assert world["hers"].monthly_cost_cap_usd == Decimal("5.00")
    assert world["her_repo"].enabled is True


# --- changing settings ---------------------------------------------------------------------


async def test_the_owner_can_set_and_remove_the_monthly_cap(api, db_session, login, world):
    await login(world["alice"])
    url = f"/api/v1/installations/{world['mine'].id}/settings"

    set_it = await api.patch(url, json={"monthly_cost_cap_usd": "12.50"})
    assert set_it.status_code == 200 and Decimal(set_it.json()["monthly_cost_cap_usd"]) == Decimal(
        "12.50"
    )
    stored = await db_session.scalar(
        select(Installation.monthly_cost_cap_usd).where(Installation.id == world["mine"].id)
    )
    assert stored == Decimal("12.50")

    removed = await api.patch(url, json={"monthly_cost_cap_usd": None})
    assert removed.json()["monthly_cost_cap_usd"] is None


async def test_a_plain_member_cannot_change_the_cap(api, db_session, login, world):
    await login(world["bob"])

    response = await api.patch(
        f"/api/v1/installations/{world['mine'].id}/settings", json={"monthly_cost_cap_usd": "1"}
    )

    assert response.status_code == 403
    await db_session.refresh(world["mine"])
    assert world["mine"].monthly_cost_cap_usd is None


@pytest.mark.parametrize(
    "body",
    [
        {},  # nothing to change
        {"monthly_cost_cap_usd": "-1"},
        {"monthly_cost_cap_usd": "100000.01"},
        {"monthly_cost_cap_usd": "1.234"},  # not whole cents
        {"monthly_cost_cap_usd": "lots"},
        {"account_login": "someone-else"},  # a field that does not exist
    ],
)
async def test_bad_installation_settings_are_refused(api, login, world, body):
    await login(world["alice"])

    response = await api.patch(f"/api/v1/installations/{world['mine'].id}/settings", json=body)

    assert response.status_code == 422


async def test_the_owner_changes_repository_settings_and_they_are_stored_together(
    api, db_session, login, world
):
    await login(world["alice"])
    url = f"/api/v1/repos/{world['repo'].id}/settings"

    first = await api.patch(
        url,
        json={"ignore_paths": ["docs/", "*.md"], "min_severity": "medium", "enabled": False},
    )
    second = await api.patch(url, json={"custom_instructions": "Check SQL queries."})

    assert first.status_code == second.status_code == 200
    body = second.json()
    assert body == {
        "id": world["repo"].id,
        "full_name": "alice/app",
        "enabled": False,
        "ignore_paths": ["docs/", "*.md"],  # the second change did not lose the first
        "min_severity": "medium",
        "custom_instructions": "Check SQL queries.",
    }
    stored = await db_session.scalar(select(Repository).where(Repository.id == world["repo"].id))
    assert stored.settings == {
        "ignore_paths": ["docs/", "*.md"],
        "min_severity": "medium",
        "custom_instructions": "Check SQL queries.",
    }


async def test_null_or_empty_puts_a_setting_back_to_its_default(api, login, world):
    await login(world["alice"])
    url = f"/api/v1/repos/{world['repo'].id}/settings"
    await api.patch(url, json={"ignore_paths": ["docs/"], "min_severity": "high"})

    body = (await api.patch(url, json={"ignore_paths": [], "min_severity": None})).json()

    assert body["ignore_paths"] == [] and body["min_severity"] is None


async def test_a_member_cannot_change_repository_settings(api, db_session, login, world):
    await login(world["bob"])

    response = await api.patch(
        f"/api/v1/repos/{world['repo'].id}/settings", json={"enabled": False}
    )

    assert response.status_code == 403
    await db_session.refresh(world["repo"])
    assert world["repo"].enabled is True


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"ignore_paths": ["../etc"]},
        {"ignore_paths": ["/absolute"]},
        {"ignore_paths": [""]},
        {"ignore_paths": ["x" * 201]},
        {"ignore_paths": ["a/"] * 51},
        {"min_severity": "urgent"},
        {"custom_instructions": "x" * 2001},
        {"enabled": "maybe"},
        {"github_repo_id": 1},
    ],
)
async def test_bad_repository_settings_are_refused(api, login, world, body):
    await login(world["alice"])

    response = await api.patch(f"/api/v1/repos/{world['repo'].id}/settings", json=body)

    assert response.status_code == 422
