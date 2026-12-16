"""Application settings, read from environment variables."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # hide_input_in_errors: a validation error must not print a password into the logs.
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    # SecretStr prints as ********** so the password cannot be logged by accident.
    database_url: SecretStr

    # Required and long: with an empty or short secret, anyone could forge a webhook signature.
    github_webhook_secret: SecretStr = Field(min_length=32)

    @field_validator("database_url")
    @classmethod
    def require_async_postgres(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg://")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
