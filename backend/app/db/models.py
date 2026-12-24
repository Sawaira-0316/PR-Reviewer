"""Database tables."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    # Predictable names for rules and indexes, so later migrations can find and change them.
    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        }
    )
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
    }


class WebhookEvent(Base):
    """One message received from GitHub."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        CheckConstraint("status IN ('received', 'ignored', 'processed', 'failed')", name="status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # GitHub's tracking number. Unique, so the same delivery can never be stored twice.
    delivery_id: Mapped[str] = mapped_column(unique=True)
    # SHA-256 of the raw body. GitHub's signature covers the body but not the delivery id,
    # so a copied message with a new delivery id would pass. The same body twice is a replay.
    # Empty only for rows saved before this column existed.
    body_hash: Mapped[str | None] = mapped_column(unique=True)
    event_type: Mapped[str]
    action: Mapped[str | None]
    installation_id: Mapped[int | None] = mapped_column(BigInteger)
    payload: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(server_default="received")
    error: Mapped[str | None]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime | None]


class Job(Base):
    """One piece of work waiting for the worker."""

    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed', 'dead')", name="status"),
        # The worker keeps asking "which queued job is due next?". This makes the answer fast.
        Index("ix_jobs_status_run_at", "status", "run_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    type: Mapped[str]
    payload: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(server_default="queued")
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(server_default=text("5"))
    run_at: Mapped[datetime] = mapped_column(server_default=func.now())
    locked_at: Mapped[datetime | None]
    locked_by: Mapped[str | None]
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Review(Base):
    """One review of one version (commit) of one pull request.

    The unique rule means a redelivered webhook, or two jobs for the same commit, can never lead
    to two reviews. A re-run of the same commit reuses this row and raises `run` (open decision 1).
    """

    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("repo", "pr_number", "head_sha", name="uq_reviews_pull_request_commit"),
        CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed', 'skipped')", name="status"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Phase 5 replaces these with a link to a repositories table; until then the name is enough.
    repo: Mapped[str]
    installation_id: Mapped[int] = mapped_column(BigInteger)
    pr_number: Mapped[int]
    head_sha: Mapped[str]
    run: Mapped[int] = mapped_column(server_default=text("1"))
    status: Mapped[str] = mapped_column(server_default="queued")
    event_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("webhook_events.id", ondelete="SET NULL")
    )
    summary: Mapped[str | None]  # the model's overall impression
    notes: Mapped[str | None]  # for example which files were skipped, and why
    error: Mapped[str | None]
    model: Mapped[str | None]
    tokens_in: Mapped[int] = mapped_column(server_default=text("0"))
    tokens_out: Mapped[int] = mapped_column(server_default=text("0"))
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))  # None: price unknown
    # Set when the model's findings are saved. A retry after that does not ask the model again.
    analyzed_at: Mapped[datetime | None]
    # Set right after GitHub accepts the review. It stops a retry from posting a second one.
    github_review_id: Mapped[int | None] = mapped_column(BigInteger)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Changes every time the row changes. The live stream (SSE) uses it to find what is new.
    # clock_timestamp(), not now(): now() is the start of the transaction, which can be older than
    # a change that another reader has already seen.
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.clock_timestamp(), onupdate=func.clock_timestamp()
    )
    # The repository this review belongs to. Empty for reviews made before Phase 5.
    repository_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("repositories.id", ondelete="SET NULL"), index=True
    )


class Finding(Base):
    """One problem the model found in a pull request."""

    __tablename__ = "findings"
    __table_args__ = (
        CheckConstraint("severity IN ('high', 'medium', 'low')", name="severity"),
        CheckConstraint(
            "category IN ('bug', 'security', 'performance', 'maintainability', 'testing')",
            name="category",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    review_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("reviews.id", ondelete="CASCADE"), index=True
    )
    file_path: Mapped[str]
    line: Mapped[int]
    severity: Mapped[str]
    category: Mapped[str]
    message: Mapped[str]
    suggestion: Mapped[str | None]
    # True when the line is part of the diff, so the finding can be an inline comment. When it is
    # false the finding appears only in the review's text.
    inline: Mapped[bool] = mapped_column(server_default=text("true"))
    # Set when GitHub accepted the finding as an inline comment.
    posted_at: Mapped[datetime | None]


class User(Base):
    """A person who logged in with GitHub."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    github_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    login: Mapped[str]
    avatar_url: Mapped[str | None]
    # The operator of this service (set from ADMIN_GITHUB_LOGINS at login). It is not a role
    # inside an installation: tenants never become admins by being owners (open decision 4).
    is_admin: Mapped[bool] = mapped_column(server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class UserSession(Base):
    """A login. The browser holds a random token; only its hash is stored here."""

    __tablename__ = "sessions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token_hash: Mapped[str] = mapped_column(unique=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]


class Installation(Base):
    """A GitHub account (person or organisation) that installed the App. This is the tenant."""

    __tablename__ = "installations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    github_installation_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    account_login: Mapped[str]
    account_type: Mapped[str]  # "User" or "Organization"
    # Reviews stop for the rest of the month when this much has been spent. Empty: no limit.
    monthly_cost_cap_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    suspended_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class InstallationMember(Base):
    """Who may see an installation. Every tenant query is scoped through this table."""

    __tablename__ = "installation_members"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "installation_id", name="pk_installation_members"),
        CheckConstraint("role IN ('owner', 'member')", name="role"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    installation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("installations.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str]


class Repository(Base):
    __tablename__ = "repositories"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    installation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("installations.id", ondelete="CASCADE"), index=True
    )
    github_repo_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    full_name: Mapped[str]
    enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    # ignore_paths (list of strings), min_severity ("low"|"medium"|"high"), custom_instructions
    settings: Mapped[dict[str, Any]] = mapped_column(server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Feedback(Base):
    """A thumbs up (+1) or down (-1) on a finding. One vote per person and finding."""

    __tablename__ = "feedback"
    __table_args__ = (
        UniqueConstraint("finding_id", "user_id", name="uq_feedback_finding_user"),
        CheckConstraint("vote IN (1, -1)", name="vote"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    finding_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("findings.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    vote: Mapped[int] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
