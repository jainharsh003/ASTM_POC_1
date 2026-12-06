"""Interfaces to the outside world. Swap implementations without touching the rules.

Local POC:  ExcelAccountSource      + ServiceNowCatalogGateway -> mock ServiceNow
Production: SharePoint (Graph) source + ServiceNowCatalogGateway -> real instance
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import ResetRecord, RunReport, SourceRow, TicketRequest, TicketResult, TicketState


class TicketSubmissionError(RuntimeError):
    """Raised by a TicketGateway when a ticket could not be created."""


class WriteBackError(RuntimeError):
    """Raised when the account list could not be updated (e.g. file locked)."""


@runtime_checkable
class AccountSource(Protocol):
    def fetch_rows(self) -> list[SourceRow]:
        """Return every row of the Account Maintenance list."""
        ...


@runtime_checkable
class ResetRecorder(Protocol):
    def record_resets(self, resets: list[ResetRecord], policy_days_default: int = 90) -> list[str]:
        """Update Last Reset / Expiration Date / Description. Returns account names not found."""
        ...


@runtime_checkable
class TicketGateway(Protocol):
    def submit(self, request: TicketRequest) -> TicketResult:
        """Create the IAM request; raise TicketSubmissionError on failure."""
        ...


@runtime_checkable
class TicketStatusReader(Protocol):
    def fetch_states(self, sys_ids: list[str]) -> dict[str, TicketState]:
        """Current state of the given RITMs, keyed by sys_id."""
        ...


@runtime_checkable
class Notifier(Protocol):
    def notify(self, report: RunReport) -> None:
        ...
