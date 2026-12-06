"""Business configuration loaded from YAML (team, timing notes, application profiles)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator


class TicketDefaults(BaseModel):
    catalog_item_name: str = "New, or Modify Domain Accounts"
    assignment_group: str = "Identity & Access Management"
    opened_by: str
    lead_days: int = Field(default=5, ge=0)
    skip_weekends: bool = True
    holidays: list[date] = Field(default_factory=list)
    raise_for_expired: bool = True
    max_overdue_days: int = Field(default=7, ge=0)
    date_format: str = "{month}/{day}"


class TeamConfig(BaseModel):
    name: str
    members: list[str] = Field(min_length=1)


class EligibilityConfig(BaseModel):
    active_statuses: list[str] = Field(default_factory=lambda: ["Active"])
    exclude_account_patterns: list[str] = Field(default_factory=list)


class ColumnMap(BaseModel):
    account_name: str = "Account Name"
    domain: str = "Domain"
    status: str = "Status"
    last_reset: str = "Last Reset"
    policy: str = "Password Policy Expiration"
    expiration_date: str = "Expiration Date"
    owner: str = "Owner"
    description: str = "Description"


class ProfileMatch(BaseModel):
    account_patterns: list[str] = Field(default_factory=list)
    description_keywords: list[str] = Field(default_factory=list)


class AppProfile(BaseModel):
    key: str
    match: ProfileMatch = Field(default_factory=ProfileMatch)
    short_description: str
    timing: str
    requested_for: str
    location: str = "WAH"
    client_lob: str = ""


class NotificationConfig(BaseModel):
    # Who gets "ticket raised / completed / failed" notifications. Empty = team members.
    recipients: list[str] = Field(default_factory=list)


class ServiceNowVariables(BaseModel):
    requested_for: str = "requested_for"
    location: str = "location"
    client_lob: str = "client_line_of_business"
    short_description: str = "short_description"
    description: str = "description"
    assignment_group: str = "assignment_group"
    expiration_date: str = "expiration_date"


class AppConfig(BaseModel):
    ticket: TicketDefaults
    team: TeamConfig
    eligibility: EligibilityConfig = Field(default_factory=EligibilityConfig)
    email_domains: dict[str, str] = Field(default_factory=dict)
    columns: ColumnMap = Field(default_factory=ColumnMap)
    timing_notes: dict[str, str]
    profiles: list[AppProfile] = Field(default_factory=list)
    default_profile: AppProfile
    servicenow_variables: ServiceNowVariables = Field(default_factory=ServiceNowVariables)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)

    @property
    def notification_recipients(self) -> list[str]:
        return self.notifications.recipients or self.team.members

    @model_validator(mode="after")
    def _check_references(self) -> AppConfig:
        all_profiles = [*self.profiles, self.default_profile]
        keys = [p.key for p in all_profiles]
        duplicates = {k for k in keys if keys.count(k) > 1}
        if duplicates:
            raise ValueError(f"duplicate profile keys: {sorted(duplicates)}")
        for profile in all_profiles:
            if profile.timing not in self.timing_notes:
                raise ValueError(
                    f"profile '{profile.key}' uses timing '{profile.timing}', "
                    f"which is not defined in timing_notes"
                )
        return self

    def email_domain_for(self, domain: str) -> str | None:
        lookup = {k.casefold(): v for k, v in self.email_domains.items()}
        return lookup.get(domain.casefold()) or lookup.get("default")


def load_config(path: str | Path) -> AppConfig:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"config file not found: {path.resolve()}")
    with path.open(encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    return AppConfig.model_validate(raw)
