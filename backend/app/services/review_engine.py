"""The review itself: read the pull request, ask the model, check its answer, post one review.

Two ideas keep this safe to retry, because the queue WILL run a job twice sometimes (a worker can
crash at any moment):

* Two stages. Stage 1 asks the model and saves the findings (`analyzed_at`). Stage 2 posts to
  GitHub and saves GitHub's review id (`github_review_id`). A retry skips every stage that is
  already finished, so the model is not paid twice and GitHub does not get a second review.
* A hidden marker in the review's text. If the worker crashes after GitHub accepted the review but
  before we saved its id, the retry looks at the pull request's reviews, finds our marker and
  takes that review's id instead of posting again. (This closes open decision 2 in the blueprint.)
"""

import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Finding, Review
from app.llm.base import SEVERITY_ORDER, FoundProblem, LlmRefused, ReviewProvider
from app.services.cost import compute_cost
from app.services.diff_utils import DiffFile, Skipped, make_plan
from app.services.github_client import GitHubClient, GitHubRejected, ReviewComment
from app.services.github_events import PullRequestRef
from app.services.tenants import TenantContext

log = structlog.get_logger()

# A review that says "running" for longer than this is assumed to belong to a crashed worker.
RUNNING_LEASE = timedelta(minutes=10)
MAX_REVIEW_BODY = 60_000  # GitHub's limit is 65,536 characters
MAX_SUMMARY = 2000


class ReviewBusy(Exception):
    """Another worker is reviewing this pull request right now. The queue will try again later."""


@dataclass(frozen=True)
class EngineLimits:
    max_chunk_chars: int = 48_000  # about 12,000 tokens per model call
    max_chunks: int = 4  # so at most about 48,000 input tokens per pull request
    max_findings: int = 15
    min_severity: str = "low"
    ignore: tuple[str, ...] = ()


def marker_for(review: Review) -> str:
    return f"<!-- pr-reviewer:review={review.id}:run={review.run} -->"


def neutralize(text: str) -> str:
    """Make text that came from the model safe to post.

    The model read a stranger's code, so its words may carry something sneaky: an @mention that
    pings people, or an HTML comment that looks like our own marker.
    """
    text = text.replace("<!--", "&lt;!--")
    return re.sub(r"@(?=[A-Za-z0-9_-])", "@\u200b", text)


async def review_pull_request(
    session: AsyncSession,
    github: GitHubClient,
    provider: ReviewProvider,
    pull_request: PullRequestRef,
    *,
    event_id: int | None = None,
    limits: EngineLimits = EngineLimits(),  # noqa: B008  (frozen, so sharing it is safe)
    tenant: TenantContext | None = None,
) -> Review:
    """Review one commit of one pull request. Safe to call again after a crash.

    `tenant` carries the repository's own settings and the installation's cost limit. Without it
    (the tests of the engine itself) the review runs with the global limits only.
    """
    review = await _claim(session, pull_request, event_id, tenant)
    if review is None:
        existing = await _find(session, pull_request)
        log.info("review_already_done", review_id=existing.id, status=existing.status)
        return existing

    review_id = review.id  # a rollback below makes the object forget its values
    try:
        if tenant is not None and review.analyzed_at is None and tenant.skip_reason:
            # Nothing is sent to GitHub or to the model. A rerun after the owner changes the
            # setting reviews it for real.
            review.status = "skipped"
            review.error = tenant.skip_reason
            review.analyzed_at = None
            log.info("review_skipped_by_settings", review_id=review.id, reason=tenant.skip_reason)
        elif review.analyzed_at is None:
            await _analyze(session, github, provider, pull_request, review, limits, tenant)
        if review.status != "skipped":
            await _post(session, github, pull_request, review)
            review.status = "done"
        review.finished_at = datetime.now(UTC)
        await session.commit()
    except Exception as error:
        await session.rollback()
        await session.execute(
            update(Review)
            .where(Review.id == review_id, Review.status == "running")
            .values(status="failed", error=f"{type(error).__name__}: {error}"[:500])
        )
        await session.commit()
        raise
    return review


async def _find(session: AsyncSession, pull_request: PullRequestRef) -> Review:
    return await session.scalar(
        select(Review).where(
            Review.repo == pull_request.repo,
            Review.pr_number == pull_request.number,
            Review.head_sha == pull_request.head_sha,
        )
    )  # type: ignore[return-value]


async def _claim(
    session: AsyncSession,
    pull_request: PullRequestRef,
    event_id: int | None,
    tenant: TenantContext | None = None,
) -> Review | None:
    """Take the right to work on this review, or None if it is already finished.

    One UPDATE both checks and takes it, so two workers cannot both win.
    Raises ReviewBusy when someone else is working on it.
    """
    await session.execute(
        insert(Review)
        .values(
            repo=pull_request.repo,
            installation_id=pull_request.installation_id,
            pr_number=pull_request.number,
            head_sha=pull_request.head_sha,
            event_id=event_id,
            repository_id=tenant.repository_id if tenant else None,
        )
        .on_conflict_do_nothing(index_elements=["repo", "pr_number", "head_sha"])
    )
    now = datetime.now(UTC)
    taken = await session.scalar(
        update(Review)
        .where(
            Review.repo == pull_request.repo,
            Review.pr_number == pull_request.number,
            Review.head_sha == pull_request.head_sha,
            (Review.status.in_(["queued", "failed"]))
            | ((Review.status == "running") & (Review.started_at < now - RUNNING_LEASE)),
        )
        .values(status="running", started_at=now, error=None)
        .returning(Review)
    )
    await session.commit()
    if taken is not None:
        return taken
    current = await _find(session, pull_request)
    if current.status == "running":
        raise ReviewBusy(f"review {current.id} is being worked on by another worker")
    return None  # done or skipped


async def _analyze(
    session: AsyncSession,
    github: GitHubClient,
    provider: ReviewProvider,
    pull_request: PullRequestRef,
    review: Review,
    limits: EngineLimits,
    tenant: TenantContext | None = None,
) -> None:
    """Stage 1: ask the model and save what it found."""
    instructions = ""
    if tenant is not None:
        limits = replace(
            limits,
            ignore=(*limits.ignore, *tenant.ignore_paths),
            min_severity=tenant.min_severity or limits.min_severity,
        )
        instructions = tenant.custom_instructions
    files = await github.list_pull_request_files(
        pull_request.installation_id, pull_request.repo, pull_request.number
    )
    plan = make_plan(
        files,
        max_chunk_chars=limits.max_chunk_chars,
        max_chunks=limits.max_chunks,
        ignore=list(limits.ignore),
    )
    notes = _describe_skipped(plan.skipped)

    tokens_in = tokens_out = 0
    model: str | None = None
    summaries: list[str] = []
    problems: list[tuple[FoundProblem, bool]] = []  # (problem, can be an inline comment)
    declined = 0

    for chunk in plan.chunks:
        try:
            result = await provider.review(chunk, instructions)
        except LlmRefused:
            declined += 1
            continue
        tokens_in += result.input_tokens
        tokens_out += result.output_tokens
        model = result.model
        if result.output.summary.strip():
            summaries.append(result.output.summary.strip())
        problems += check_findings(result.output.findings, chunk)

    # Added to what earlier runs of the same commit already cost (a re-run).
    run_cost = compute_cost(model, tokens_in, tokens_out) if model else None
    review.tokens_in += tokens_in
    review.tokens_out += tokens_out
    review.model = model or review.model
    if run_cost is not None:
        review.cost_usd = (review.cost_usd or 0) + run_cost
    review.notes = notes or None

    if not plan.chunks or declined == len(plan.chunks):
        review.status = "skipped"
        review.error = (
            "the model declined to review this change"
            if plan.chunks
            else "nothing to review: every changed file was skipped"
        )
        review.analyzed_at = datetime.now(UTC)
        await session.commit()
        return

    kept = choose_findings(problems, limits)
    review.summary = neutralize(" ".join(summaries))[:MAX_SUMMARY] or None
    for problem, inline in kept:
        session.add(
            Finding(
                review_id=review.id,
                file_path=problem.file_path,
                line=problem.line,
                severity=problem.severity,
                category=problem.category,
                message=neutralize(problem.message),
                suggestion=neutralize(problem.suggestion) or None,
                inline=inline,
            )
        )
    review.analyzed_at = datetime.now(UTC)
    await session.commit()  # the findings are safe now, even if posting fails
    log.info(
        "review_analyzed",
        review_id=review.id,
        findings=len(kept),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=str(review.cost_usd) if review.cost_usd is not None else None,
    )


def check_findings(
    findings: list[FoundProblem], chunk: list[DiffFile]
) -> list[tuple[FoundProblem, bool]]:
    """Keep only findings about files the model was really shown.

    A finding about a file that is not in this chunk is invented, so it is dropped. A finding on a
    line that is not part of the diff is kept but cannot be an inline comment.
    """
    by_path = {file.filename: file for file in chunk}
    checked = []
    for finding in findings:
        file = by_path.get(finding.file_path)
        if file is None:
            log.warning("finding_dropped", reason="file not in this review", path=finding.file_path)
            continue
        checked.append((finding, finding.line in file.commentable_lines))
    return checked


def choose_findings(
    problems: list[tuple[FoundProblem, bool]], limits: EngineLimits
) -> list[tuple[FoundProblem, bool]]:
    """Remove repeats and weak findings, put the most important first, and apply the cap."""
    floor = SEVERITY_ORDER[limits.min_severity]
    seen: set[tuple[str, int, str]] = set()
    unique = []
    for problem, inline in problems:
        key = (problem.file_path, problem.line, problem.category)
        if key in seen or SEVERITY_ORDER[problem.severity] < floor:
            continue
        seen.add(key)
        unique.append((problem, inline))
    unique.sort(
        key=lambda item: (-SEVERITY_ORDER[item[0].severity], item[0].file_path, item[0].line)
    )
    return unique[: limits.max_findings]


def _describe_skipped(skipped: list[Skipped]) -> str:
    return "\n".join(f"{item.filename}: {item.reason}" for item in skipped[:50])


async def _post(
    session: AsyncSession, github: GitHubClient, pull_request: PullRequestRef, review: Review
) -> None:
    """Stage 2: put one review on the pull request, unless it is already there."""
    if review.github_review_id is not None:
        return

    marker = marker_for(review)
    existing = await github.list_reviews(
        pull_request.installation_id, pull_request.repo, pull_request.number
    )
    for item in existing:
        if item.author_type == "Bot" and marker in item.body:
            review.github_review_id = item.id
            await session.commit()
            log.info("review_already_on_github", review_id=review.id, github_review_id=item.id)
            return

    findings = list(
        await session.scalars(
            select(Finding).where(Finding.review_id == review.id).order_by(Finding.id)
        )
    )
    # Try with inline comments. If GitHub refuses one of them, put everything in the text instead.
    for as_inline in (True, False):
        inline_findings = [f for f in findings if f.inline] if as_inline else []
        body = _body(review, findings, inline_findings, marker)
        comments = [
            ReviewComment(path=f.file_path, line=f.line, body=_comment_text(f))
            for f in inline_findings
        ]
        try:
            github_id = await github.create_review(
                pull_request.installation_id,
                pull_request.repo,
                pull_request.number,
                commit_sha=pull_request.head_sha,
                body=body,
                comments=comments,
            )
        except GitHubRejected:
            if not as_inline or not comments:
                raise
            log.warning("inline_comments_refused", review_id=review.id)
            continue
        break

    review.github_review_id = github_id
    now = datetime.now(UTC)
    for finding in inline_findings:
        finding.posted_at = now
    await session.commit()  # straight away: this id is what stops a second post after a crash
    log.info("review_posted", review_id=review.id, github_review_id=github_id, inline=len(comments))


def _comment_text(finding: Finding) -> str:
    text = f"**{finding.severity} · {finding.category}**\n\n{finding.message}"
    if finding.suggestion:
        text += f"\n\n**Suggestion:** {finding.suggestion}"
    return text


def _body(
    review: Review, findings: list[Finding], inline_findings: list[Finding], marker: str
) -> str:
    inline_ids = {f.id for f in inline_findings}
    counts = {s: sum(1 for f in findings if f.severity == s) for s in ("high", "medium", "low")}
    lines = ["## Automated review", ""]
    if review.summary:
        lines += [review.summary, ""]
    if findings:
        lines.append(
            f"**{len(findings)} finding(s):** {counts['high']} high, "
            f"{counts['medium']} medium, {counts['low']} low."
        )
    else:
        lines.append("No problems found in the changes I looked at.")
    outside = [f for f in findings if f.id not in inline_ids]
    if outside:
        lines += ["", "Findings that are not attached to a line:"]
        for f in outside:
            lines.append(f"- `{f.file_path}:{f.line}` **{f.severity} · {f.category}**: {f.message}")
            if f.suggestion:
                lines.append(f"  - Suggestion: {f.suggestion}")
    if review.notes:
        skipped = review.notes.splitlines()
        lines += ["", f"<details><summary>{len(skipped)} file(s) not reviewed</summary>", ""]
        lines += [f"- {neutralize(line)}" for line in skipped]
        lines += ["", "</details>"]
    lines += [
        "",
        "<sub>Automated suggestions only. I never change code, approve or merge. "
        "I can be wrong: please check before acting.</sub>",
    ]
    # Cut the text, never the marker: the marker is what finds this review again after a crash.
    text = "\n".join(lines)[: MAX_REVIEW_BODY - len(marker) - 1]
    return f"{text}\n{marker}"
