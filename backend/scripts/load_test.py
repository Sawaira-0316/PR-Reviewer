"""Measure how many webhooks the API takes in, and how fast the job queue hands out work.

Run it against a THROWAWAY stack, never your normal database: it creates thousands of rows.

  webhooks  signs and sends many pull_request webhooks at a running API and reports the speed
  queue     adds jobs to a database, lets several workers take and finish them, and checks that
            every job was done exactly once

Examples, from backend/:

  uv run python scripts/load_test.py webhooks --url http://127.0.0.1:8011 --secret <the API's secret> --count 2000 --concurrency 50
  uv run python scripts/load_test.py queue --database-url postgresql+asyncpg://user:pw@127.0.0.1:5544/db --jobs 2000 --workers 8
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import sys
import time
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402

from app.evals.stats import percentile  # noqa: E402


def signed_headers(secret: str, body: bytes, delivery_id: str) -> dict[str, str]:
    signature = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": signature,
        "X-GitHub-Event": "pull_request",
        "X-GitHub-Delivery": delivery_id,
        "Content-Type": "application/json",
    }


def make_body(n: int, run_id: str) -> bytes:
    """A pull request event. The number and run id make every body different (a repeated body
    would count as a replay and be refused, which is correct but not what is measured here)."""
    return json.dumps(
        {
            "action": "opened",
            "number": n,
            "installation": {"id": 4242},
            "repository": {
                "id": 555,
                "full_name": "load/test",
                "owner": {"login": "load", "type": "User"},
            },
            "pull_request": {"number": n, "head": {"sha": f"{n:040x}"}},
            "run": run_id,
        }
    ).encode()


def summarize_latencies(name: str, values: list[float]) -> str:
    def ms(v: float | None) -> str:
        return "n/a" if v is None else f"{v * 1000:.1f} ms"

    return (
        f"{name}: n={len(values)}  p50={ms(percentile(values, 50))}  "
        f"p95={ms(percentile(values, 95))}  p99={ms(percentile(values, 99))}  "
        f"max={ms(max(values) if values else None)}"
    )


async def webhooks(args: argparse.Namespace) -> int:
    run_id = f"{time.time_ns()}"
    gate = asyncio.Semaphore(args.concurrency)
    statuses: Counter[str] = Counter()
    latencies: list[float] = []

    async with httpx.AsyncClient(
        base_url=args.url,
        timeout=30,
        limits=httpx.Limits(
            max_connections=args.concurrency, max_keepalive_connections=args.concurrency
        ),
    ) as http:

        async def send(n: int) -> None:
            body = make_body(n, run_id)
            headers = signed_headers(args.secret, body, f"load-{run_id}-{n}")
            async with gate:
                start = time.perf_counter()
                try:
                    response = await http.post("/webhooks/github", content=body, headers=headers)
                    statuses[
                        f"{response.status_code} {response.json().get('status', '')}".strip()
                    ] += 1
                except (httpx.HTTPError, ValueError) as error:
                    statuses[f"error {error.__class__.__name__}"] += 1
                latencies.append(time.perf_counter() - start)

        started = time.perf_counter()
        await asyncio.gather(*(send(n) for n in range(1, args.count + 1)))
        elapsed = time.perf_counter() - started

        # The same message twice, at the same moment: exactly one may be accepted.
        dup_body = make_body(10_000_000, run_id)
        dup_headers = signed_headers(args.secret, dup_body, f"dup-{run_id}")
        dups = await asyncio.gather(
            *(
                http.post("/webhooks/github", content=dup_body, headers=dup_headers)
                for _ in range(20)
            )
        )
        accepted = sum(1 for r in dups if r.json().get("status") == "queued")
        forged = await http.post(
            "/webhooks/github",
            content=dup_body,
            headers={**dup_headers, "X-Hub-Signature-256": "sha256=" + "0" * 64},
        )

    print(f"Sent {args.count} signed webhooks with {args.concurrency} at a time in {elapsed:.2f} s")
    print(f"Throughput: {args.count / elapsed:.1f} requests per second")
    print(summarize_latencies("Latency", latencies))
    print("Answers:", dict(statuses))
    print(f"20 copies of one message sent at once: {accepted} accepted (must be 1)")
    print(f"Forged signature: HTTP {forged.status_code} (must be 401)")
    ok = set(statuses) == {"200 queued"} and accepted == 1 and forged.status_code == 401
    print("RESULT:", "ok" if ok else "PROBLEM")
    return 0 if ok else 1


async def queue(args: argparse.Namespace) -> int:
    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from app.db.models import Job
    from app.queue.jobs import claim_next, complete, enqueue

    engine = create_async_engine(
        args.database_url, pool_size=args.workers + 2, hide_parameters=True
    )
    async with AsyncSession(engine) as session:
        before = await session.scalar(select(func.count()).select_from(Job)) or 0
        waiting = await session.scalar(
            select(func.count()).select_from(Job).where(Job.status.in_(["queued", "running"]))
        )
        if waiting:
            print(
                f"The queue has {waiting} waiting jobs. Their work would be counted as part of "
                "this test. Use an empty throwaway database."
            )
            await engine.dispose()
            return 2
        started = time.perf_counter()
        for n in range(args.jobs):
            await enqueue(session, "load", {"n": n})
        await session.commit()
        enqueue_seconds = time.perf_counter() - started

    claims: Counter[int] = Counter()
    claim_latency: list[float] = []

    async def worker(worker_id: int) -> None:
        while True:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                t0 = time.perf_counter()
                job = await claim_next(session, f"load-{worker_id}")
                await session.commit()
                claim_latency.append(time.perf_counter() - t0)
                if job is None:
                    return
                claims[job.id] += 1
                await asyncio.sleep(args.work_ms / 1000)  # pretend to work
                await complete(session, job)
                await session.commit()

    started = time.perf_counter()
    await asyncio.gather(*(worker(i) for i in range(args.workers)))
    elapsed = time.perf_counter() - started

    async with AsyncSession(engine) as session:
        statuses = dict(
            (await session.execute(select(Job.status, func.count()).group_by(Job.status))).all()
        )
    await engine.dispose()

    twice = [job_id for job_id, times in claims.items() if times > 1]
    print(
        f"Added {args.jobs} jobs in {elapsed_text(enqueue_seconds)} ({args.jobs / enqueue_seconds:.0f} per second, one commit)"
    )
    print(
        f"{args.workers} workers took and finished them in {elapsed_text(elapsed)} ({args.jobs / elapsed:.0f} jobs per second, {args.work_ms} ms of pretend work each)"
    )
    print(summarize_latencies("Claim latency", claim_latency))
    print(f"Jobs in the table before the test: {before}. Statuses now: {statuses}")
    print(
        f"Jobs claimed more than once: {len(twice)} (must be 0). Jobs claimed: {len(claims)} (must be {args.jobs})"
    )
    ok = not twice and len(claims) == args.jobs and statuses.get("done", 0) >= args.jobs
    print("RESULT:", "ok" if ok else "PROBLEM")
    return 0 if ok else 1


def elapsed_text(seconds: float) -> str:
    return f"{seconds:.2f} s"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    sub = parser.add_subparsers(dest="mode", required=True)
    w = sub.add_parser("webhooks")
    w.add_argument("--url", required=True)
    w.add_argument("--secret", required=True)
    w.add_argument("--count", type=int, default=1000)
    w.add_argument("--concurrency", type=int, default=50)
    q = sub.add_parser("queue")
    q.add_argument("--database-url", required=True)
    q.add_argument("--jobs", type=int, default=1000)
    q.add_argument("--workers", type=int, default=8)
    q.add_argument("--work-ms", type=int, default=10)
    args = parser.parse_args()
    return asyncio.run(webhooks(args) if args.mode == "webhooks" else queue(args))


if __name__ == "__main__":
    raise SystemExit(main())
