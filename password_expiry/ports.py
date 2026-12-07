"""Pluggable interfaces. Real systems are connected by adding an adapter and changing config.

  DirectorySource: file (CSV/JSON) now; LDAP / Active Directory later
  TicketGateway:   ServiceNow Table API (mock now; a PDI or production instance later)
  Mailer:          mock mailbox files / MailHog now; corporate SMTP later
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import Notification, SourceRow, TicketRecord, TicketRequest, TicketResult


class TicketingError(RuntimeError):
    """The ticketing system could not be reached or refused the request."""


@runtime_checkable
class DirectorySource(Protocol):
    def fetch_rows(self) -> list[SourceRow]:
        ...


@runtime_checkable
class TicketGateway(Protocol):
    def find_open(self, correlation_ids: list[str]) -> dict[str, TicketRecord]:
        """Open tickets keyed by correlation ID (closed tickets are not returned)."""
        ...

    def create(self, request: TicketRequest) -> TicketResult:
        ...

    def get(self, sys_ids: list[str]) -> dict[str, TicketRecord]:
        """Current state of tickets by sys_id (used for dashboards)."""
        ...


@runtime_checkable
class Mailer(Protocol):
    def send(self, notification: Notification) -> str:
        """Deliver the message; return where it went."""
        ...
