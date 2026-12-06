"""Runtime settings (environment / .env), prefixed PWEXP_ to avoid clashes in the host project."""

from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PWEXP_", env_file=".env", extra="ignore")

    config_path: Path = Path("config/password_expiry.yaml")

    # Account source (local POC: Excel export of the SharePoint list)
    accounts_file: Path = Path("data/account_maintenance.xlsx")
    accounts_sheet: str | None = None

    # Ticket log / idempotency store
    database_url: str = "sqlite:///data/password_expiry.db"

    # ServiceNow (defaults point at the local mock)
    snow_base_url: str = "http://127.0.0.1:8765"
    snow_username: str = "admin"
    snow_password: SecretStr = SecretStr("admin")
    snow_catalog_item_sys_id: str = "new_modify_domain_accounts"
    snow_timeout_seconds: float = 30.0

    # Notifications
    notify_webhook_url: str | None = None
    output_dir: Path = Path("outputs")

    # Rotating log file for unattended (scheduled) runs; empty = console only
    log_file: Path | None = Path("outputs/logs/password_expiry.log")

    # Scheduling
    timezone: str = "America/New_York"
    schedule_hour: int = 7
    schedule_minute: int = 0
