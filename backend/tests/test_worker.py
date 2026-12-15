import asyncio

from structlog.testing import capture_logs

from app.workers.main import run


async def test_worker_runs_until_told_to_stop():
    stop = asyncio.Event()
    with capture_logs() as logs:
        task = asyncio.create_task(run(stop))
        await asyncio.sleep(0.01)
        assert not task.done()

        stop.set()
        await asyncio.wait_for(task, timeout=1)

    assert [entry["event"] for entry in logs] == ["worker_started", "worker_stopped"]
