"""Small helpers that put ready-made rows in the test database."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import count

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import create_session
from app.db.models import (
    Finding,
    Installation,
    InstallationMember,
    Repository,
    Review,
    User,
    WebhookEvent,
)

_ids = count(1000)


async def make_user(db: AsyncSession, login: str, *, is_admin: bool = False) -> User:
    user = User(github_id=next(_ids), login=login, avatar_url=None, is_admin=is_admin)
    db.add(user)
    await db.flush()
    return user


async def make_installation(
    db: AsyncSession,
    account: str,
    members: list[tuple[User, str]] = (),
    *,
    cap: str | None = None,
    account_type: str = "User",
) -> Installation:
    installation = Installation(
        github_installation_id=next(_ids),
        account_login=account,
        account_type=account_type,
        monthly_cost_cap_usd=Decimal(cap) if cap else None,
    )
    db.add(installation)
    await db.flush()
    for user, role in members:
        db.add(InstallationMember(user_id=user.id, installation_id=installation.id, role=role))
    await db.flush()
    return installation


async def make_repo(
    db: AsyncSession, installation: Installation, name: str, **settings
) -> Repository:
    repository = Repository(
        installation_id=installation.id,
        github_repo_id=next(_ids),
        full_name=f"{installation.account_login}/{name}",
        settings=settings,
    )
    db.add(repository)
    await db.flush()
    return repository


async def make_event(db: AsyncSession, *, event_type="pull_request", action="opened", payload=None):
    event = WebhookEvent(
        delivery_id=f"d-{next(_ids)}",
        body_hash=f"h-{next(_ids)}",
        event_type=event_type,
        action=action,
        payload=payload or {"action": action},
        status="received",
    )
    db.add(event)
    await db.flush()
    return event


async def make_review(
    db: AsyncSession,
    installation: Installation,
    repo: str = "repo",
    *,
    pr: int = 1,
    status: str = "done",
    cost: str | None = "0.010000",
    tokens: tuple[int, int] = (1000, 200),
    model: str | None = "claude-haiku-5-5",
    event: WebhookEvent | None = None,
    when: datetime | None = None,
    repository: Repository | None = None,
) -> Review:
    review = Review(
        repo=f"{installation.account_login}/{repo}",
        installation_id=installation.github_installation_id,
        pr_number=pr,
        head_sha=f"{next(_ids):040x}",
        status=status,
        cost_usd=Decimal(cost) if cost is not None else None,
        tokens_in=tokens[0],
        tokens_out=tokens[1],
        model=model,
        event_id=event.id if event else None,
        repository_id=repository.id if repository else None,
    )
    db.add(review)
    await db.flush()
    if when is not None:
        from sqlalchemy import update

        await db.execute(update(Review).where(Review.id == review.id).values(updated_at=when))
        await db.refresh(review)
    return review


async def make_finding(db: AsyncSession, review: Review, **values) -> Finding:
    values.setdefault("file_path", "app/a.py")
    values.setdefault("line", 2)
    values.setdefault("severity", "high")
    values.setdefault("category", "bug")
    values.setdefault("message", "A problem")
    finding = Finding(review_id=review.id, **values)
    db.add(finding)
    await db.flush()
    return finding


async def login_token(db: AsyncSession, user: User) -> str:
    token = await create_session(db, user)
    await db.commit()
    return token


def days_ago(days: float) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)
