"""Domain models shared across the package."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class SourceRow:
    """One raw row from the account list, before parsing."""

    row_id: str
    values: dict[str, Any]


class Account(BaseModel):
    row_id: str
    account_name: str
    domain: str = ""
    status: str = ""
    last_reset: date | None = None
    policy_days: int | None = None
    expiration_date: date
    owners: list[str] = Field(default_factory=list)
    description: str = ""
    application: str | None = None
    poc: str | None = None
    last_ticket: str | None = None
    doc_link: str | None = None

    @property
    def key(self) -> str:
        """Case-insensitive identity of the account (domain + name)."""
        return f"{self.domain}\\{self.account_name}".casefold()


class TicketAccount(BaseModel):
    account_name: str
    domain: str = ""
    email: str | None = None
    last_ticket: str | None = None  # previous reset RITM from the list's Description


class TicketRequest(BaseModel):
    group_key: str
    profile_key: str
    expiration_date: date
    due_date: date  # RITM due date: IAM must finish before the password expires
    ticket_date: date
    days_to_expiry: int
    catch_up: bool
    catalog_item_name: str
    assignment_group: str
    opened_by: str
    requested_for: str
    location: str
    client_lob: str
    timing_note: str
    short_description: str
    description: str
    accounts: list[TicketAccount]


class TicketResult(BaseModel):
    ritm_number: str
    request_number: str | None = None
    sys_id: str | None = None


class TicketState(BaseModel):
    """Current state of a RITM in ServiceNow."""

    sys_id: str
    number: str
    state: str
    close_notes: str | None = None

    @property
    def is_closed(self) -> bool:
        return self.state.casefold().startswith("closed")

    @property
    def is_complete(self) -> bool:
        return self.state.casefold() == "closed complete"


@dataclass(frozen=True)
class ResetRecord:
    """Write-back to the account list after IAM has reset a password."""

    account_name: str
    domain: str
    reset_on: date
    ritm_number: str


class SkipReason(StrEnum):
    PARSE_ERROR = "parse_error"
    INACTIVE = "inactive"
    EXCLUDED = "excluded"
    NOT_TEAM = "not_team_account"
    NOT_DUE = "not_due_yet"
    STALE = "expired_too_long_ago"
    EXPIRED = "already_expired"
    ALREADY_TICKETED = "already_ticketed"


@dataclass
class SkippedAccount:
    account_name: str
    reason: SkipReason
    detail: str = ""


@dataclass
class SubmittedTicket:
    request: TicketRequest
    result: TicketResult


@dataclass
class FailedTicket:
    request: TicketRequest
    error: str


@dataclass
class RunReport:
    as_of: date
    dry_run: bool
    submitted: list[SubmittedTicket] = field(default_factory=list)
    previews: list[TicketRequest] = field(default_factory=list)
    failed: list[FailedTicket] = field(default_factory=list)
    skipped: list[SkippedAccount] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failed
