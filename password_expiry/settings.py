"""Environment overrides (PWEXP_ prefix). Business settings live in the YAML config;
these only let an operator point at another config/database or inject real secrets
without editing files."""

from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PWEXP_", env_file=".env", extra="ignore")

    config_path: Path = Path("config/password_expiry.yaml")
    database_url: str = "sqlite:///data/password_expiry.db"

    # Optional overrides of config values (e.g. real ITSM credentials from a secret store)
    accounts_file: Path | None = None
    itsm_base_url: str | None = None
    itsm_username: str | None = None
    itsm_password: SecretStr | None = None

    # Daily schedule for `schedule` / live control center (local time in config.run.timezone)
    schedule_hour: int = 7
    schedule_minute: int = 0
