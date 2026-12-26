"""Tests for the command line scripts: run_eval.py and the helpers of load_test.py."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from app.core.security import verify_signature
from app.evals.cases import load_cases
from app.services.github_events import pull_request_from_payload

BACKEND = Path(__file__).resolve().parents[1]
CASES = BACKEND.parent / "eval" / "cases"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, BACKEND / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- run_eval.py ---------------------------------------------------------------------------


def perfect_recording(tmp_path, *, miss_everything=False) -> Path:
    cases = {}
    for case in load_cases(CASES):
        found = (
            []
            if miss_everything
            else [
                {
                    "file_path": b.file_path,
                    "line": b.line,
                    "category": b.category,
                    "severity": "high",
                }
                for b in case.bugs
            ]
        )
        cases[case.id] = {
            "found": found,
            "tokens_in": 1000,
            "tokens_out": 100,
            "seconds": [1.0],
            "refused": 0,
            "error": None,
        }
    path = tmp_path / "recording.json"
    path.write_text(json.dumps({"version": 1, "model": "claude-haiku-5-5", "cases": cases}))
    return path


def run_eval(*args):
    return subprocess.run(  # noqa: S603  (our own script, arguments from this file)
        [sys.executable, "scripts/run_eval.py", *args],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_a_perfect_recording_scores_perfectly_and_exits_cleanly(tmp_path):
    result = run_eval("--provider", "replay", "--recorded", str(perfect_recording(tmp_path)))

    assert result.returncode == 0, result.stderr
    assert "| Precision (of what it said, how much was right) | 100.0% |" in result.stdout
    assert "| Recall (of what was wrong, how much it found) | 100.0% |" in result.stdout
    assert "| Clean changes that got a false alarm | 0.0% |" in result.stdout


def test_the_report_can_be_saved(tmp_path):
    report = tmp_path / "out" / "report.md"

    run_eval(
        "--provider",
        "replay",
        "--recorded",
        str(perfect_recording(tmp_path)),
        "--report",
        str(report),
    )

    assert report.read_text().startswith("# Eval results: claude-haiku-5-5")


def test_thresholds_that_are_met_exit_zero(tmp_path):
    thresholds = tmp_path / "t.json"
    thresholds.write_text(json.dumps({"min_precision": 0.9, "min_recall": 0.9}))

    result = run_eval(
        "--provider",
        "replay",
        "--recorded",
        str(perfect_recording(tmp_path)),
        "--thresholds",
        str(thresholds),
    )

    assert result.returncode == 0 and "FAIL" not in result.stderr


def test_results_below_the_minimums_exit_one_and_say_why(tmp_path):
    thresholds = tmp_path / "t.json"
    thresholds.write_text(json.dumps({"min_recall": 0.5}))
    recording = perfect_recording(tmp_path, miss_everything=True)

    result = run_eval(
        "--provider", "replay", "--recorded", str(recording), "--thresholds", str(thresholds)
    )

    assert result.returncode == 1
    assert "FAIL: recall is 0.000, below the minimum 0.5" in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ["--provider", "replay"],  # nothing to replay
        ["--provider", "replay", "--recorded", "does-not-exist.json"],
    ],
)
def test_a_missing_or_unreadable_recording_exits_two(args):
    result = run_eval(*args)

    assert result.returncode == 2 and result.stderr


def test_a_recording_of_other_cases_is_refused(tmp_path):
    recording = tmp_path / "old.json"
    recording.write_text(json.dumps({"version": 1, "model": "m", "cases": {"gone": {}}}))

    result = run_eval("--provider", "replay", "--recorded", str(recording))

    assert result.returncode == 2 and "does not match the cases" in result.stderr


def test_a_broken_case_folder_exits_two(tmp_path):
    (tmp_path / "bad").mkdir()

    result = run_eval("--provider", "replay", "--recorded", "x.json", "--cases", str(tmp_path))

    assert result.returncode == 2 and "bad case" in result.stderr


def test_the_api_key_comes_from_the_environment_first_then_the_env_file(tmp_path, monkeypatch):
    script = load_script("run_eval")
    monkeypatch.setattr(script, "BACKEND", tmp_path / "backend")
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=from-file\n")

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert script.api_key() == "from-file"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert script.api_key() == "from-env"
    (tmp_path / ".env").write_text("OTHER=1\n")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert script.api_key() is None


def test_the_cost_estimate_counts_one_call_per_chunk_and_prices_the_model():
    script = load_script("run_eval")
    cases = load_cases(CASES)

    calls, tokens_in, cost = script.estimate(cases, script.EngineLimits(), "claude-haiku-5-5")
    _, _, unknown = script.estimate(cases, script.EngineLimits(), "mystery-1")

    assert calls == len(cases)  # every case fits in one chunk
    assert tokens_in > 0 and cost is not None and 0 < cost < 1
    assert unknown is None


# --- load_test.py --------------------------------------------------------------------------


def test_the_load_test_signs_webhooks_the_way_the_api_checks_them():
    script = load_script("load_test")
    body = script.make_body(7, "run-1")

    headers = script.signed_headers("the-secret", body, "delivery-7")

    assert verify_signature("the-secret", body, headers["X-Hub-Signature-256"])
    assert not verify_signature("another-secret", body, headers["X-Hub-Signature-256"])
    assert (
        headers["X-GitHub-Delivery"] == "delivery-7" and headers["X-GitHub-Event"] == "pull_request"
    )


def test_every_load_test_body_is_different_and_looks_like_a_real_pull_request_event():
    script = load_script("load_test")
    bodies = {script.make_body(n, "run-1") for n in range(50)} | {script.make_body(1, "run-2")}

    assert len(bodies) == 51
    ref = pull_request_from_payload(json.loads(script.make_body(7, "run-1")))
    assert (ref.repo, ref.number, ref.installation_id) == ("load/test", 7, 4242)


def test_latencies_are_summarised_in_milliseconds():
    script = load_script("load_test")

    text = script.summarize_latencies("Latency", [0.001 * n for n in range(1, 101)])

    assert text == "Latency: n=100  p50=50.0 ms  p95=95.0 ms  p99=99.0 ms  max=100.0 ms"
    assert "n/a" in script.summarize_latencies("Latency", [])


async def test_the_webhook_load_test_checks_duplicates_and_forged_signatures(monkeypatch, capsys):
    script = load_script("load_test")
    seen = set()

    def api(request: httpx.Request) -> httpx.Response:
        secret = "s3cret"
        signature = request.headers["X-Hub-Signature-256"]
        if not verify_signature(secret, request.content, signature):
            return httpx.Response(401, json={"detail": "Invalid signature"})
        delivery = request.headers["X-GitHub-Delivery"]
        if delivery in seen:
            return httpx.Response(200, json={"status": "duplicate"})
        seen.add(delivery)
        return httpx.Response(200, json={"status": "queued"})

    real = httpx.AsyncClient
    monkeypatch.setattr(
        script.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(api), **kw)
    )
    args = type("A", (), {"url": "http://api", "secret": "s3cret", "count": 30, "concurrency": 5})()

    code = await script.webhooks(args)

    out = capsys.readouterr().out
    assert code == 0 and "RESULT: ok" in out
    assert "20 copies of one message sent at once: 1 accepted (must be 1)" in out
    assert "Forged signature: HTTP 401" in out
    assert "{'200 queued': 30}" in out


async def test_the_webhook_load_test_reports_a_problem_when_the_server_misbehaves(
    monkeypatch, capsys
):
    script = load_script("load_test")
    real = httpx.AsyncClient
    broken = httpx.MockTransport(lambda r: httpx.Response(500, json={"detail": "boom"}))
    monkeypatch.setattr(script.httpx, "AsyncClient", lambda **kw: real(transport=broken, **kw))
    args = type("A", (), {"url": "http://api", "secret": "s", "count": 5, "concurrency": 2})()

    code = await script.webhooks(args)

    assert code == 1 and "RESULT: PROBLEM" in capsys.readouterr().out


def run_webhook_load_test(script, monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(
        script.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    args = type("A", (), {"url": "http://api", "secret": "s3cret", "count": 12, "concurrency": 4})()
    return script.webhooks(args)


async def test_the_webhook_load_test_catches_a_server_that_accepts_a_message_twice(
    monkeypatch, capsys
):
    script = load_script("load_test")

    def api(request):
        if not verify_signature("s3cret", request.content, request.headers["X-Hub-Signature-256"]):
            return httpx.Response(401, json={"detail": "Invalid signature"})
        return httpx.Response(200, json={"status": "queued"})  # never notices a repeat

    code = await run_webhook_load_test(script, monkeypatch, api)

    assert code == 1
    assert (
        "20 copies of one message sent at once: 20 accepted (must be 1)" in capsys.readouterr().out
    )


async def test_the_webhook_load_test_catches_a_server_that_accepts_a_forged_signature(
    monkeypatch, capsys
):
    script = load_script("load_test")
    seen = set()

    def api(request):
        delivery = request.headers["X-GitHub-Delivery"]
        status = "duplicate" if delivery in seen else "queued"
        seen.add(delivery)
        return httpx.Response(200, json={"status": status})  # never checks signatures

    code = await run_webhook_load_test(script, monkeypatch, api)

    assert code == 1
    assert "Forged signature: HTTP 200 (must be 401)" in capsys.readouterr().out


async def test_the_webhook_load_test_catches_requests_that_were_not_queued(monkeypatch, capsys):
    script = load_script("load_test")
    seen = set()

    def api(request):
        if not verify_signature("s3cret", request.content, request.headers["X-Hub-Signature-256"]):
            return httpx.Response(401, json={"detail": "Invalid signature"})
        delivery = request.headers["X-GitHub-Delivery"]
        if delivery in seen:
            return httpx.Response(200, json={"status": "duplicate"})
        seen.add(delivery)
        # Every webhook is answered "ignored": nothing is queued for review.
        return httpx.Response(
            200, json={"status": "queued" if delivery.startswith("dup-") else "ignored"}
        )

    code = await run_webhook_load_test(script, monkeypatch, api)

    assert code == 1
    assert "200 ignored" in capsys.readouterr().out
