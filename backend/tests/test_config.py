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


def test_github_app_is_not_configured_by_default():
    settings = Settings()

    assert settings.github_app_client_id is None
    assert settings.github_private_key_path is None
    assert settings.github_app_configured is False


def test_github_app_settings_are_read_when_both_are_given(monkeypatch):
    monkeypatch.setenv("GITHUB_APP_CLIENT_ID", "Iv23fake")
    monkeypatch.setenv("GITHUB_PRIVATE_KEY_PATH", "/run/secrets/github_app_key")

    settings = Settings()

    assert settings.github_app_client_id == "Iv23fake"
    assert str(settings.github_private_key_path).endswith("github_app_key")
    assert settings.github_app_configured is True


@pytest.mark.parametrize("name", ["GITHUB_APP_CLIENT_ID", "GITHUB_PRIVATE_KEY_PATH"])
def test_one_github_app_setting_without_the_other_is_refused(monkeypatch, name):
    monkeypatch.setenv(name, "something")

    with pytest.raises(ValidationError, match="must be set together"):
        Settings()


def test_empty_github_app_settings_count_as_not_set(monkeypatch):
    # This is what docker compose passes for a setting that is left empty.
    monkeypatch.setenv("GITHUB_APP_CLIENT_ID", "")
    monkeypatch.setenv("GITHUB_PRIVATE_KEY_PATH", "")

    assert Settings().github_app_configured is False


def test_the_review_is_off_until_both_the_github_app_and_an_anthropic_key_are_set(monkeypatch):
    assert Settings().review_configured is False
    assert Settings().anthropic_api_key is None

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-key-for-tests")
    assert Settings().review_configured is False  # still no GitHub App

    monkeypatch.setenv("GITHUB_APP_CLIENT_ID", "Iv23fake")
    monkeypatch.setenv("GITHUB_PRIVATE_KEY_PATH", "/run/secrets/github_app_key")
    assert Settings().review_configured is True


def test_the_anthropic_key_is_hidden_when_settings_are_printed(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-key-for-tests")

    assert "sk-ant-fake-key-for-tests" not in repr(Settings())


def test_an_empty_anthropic_key_counts_as_not_set(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")

    assert Settings().anthropic_api_key is None


def test_review_defaults_use_a_small_model_and_modest_limits():
    settings = Settings()

    assert settings.review_model == "claude-haiku-5-5"
    assert settings.review_max_chunks * settings.review_max_chunk_chars <= 400_000
    assert settings.review_min_severity == "low"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("REVIEW_MAX_CHUNKS", "0"),
        ("REVIEW_MAX_CHUNKS", "500"),
        ("REVIEW_MAX_CHUNK_CHARS", "10"),
        ("REVIEW_MIN_SEVERITY", "urgent"),
    ],
)
def test_review_limits_outside_a_sensible_range_are_refused(monkeypatch, name, value):
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings()
