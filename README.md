# AI PR Reviewer

A GitHub App that reviews pull requests with an LLM. It only comments and suggests; it never edits code.

**Status: Phase 0 (project setup).** It does not review anything yet. The full plan is in
[docs/pr-reviewer-v1-blueprint.md](docs/pr-reviewer-v1-blueprint.md).

## Run it

You need Docker Desktop. Commands are for PowerShell, from the repo root.

1. Create your settings file, then change the password inside it:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Start the API, worker and Postgres:

   ```powershell
   docker compose up --build
   ```

3. Open http://localhost:8000/healthz. You should see `{"status":"ok"}`.

Postgres saves the password the first time it starts. If you change it in `.env` later, run
`docker compose down -v` first. **This deletes the local database.**

## Run the checks

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.12 for you.

```powershell
cd backend
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

## Connect it to GitHub

See [docs/github-app-setup.md](docs/github-app-setup.md).
