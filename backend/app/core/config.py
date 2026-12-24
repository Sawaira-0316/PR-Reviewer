"""Application settings, read from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # hide_input_in_errors: a validation error must not print a password into the logs.
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    # SecretStr prints as ********** so the password cannot be logged by accident.
    database_url: SecretStr

    # Required and long: with an empty or short secret, anyone could forge a webhook signature.
    github_webhook_secret: SecretStr = Field(min_length=32)

    # The GitHub App the bot acts as. Optional, so the API and the tests run without it, but
    # setting one of the two without the other is a mistake and stops the app at startup.
    github_app_client_id: str | None = None
    github_private_key_path: Path | None = None

    # Login with GitHub (Phase 5). The App's client secret is shown once on its settings page.
    # Without it the API works but nobody can log in.
    github_app_client_secret: SecretStr | None = None
    # Where this API is reached from outside (the callback address is built from it), and where
    # the web page that calls it lives. The second one is the only site allowed to send requests.
    public_base_url: str = "http://localhost:8000"
    frontend_origin: str = "http://localhost:5173"
    # GitHub logins of the people who run this service, separated by commas.
    admin_github_logins: str = ""
    session_days: int = Field(default=7, ge=1, le=30)

    # The model that writes the reviews. Without a key the worker still runs, but skips reviews.
    anthropic_api_key: SecretStr | None = None
    # A small, cheap model, as the blueprint says. Change it here to compare models.
    review_model: str = "claude-haiku-5-5"
    # Limits on what one pull request may cost. See EngineLimits in review_engine.py.
    review_max_chunk_chars: int = Field(default=48_000, ge=2_000, le=400_000)
    review_max_chunks: int = Field(default=4, ge=1, le=20)
    review_max_findings: int = Field(default=15, ge=1, le=50)
    review_min_severity: Literal["low", "medium", "high"] = "low"

    @field_validator(
        "github_app_client_id",
        "github_private_key_path",
        "anthropic_api_key",
        "github_app_client_secret",
        mode="before",
    )
    @classmethod
    def empty_means_not_set(cls, value: Any) -> Any:
        # docker compose passes an empty string for a setting that is not set.
        return None if value == "" else value

    @model_validator(mode="after")
    def app_id_and_key_go_together(self) -> Self:
        if (self.github_app_client_id is None) != (self.github_private_key_path is None):
            raise ValueError(
                "github_app_client_id and github_private_key_path must be set together"
            )
        return self

    @property
    def github_app_configured(self) -> bool:
        return self.github_app_client_id is not None

    @property
    def login_configured(self) -> bool:
        return self.github_app_client_id is not None and self.github_app_client_secret is not None

    @property
    def admin_logins(self) -> set[str]:
        return {
            name.strip().lower() for name in self.admin_github_logins.split(",") if name.strip()
        }

    @property
    def cookie_secure(self) -> bool:
        """Cookies only travel over https, except on a developer's own computer."""
        return self.public_base_url.startswith("https://")

    @property
    def review_configured(self) -> bool:
        return self.github_app_configured and self.anthropic_api_key is not None

    @field_validator("database_url")
    @classmethod
    def require_async_postgres(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
