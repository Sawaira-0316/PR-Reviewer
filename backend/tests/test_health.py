import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import get_settings
from app.main import app


@pytest.fixture(autouse=True)
def fresh_valid_settings(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "fake-webhook-secret-for-tests-only")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_healthz_returns_ok():
    with TestClient(app) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_api_refuses_to_start_without_webhook_secret(monkeypatch):
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET")
    with pytest.raises(ValidationError, match="github_webhook_secret"), TestClient(app):
        pass
