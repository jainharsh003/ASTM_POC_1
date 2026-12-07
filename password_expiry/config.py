"""Configuration loaded from YAML. Every threshold, group, endpoint and credential lives there."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, SecretStr, model_validator


class PriorityRule(BaseModel):
    max_days_left: int
    priority: str


class PolicyConfig(BaseModel):
    max_password_age_days: int = Field(default=90, gt=0)
    threshold_days: int = Field(default=14, ge=0)
    service_account_ou: str
    priority_rules: list[PriorityRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _rules_sorted_and_cover_threshold(self) -> PolicyConfig:
        limits = [r.max_days_left for r in self.priority_rules]
        if limits != sorted(limits):
            raise ValueError("priority_rules must be ordered by max_days_left ascending")
        if limits[-1] < self.threshold_days:
            raise ValueError("priority_rules must cover every day up to threshold_days")
        return self


class RunConfig(BaseModel):
    run_date: date | None = None
    timezone: str = "America/New_York"


class SourceConfig(BaseModel):
    type: str = "file"
    path: Path = Path("data/accounts.csv")


class TicketFields(BaseModel):
    short_description: str = "short_description"
    description: str = "description"
    category: str = "category"
    assignment_group: str = "assignment_group"
    priority: str = "priority"
    requested_for: str = "u_requested_for"
    requested_for_email: str = "u_requested_for_email"
    correlation_id: str = "correlation_id"
    # Optional structured fields; set to null to leave them out (e.g. on an instance without them).
    service_account: str | None = "u_service_account"
    domain: str | None = "u_domain"
    ou: str | None = "u_ou"
    application: str | None = "u_application"
    server: str | None = "u_server"
    account_description: str | None = "u_account_description"
    password_last_set: str | None = "u_password_last_set"
    expiry_date: str | None = "u_expiry_date"
    days_left: str | None = "u_days_left"
    window_start: str | None = "u_ticket_window_start"
    max_password_age_days: str | None = "u_max_password_age_days"


class TicketingConfig(BaseModel):
    base_url: str
    username: str
    password: SecretStr
    table: str = "incident"
    timeout_seconds: float = 30.0
    category: str
    assignment_group: str
    default_group: str
    short_description: str
    footer: str
    portal_url: str | None = None   # link to one ticket in the IAM portal; {number} is replaced
    priority_values: dict[str, str] = Field(default_factory=dict)
    fields: TicketFields = Field(default_factory=TicketFields)


class NotificationConfig(BaseModel):
    sender: str
    no_owner_recipient: str
    mailbox_dir: Path = Path("outputs/mailbox")
    smtp_host: str | None = None
    smtp_port: int = 1025


class OutputConfig(BaseModel):
    reports_dir: Path = Path("outputs/reports")
    log_file: Path | None = Path("outputs/logs/password_expiry.log")


class AppConfig(BaseModel):
    policy: PolicyConfig
    run: RunConfig = Field(default_factory=RunConfig)
    source: SourceConfig = Field(default_factory=SourceConfig)
    ticketing: TicketingConfig
    notifications: NotificationConfig
    output: OutputConfig = Field(default_factory=OutputConfig)


def load_config(path: str | Path) -> AppConfig:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"config file not found: {path.resolve()}")
    with path.open(encoding="utf-8") as handle:
        return AppConfig.model_validate(yaml.safe_load(handle) or {})
