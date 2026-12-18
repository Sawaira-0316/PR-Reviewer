import asyncio

from structlog.testing import capture_logs

from app.workers import main as worker


async def test_worker_runs_until_told_to_stop(monkeypatch):
    async def empty_queue(worker_id):
        return None

    async def nothing_to_rescue():
        return None

    # This test is about starting and stopping, so it does not need a database.
    monkeypatch.setattr(worker, "take_next_job", empty_queue)
    monkeypatch.setattr(worker, "rescue_stuck_jobs", nothing_to_rescue)

    stop = asyncio.Event()
    with capture_logs() as logs:
        task = asyncio.create_task(worker.run(stop))
        await asyncio.sleep(0.01)
        assert not task.done()

        stop.set()
        await asyncio.wait_for(task, timeout=1)

    assert [entry["event"] for entry in logs] == ["worker_started", "worker_stopped"]
