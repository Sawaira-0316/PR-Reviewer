import pytest
from pydantic import ValidationError

from app.core.config import Settings

VALID_URL = "postgresql+asyncpg://user:s3cret-pw@localhost:5432/db"


def test_reads_database_url_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    assert Settings().database_url.get_secret_value() == VALID_URL


def test_missing_database_url_fails_and_names_the_setting(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="database_url"):
        Settings()


@pytest.mark.parametrize("url", ["", "mysql://user:s3cret-pw@localhost/db"])
def test_invalid_database_url_is_rejected_without_leaking_it(monkeypatch, url):
    monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(ValidationError) as error:
        Settings()
    assert "postgresql+asyncpg://" in str(error.value)
    assert "s3cret-pw" not in str(error.value)


def test_password_is_hidden_when_settings_are_printed(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    assert "s3cret-pw" not in repr(Settings())
