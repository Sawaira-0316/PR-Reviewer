import pytest
from pydantic import ValidationError

from app.core.config import Settings

VALID_URL = "postgresql+asyncpg://user:s3cret-pw@localhost:5432/db"
VALID_SECRET = "fake-webhook-secret-for-tests-only"


@pytest.fixture(autouse=True)
def valid_environment(monkeypatch):
    """Every test starts with good settings, then breaks only the one it is about."""
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", VALID_SECRET)


def test_reads_settings_from_environment():
    settings = Settings()
    assert settings.database_url.get_secret_value() == VALID_URL
    assert settings.github_webhook_secret.get_secret_value() == VALID_SECRET


@pytest.mark.parametrize("name", ["DATABASE_URL", "GITHUB_WEBHOOK_SECRET"])
def test_missing_setting_fails_and_is_named(monkeypatch, name):
    monkeypatch.delenv(name)
    with pytest.raises(ValidationError, match=name.lower()):
        Settings()


@pytest.mark.parametrize("url", ["", "mysql://user:s3cret-pw@localhost/db"])
def test_invalid_database_url_is_rejected_without_leaking_it(monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "postgresql+asyncpg://" in str(error.value)
    assert "s3cret-pw" not in str(error.value)


def test_empty_webhook_secret_is_rejected(monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "")
    with pytest.raises(ValidationError, match="github_webhook_secret"):
        Settings()


def test_short_webhook_secret_is_rejected_without_leaking_it(monkeypatch):
    too_short = VALID_SECRET[:31]  # one character under the limit
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", too_short)
    with pytest.raises(ValidationError, match="github_webhook_secret") as error:
        Settings()
    assert too_short not in str(error.value)


def test_secrets_are_hidden_when_settings_are_printed():
    printed = repr(Settings())
    assert "s3cret-pw" not in printed
    assert VALID_SECRET not in printed
