"""Application settings, read from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Self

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
    # While the real review does not exist, post a short test comment to prove the connection.
    github_post_test_comment: bool = False

    @field_validator("github_app_client_id", "github_private_key_path", mode="before")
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

    @field_validator("database_url")
    @classmethod
    def require_async_postgres(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
