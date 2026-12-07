"""Domain models."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class SourceRow:
    """One raw record from the directory source, before validation."""

    row_id: str
    values: dict[str, Any]


class ServiceAccount(BaseModel):
    row_id: str
    account_name: str
    domain: str = ""
    ou: str = ""
    description: str = ""
    application: str = ""
    server: str = ""
    owner_name: str | None = None
    owner_email: str | None = None          # None when missing or invalid
    password_last_set: date | None = None   # None when missing or invalid
    password_never_expires: bool = False
    enabled: bool = True
    # data-quality findings made while parsing
    date_issue: str | None = None
    invalid_owner_email: str | None = None

    @property
    def has_owner(self) -> bool:
        return bool(self.owner_name or self.owner_email)


class Outcome(StrEnum):
    TICKET_CREATED = "ticket_created"
    WOULD_CREATE = "would_create_ticket"        # dry run
    TICKET_FAILED = "ticket_failed"
    DUPLICATE_OPEN_TICKET = "skipped_duplicate"
    OUTSIDE_WINDOW = "no_ticket_outside_window"
    EXCLUDED_DISABLED = "excluded_disabled"
    EXCLUDED_NEVER_EXPIRES = "excluded_password_never_expires"
    IGNORED_OUTSIDE_OU = "ignored_outside_ou"
    DATA_ERROR = "data_error"
    PENDING = "pending"                         # internal: in window, not yet processed


class Flag(StrEnum):
    EXPIRED = "EXPIRED"
    NO_OWNER = "NO_OWNER"
    INVALID_OWNER_EMAIL = "INVALID_OWNER_EMAIL"


@dataclass
class AccountResult:
    row_id: str
    account_name: str
    outcome: Outcome
    account: ServiceAccount | None = None
    expiry_date: date | None = None
    days_left: int | None = None
    priority: str | None = None
    assignment_group: str | None = None
    correlation_id: str | None = None
    ticket_number: str | None = None
    sys_id: str | None = None
    flags: list[Flag] = field(default_factory=list)
    note: str = ""


class TicketRequest(BaseModel):
    correlation_id: str
    account_name: str
    priority: str
    short_description: str
    description: str
    category: str
    assignment_group: str
    requested_for: str | None = None
    requested_for_email: str | None = None
    expiry_date: date
    days_left: int
    # structured account details (shown as separate fields in the IAM portal)
    domain: str = ""
    ou: str = ""
    application: str = ""
    server: str = ""
    account_description: str = ""
    password_last_set: date | None = None
    window_start: date | None = None        # expiry - threshold: the day the ticket is due


class TicketResult(BaseModel):
    number: str
    sys_id: str | None = None


class TicketRecord(BaseModel):
    """An existing ticket as returned by the ticketing system."""

    number: str
    sys_id: str | None = None
    correlation_id: str | None = None
    state: str = ""
    active: bool = True


@dataclass
class Notification:
    to: str
    subject: str
    body: str
    account_name: str
    ticket_number: str
    delivered_to: str = ""      # mailbox file path or "smtp://host:port"


@dataclass
class RunReport:
    run_date: date
    dry_run: bool
    trigger: str
    started_at: datetime
    results: list[AccountResult] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notifications: list[Notification] = field(default_factory=list)
    report_csv: str | None = None
    report_html: str | None = None
    error: str | None = None

    @property
    def counts(self) -> Counter:
        return Counter(r.outcome.value for r in self.results)

    @property
    def ok(self) -> bool:
        return self.error is None and not any(r.outcome is Outcome.TICKET_FAILED for r in self.results)

    def by_outcome(self, outcome: Outcome) -> list[AccountResult]:
        return [r for r in self.results if r.outcome is outcome]
