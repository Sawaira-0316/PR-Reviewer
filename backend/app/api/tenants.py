"""Installations and repositories: who they are and how reviews are set up for them.

Everything here starts from the installations the logged-in person belongs to. An installation
that exists but belongs to someone else answers "not found", exactly like one that does not
exist, so nobody can find out which accounts use the service.
"""

from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import current_user, require_same_origin
from app.db.models import Installation, InstallationMember, Repository, User
from app.db.session import get_session
from app.services import tenants

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_same_origin)], tags=["tenants"])


class InstallationOut(BaseModel):
    id: int
    github_installation_id: int
    account_login: str
    account_type: str
    role: str
    monthly_cost_cap_usd: Decimal | None
    spent_this_month_usd: Decimal
    suspended: bool


class RepositoryOut(BaseModel):
    id: int
    full_name: str
    enabled: bool
    ignore_paths: list[str]
    min_severity: str | None
    custom_instructions: str


class InstallationSettings(BaseModel):
    """Send only the fields to change. `null` removes the limit."""

    model_config = ConfigDict(extra="forbid")

    monthly_cost_cap_usd: Decimal | None = Field(default=None, ge=0, le=100_000, decimal_places=2)


class RepositorySettings(BaseModel):
    """Send only the fields to change. `null` puts a setting back to its default."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    ignore_paths: list[str] | None = Field(default=None, max_length=50)
    min_severity: Literal["low", "medium", "high"] | None = None
    custom_instructions: str | None = Field(default=None, max_length=2000)

    @field_validator("ignore_paths")
    @classmethod
    def sensible_paths(cls, paths: list[str] | None) -> list[str] | None:
        for path in paths or []:
            if not path or len(path) > 200 or path.startswith("/") or ".." in path:
                raise ValueError("each path must be a short relative folder or file pattern")
        return paths


def installation_out(installation: Installation, role: str, spent: Decimal) -> InstallationOut:
    return InstallationOut(
        id=installation.id,
        github_installation_id=installation.github_installation_id,
        account_login=installation.account_login,
        account_type=installation.account_type,
        role=role,
        monthly_cost_cap_usd=installation.monthly_cost_cap_usd,
        spent_this_month_usd=spent,
        suspended=installation.suspended_at is not None,
    )


def repository_out(repository: Repository) -> RepositoryOut:
    settings = repository.settings or {}
    return RepositoryOut(
        id=repository.id,
        full_name=repository.full_name,
        enabled=repository.enabled,
        ignore_paths=settings.get("ignore_paths", []),
        min_severity=settings.get("min_severity"),
        custom_instructions=settings.get("custom_instructions", ""),
    )


async def installation_for(
    session: AsyncSession, user: User, installation_id: int, *, owner_only: bool = False
) -> tuple[Installation, str]:
    row = (
        await session.execute(
            select(Installation, InstallationMember.role)
            .join(InstallationMember, InstallationMember.installation_id == Installation.id)
            .where(Installation.id == installation_id, InstallationMember.user_id == user.id)
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Installation not found")
    installation, role = row
    if owner_only and role != "owner":
        raise HTTPException(403, "Only the owner of the installation can change this")
    return installation, role


async def repository_for(
    session: AsyncSession, user: User, repository_id: int, *, owner_only: bool = False
) -> Repository:
    row = (
        await session.execute(
            select(Repository, InstallationMember.role)
            .join(
                InstallationMember, InstallationMember.installation_id == Repository.installation_id
            )
            .where(Repository.id == repository_id, InstallationMember.user_id == user.id)
        )
    ).first()
    if row is None:
        raise HTTPException(404, "Repository not found")
    repository, role = row
    if owner_only and role != "owner":
        raise HTTPException(403, "Only the owner of the installation can change this")
    return repository


def apply_installation_settings(installation: Installation, body: InstallationSettings) -> None:
    if not body.model_fields_set:
        raise HTTPException(422, "Nothing to change")
    if "monthly_cost_cap_usd" in body.model_fields_set:
        installation.monthly_cost_cap_usd = body.monthly_cost_cap_usd


def apply_repository_settings(repository: Repository, body: RepositorySettings) -> None:
    if not body.model_fields_set:
        raise HTTPException(422, "Nothing to change")
    if body.enabled is not None:
        repository.enabled = body.enabled
    settings = dict(repository.settings or {})  # work on a copy, then store it whole
    for name in ("ignore_paths", "min_severity", "custom_instructions"):
        if name in body.model_fields_set:
            value = getattr(body, name)
            if value in (None, "", []):
                settings.pop(name, None)
            else:
                settings[name] = value
    repository.settings = settings


@router.get("/installations")
async def list_installations(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[InstallationOut]:
    rows = await session.execute(
        select(Installation, InstallationMember.role)
        .join(InstallationMember, InstallationMember.installation_id == Installation.id)
        .where(InstallationMember.user_id == user.id)
        .order_by(Installation.account_login)
    )
    return [
        installation_out(
            installation,
            role,
            await tenants.spent_this_month(session, installation.github_installation_id),
        )
        for installation, role in rows.all()
    ]


@router.get("/installations/{installation_id}/repos")
async def list_repositories(
    installation_id: int,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> list[RepositoryOut]:
    installation, _ = await installation_for(session, user, installation_id)
    repositories = await session.scalars(
        select(Repository)
        .where(Repository.installation_id == installation.id)
        .order_by(Repository.full_name)
    )
    return [repository_out(r) for r in repositories]


@router.patch("/installations/{installation_id}/settings")
async def change_installation_settings(
    installation_id: int,
    body: InstallationSettings,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> InstallationOut:
    installation, role = await installation_for(session, user, installation_id, owner_only=True)
    apply_installation_settings(installation, body)
    await session.commit()
    spent = await tenants.spent_this_month(session, installation.github_installation_id)
    return installation_out(installation, role, spent)


@router.patch("/repos/{repository_id}/settings")
async def change_repository_settings(
    repository_id: int,
    body: RepositorySettings,
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> RepositoryOut:
    repository = await repository_for(session, user, repository_id, owner_only=True)
    apply_repository_settings(repository, body)
    await session.commit()
    return repository_out(repository)
