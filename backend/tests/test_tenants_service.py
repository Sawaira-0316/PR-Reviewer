"""Tests for what a webhook tells us about the tenant, and the checks made before a review."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from factories import days_ago, make_installation, make_repo, make_review
from sqlalchemy import func, select

from app.db.models import Installation, Repository
from app.services.tenants import (
    TenantContext,
    TenantRef,
    month_start,
    prepare_tenant,
    spent_this_month,
    tenant_from_payload,
)
from app.services.webhook_ingest import ingest


def payload(**changes) -> dict:
    base = {
        "action": "opened",
        "installation": {"id": 4242},
        "repository": {
            "id": 555,
            "full_name": "octo/repo",
            "owner": {"login": "octo", "type": "User"},
        },
    }
    base.update(changes)
    return base


def test_the_tenant_is_read_from_the_event():
    assert tenant_from_payload(payload()) == TenantRef(4242, 555, "octo/repo", "octo", "User")


@pytest.mark.parametrize(
    "broken",
    [
        {"installation": {}},
        {"installation": {"id": "4242"}},
        {"installation": {"id": 0}},
        {"installation": {"id": True}},
        {"repository": {"id": 555, "full_name": "octo/repo"}},  # no owner
        {"repository": {"id": None, "full_name": "x/y", "owner": {"login": "x", "type": "User"}}},
        {"repository": {"id": 5, "full_name": "", "owner": {"login": "x", "type": "User"}}},
        {"repository": "octo/repo"},
        {"installation": None},
    ],
)
def test_an_event_that_does_not_say_clearly_has_no_tenant(broken):
    assert tenant_from_payload(payload(**broken)) is None


def test_the_fake_events_of_our_test_script_have_no_tenant():
    assert tenant_from_payload({"action": "opened"}) is None
    assert tenant_from_payload("not even a dict") is None


async def test_an_unknown_installation_and_repository_are_created_from_the_event(db_session):
    ref = tenant_from_payload(payload())

    context = await prepare_tenant(db_session, ref)

    installation = await db_session.scalar(select(Installation))
    assert (installation.github_installation_id, installation.account_login) == (4242, "octo")
    repository = await db_session.scalar(select(Repository))
    assert (repository.full_name, repository.installation_id) == ("octo/repo", installation.id)
    assert context.repository_id == repository.id and context.skip_reason is None
    assert (context.enabled, context.suspended, context.ignore_paths) == (True, False, ())
    assert context.min_severity is None and context.custom_instructions == ""


async def test_a_second_event_reuses_the_rows_and_refreshes_a_renamed_repository(db_session):
    first = await prepare_tenant(db_session, tenant_from_payload(payload()))

    renamed = payload(
        repository={
            "id": 555,
            "full_name": "octo/renamed",
            "owner": {"login": "octo", "type": "User"},
        }
    )
    second = await prepare_tenant(db_session, tenant_from_payload(renamed))

    assert second.repository_id == first.repository_id
    assert await db_session.scalar(select(func.count()).select_from(Repository)) == 1
    assert await db_session.scalar(select(func.count()).select_from(Installation)) == 1
    assert (await db_session.scalar(select(Repository.full_name))) == "octo/renamed"


async def test_the_settings_of_the_repository_are_read(db_session):
    installation = await make_installation(db_session, "octo", cap="5.00")
    installation.github_installation_id = 4242
    repo = await make_repo(
        db_session,
        installation,
        "repo",
        ignore_paths=["docs/", 5, "*.md"],  # a bad entry in the data is ignored, not trusted
        min_severity="high",
        custom_instructions="Focus on auth.",
    )
    repo.github_repo_id = 555
    repo.enabled = False
    await db_session.flush()

    context = await prepare_tenant(db_session, tenant_from_payload(payload()))

    assert context.ignore_paths == ("docs/", "*.md")
    assert (context.min_severity, context.custom_instructions) == ("high", "Focus on auth.")
    assert context.enabled is False and context.monthly_cap_usd == Decimal("5.00")


@pytest.mark.parametrize("stored", ["urgent", 3, None, ["high"]])
async def test_an_unknown_severity_in_the_settings_means_no_override(db_session, stored):
    installation = await make_installation(db_session, "octo")
    installation.github_installation_id = 4242
    repo = await make_repo(db_session, installation, "repo", min_severity=stored)
    repo.github_repo_id = 555
    await db_session.flush()

    assert (await prepare_tenant(db_session, tenant_from_payload(payload()))).min_severity is None


def context(**changes) -> TenantContext:
    values = {
        "repository_id": 1,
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


def test_a_normal_tenant_is_reviewed():
    assert context().skip_reason is None
    assert (
        context(monthly_cap_usd=Decimal("5"), spent_this_month_usd=Decimal("4.99")).skip_reason
        is None
    )


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"enabled": False}, "switched off"),
        ({"suspended": True}, "suspended"),
        ({"monthly_cap_usd": Decimal("5"), "spent_this_month_usd": Decimal("5")}, "cost limit"),
        ({"monthly_cap_usd": Decimal("5"), "spent_this_month_usd": Decimal("9")}, "cost limit"),
        ({"monthly_cap_usd": Decimal("0")}, "cost limit"),  # a cap of zero means no reviews
    ],
)
def test_reasons_not_to_review(changes, words):
    assert words in context(**changes).skip_reason


def test_a_cap_of_nothing_means_no_limit_even_after_big_spending():
    assert context(monthly_cap_usd=None, spent_this_month_usd=Decimal("999")).skip_reason is None


def test_the_month_starts_on_the_first_at_midnight_utc():
    assert month_start(datetime(2026, 12, 23, 14, 5, tzinfo=UTC)) == datetime(
        2026, 12, 1, tzinfo=UTC
    )


async def test_the_spending_of_this_month_counts_only_this_installation_and_this_month(db_session):
    mine = await make_installation(db_session, "mine")
    other = await make_installation(db_session, "other")
    await make_review(db_session, mine, cost="1.500000")
    await make_review(db_session, mine, pr=2, cost="0.250000")
    await make_review(db_session, mine, pr=3, cost="9.000000", when=days_ago(40))
    await make_review(db_session, mine, pr=4, cost=None, model=None)
    await make_review(db_session, other, cost="100.000000")

    spent = await spent_this_month(db_session, mine.github_installation_id)

    assert spent == Decimal("1.75")


# --- installation events from GitHub -------------------------------------------------------


async def send_installation_event(db_session, installation, action, n):
    return await ingest(
        db_session,
        f"delivery-{n}",
        f"hash-{n}",
        "installation",
        {"action": action, "installation": {"id": installation.github_installation_id}},
    )


@pytest.mark.parametrize("action", ["suspend", "deleted"])
async def test_a_suspended_or_removed_installation_is_marked(db_session, action):
    installation = await make_installation(db_session, "octo")

    await send_installation_event(db_session, installation, action, 1)

    await db_session.refresh(installation)
    assert installation.suspended_at is not None


async def test_unsuspending_or_reinstalling_clears_the_mark(db_session):
    installation = await make_installation(db_session, "octo")
    for n, action in enumerate(["suspend", "unsuspend", "deleted", "created"]):
        await send_installation_event(db_session, installation, action, n)
        await db_session.refresh(installation)
        assert (installation.suspended_at is not None) == (action in ("suspend", "deleted"))


async def test_the_suspension_time_is_kept_from_the_first_event(db_session):
    installation = await make_installation(db_session, "octo")
    await send_installation_event(db_session, installation, "suspend", 1)
    await db_session.refresh(installation)
    first = installation.suspended_at

    await send_installation_event(db_session, installation, "deleted", 2)

    await db_session.refresh(installation)
    assert installation.suspended_at == first


async def test_other_installation_actions_and_unknown_installations_change_nothing(db_session):
    installation = await make_installation(db_session, "octo")
    await send_installation_event(db_session, installation, "new_permissions_accepted", 1)
    ghost = Installation(github_installation_id=31337, account_login="x", account_type="User")

    await send_installation_event(db_session, ghost, "suspend", 2)  # no such row: no error

    await db_session.refresh(installation)
    assert installation.suspended_at is None
