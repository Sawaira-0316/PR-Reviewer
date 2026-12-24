"""Tenants: people who log in, accounts that installed the App, and their repositories.

An *installation* is the tenant. A person may see an installation only through the
`installation_members` table, and every query of tenant data starts from `visible_installation_ids`.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Installation, InstallationMember, Repository, Review, User
from app.services.github_oauth import GitHubInstallation, GitHubUser

SEVERITIES = ("low", "medium", "high")


def visible_installation_ids(user_id: int):
    """A sub-query: the (database) ids of the installations this person belongs to."""
    return select(InstallationMember.installation_id).where(InstallationMember.user_id == user_id)


def github_ids_of_visible_installations(user_id: int):
    """The same installations, by GitHub's id (which is what `reviews.installation_id` holds)."""
    return select(Installation.github_installation_id).where(
        Installation.id.in_(visible_installation_ids(user_id))
    )


async def role_in(session: AsyncSession, user_id: int, installation_id: int) -> str | None:
    """ "owner", "member", or None when the person has no access (or it does not exist)."""
    return await session.scalar(
        select(InstallationMember.role).where(
            InstallationMember.user_id == user_id,
            InstallationMember.installation_id == installation_id,
        )
    )


async def upsert_user(
    session: AsyncSession, github_user: GitHubUser, admin_logins: set[str]
) -> User:
    """Create the person on first login, and refresh their name and picture on later ones."""
    user = await session.scalar(
        insert(User)
        .values(
            github_id=github_user.id,
            login=github_user.login,
            avatar_url=github_user.avatar_url,
            is_admin=github_user.login.lower() in admin_logins,
        )
        .on_conflict_do_update(
            index_elements=["github_id"],
            set_={
                "login": github_user.login,
                "avatar_url": github_user.avatar_url,
                "is_admin": github_user.login.lower() in admin_logins,
            },
        )
        .returning(User)
        .execution_options(populate_existing=True)
    )
    return user  # type: ignore[return-value]


async def upsert_installation(
    session: AsyncSession, github_id: int, account_login: str, account_type: str
) -> Installation:
    installation = await session.scalar(
        insert(Installation)
        .values(
            github_installation_id=github_id,
            account_login=account_login,
            account_type=account_type,
        )
        .on_conflict_do_update(
            index_elements=["github_installation_id"],
            set_={"account_login": account_login, "account_type": account_type},
        )
        .returning(Installation)
        .execution_options(populate_existing=True)
    )
    return installation  # type: ignore[return-value]


async def sync_memberships(
    session: AsyncSession, user: User, installations: list[GitHubInstallation]
) -> None:
    """Make the person's memberships exactly what GitHub says they can reach right now.

    Someone who lost access on GitHub loses it here at their next login. The role is "owner"
    when the installation is on their own account, otherwise "member". GitHub does not tell us
    who is an administrator of an organisation, so organisation settings are changed by the
    operator (see the admin API) until that is solved.
    """
    keep: list[int] = []
    for item in installations:
        installation = await upsert_installation(
            session, item.id, item.account_login, item.account_type
        )
        role = (
            "owner"
            if item.account_type == "User" and item.account_login.lower() == user.login.lower()
            else "member"
        )
        await session.execute(
            insert(InstallationMember)
            .values(user_id=user.id, installation_id=installation.id, role=role)
            .on_conflict_do_update(
                index_elements=["user_id", "installation_id"], set_={"role": role}
            )
        )
        keep.append(installation.id)
    await session.execute(
        delete(InstallationMember).where(
            InstallationMember.user_id == user.id,
            InstallationMember.installation_id.not_in(keep) if keep else True,
        )
    )


# --- what a webhook tells us about the tenant ---------------------------------------------


@dataclass(frozen=True)
class TenantRef:
    installation_id: int  # GitHub's id
    repo_id: int  # GitHub's id
    full_name: str
    owner_login: str
    owner_type: str


def tenant_from_payload(payload: Any) -> TenantRef | None:
    """Who a pull request event belongs to, or None when the event does not say clearly."""
    try:
        repo = payload["repository"]
        owner = repo["owner"]
        ref = TenantRef(
            installation_id=payload["installation"]["id"],
            repo_id=repo["id"],
            full_name=repo["full_name"],
            owner_login=owner["login"],
            owner_type=owner["type"],
        )
    except (KeyError, TypeError):
        return None
    numbers = (ref.installation_id, ref.repo_id)
    if not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in numbers):
        return None
    if not all(isinstance(t, str) and t for t in (ref.full_name, ref.owner_login, ref.owner_type)):
        return None
    return ref


@dataclass(frozen=True)
class TenantContext:
    """What the review needs to know about its tenant, read once at the start of a job."""

    repository_id: int
    enabled: bool
    suspended: bool
    ignore_paths: tuple[str, ...]
    min_severity: str | None
    custom_instructions: str
    monthly_cap_usd: Decimal | None
    spent_this_month_usd: Decimal

    @property
    def skip_reason(self) -> str | None:
        if self.suspended:
            return "the installation is suspended or was removed"
        if not self.enabled:
            return "reviews are switched off for this repository"
        cap = self.monthly_cap_usd
        if cap is not None and self.spent_this_month_usd >= cap:
            return "the monthly cost limit for this installation was reached"
        return None


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def spent_this_month(
    session: AsyncSession, github_installation_id: int, now: datetime | None = None
) -> Decimal:
    total = await session.scalar(
        select(func.coalesce(func.sum(Review.cost_usd), 0)).where(
            Review.installation_id == github_installation_id,
            Review.updated_at >= month_start(now),
        )
    )
    return Decimal(total or 0)


async def prepare_tenant(session: AsyncSession, ref: TenantRef) -> TenantContext:
    """Record the installation and repository an event came from, and read their settings.

    An installation we have never seen is created here (owner of the repository = the account),
    so reviews work even before anyone has logged in to the dashboard.
    """
    installation = await upsert_installation(
        session, ref.installation_id, ref.owner_login, ref.owner_type
    )
    repository = await session.scalar(
        insert(Repository)
        .values(
            installation_id=installation.id,
            github_repo_id=ref.repo_id,
            full_name=ref.full_name,
        )
        .on_conflict_do_update(
            index_elements=["github_repo_id"],
            set_={"full_name": ref.full_name, "installation_id": installation.id},
        )
        .returning(Repository)
        .execution_options(populate_existing=True)
    )
    settings = repository.settings or {}
    paths = settings.get("ignore_paths")
    severity = settings.get("min_severity")
    instructions = settings.get("custom_instructions")
    context = TenantContext(
        repository_id=repository.id,
        enabled=repository.enabled,
        suspended=installation.suspended_at is not None,
        ignore_paths=tuple(p for p in paths if isinstance(p, str))
        if isinstance(paths, list)
        else (),
        min_severity=severity if severity in SEVERITIES else None,
        custom_instructions=instructions if isinstance(instructions, str) else "",
        monthly_cap_usd=installation.monthly_cost_cap_usd,
        spent_this_month_usd=await spent_this_month(session, ref.installation_id),
    )
    await session.commit()
    return context
