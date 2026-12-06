"""Closed-loop automation cycle.

One cycle (run daily by the scheduler, or on demand):

  1. Check ServiceNow for RITMs this automation raised that IAM has closed.
     Closed Complete -> write the reset back to the account list (Last Reset, new Expiration
     Date, "Last reset: RITM...") so the next 90-day cycle is tracked automatically.
     Closed without completion -> raise an "action needed" alert.
  2. Raise new tickets for accounts that reached their ticket date (PasswordExpiryService).
  3. Record the run, an activity event per action, and a notification to the team.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import date, timedelta

from .models import ResetRecord, RunReport
from .ports import ResetRecorder, TicketStatusReader, TicketSubmissionError, WriteBackError
from .reporting import format_short_summary
from .service import PasswordExpiryService

log = logging.getLogger(__name__)

DEFAULT_POLICY_DAYS = 90


@dataclass
class CycleResult:
    as_of: date
    report: RunReport
    completed: int  # tickets found closed by IAM this cycle


class AutomationEngine:
    def __init__(self, service: PasswordExpiryService) -> None:
        self.service = service
        self.store = service.store
        self.config = service.config
        self.lock = threading.RLock()

    @property
    def recipients(self) -> list[str]:
        return self.config.notification_recipients

    def cycle(self, as_of: date, *, trigger: str = "scheduled", dry_run: bool = False) -> CycleResult:
        with self.lock:
            completed = 0 if dry_run else self.sync_completed(as_of)
            try:
                report = self.service.run_once(as_of, dry_run=dry_run)
            except Exception as exc:
                log.exception("Run for %s failed", as_of)
                self.store.add_event(as_of, "error", "run_failed", f"Automation run failed: {exc}")
                self.store.add_run(
                    as_of=as_of, trigger=trigger, dry_run=dry_run, ok=False, closed=completed, summary=str(exc)
                )
                self.store.add_notification(
                    as_of, self.recipients, "[Action needed] Password automation run failed", str(exc)
                )
                raise
            if not dry_run:
                self._record_outcomes(report)
            self.store.add_run(
                as_of=as_of,
                trigger=trigger,
                dry_run=dry_run,
                raised=len(report.submitted) if not dry_run else len(report.previews),
                failed=len(report.failed),
                skipped=len(report.skipped),
                closed=completed,
                ok=report.ok,
                summary=format_short_summary(report),
            )
            return CycleResult(as_of=as_of, report=report, completed=completed)

    # ------------------------------------------------------------------------------------------

    def _record_outcomes(self, report: RunReport) -> None:
        as_of = report.as_of
        for item in report.submitted:
            r, ritm = item.request, item.result.ritm_number
            names = ", ".join(a.account_name for a in r.accounts)
            level = "warning" if r.catch_up else "success"
            prefix = "Catch-up ticket" if r.catch_up else "Ticket"
            self.store.add_event(
                as_of,
                level,
                "ticket_raised",
                f"{prefix} {ritm} raised to IAM for {len(r.accounts)} account(s) expiring "
                f"{r.expiration_date:%d %b}: {r.short_description}",
                ritm,
            )
            body = (
                f"An IAM password-reset request was raised automatically.\n\n"
                f"RITM: {ritm} ({item.result.request_number})\n"
                f"Catalog item: {r.catalog_item_name}\n"
                f"Assignment group: {r.assignment_group}\n"
                f"Requested for: {r.requested_for}\n"
                f"Expires: {r.expiration_date:%d %b %Y}   Due: {r.due_date:%d %b %Y}\n"
                f"Accounts ({len(r.accounts)}): {names}\n\n"
                f"--- Ticket description ---\n{r.description}"
            )
            self.store.add_notification(as_of, self.recipients, f"[Auto] {ritm} raised: {r.short_description}", body)

        for item in report.failed:
            r = item.request
            self.store.add_event(
                as_of, "error", "ticket_failed",
                f"Could not raise ticket for {len(r.accounts)} account(s) expiring {r.expiration_date:%d %b}: "
                f"{item.error}. Will retry on the next run.",
            )
            self.store.add_notification(
                as_of, self.recipients,
                f"[Action needed] IAM ticket could not be raised: {r.short_description}",
                f"Error: {item.error}\n\nThe automation retries on the next run. Accounts: "
                + ", ".join(a.account_name for a in r.accounts),
            )

    def sync_completed(self, as_of: date) -> int:
        """Close the loop for RITMs IAM has finished. Returns how many tickets were closed."""
        gateway, source = self.service.gateway, self.service.source
        if not isinstance(gateway, TicketStatusReader):
            return 0
        open_tickets = [t for t in self.store.tickets(open_only=True) if t.ritm_sys_id]
        if not open_tickets:
            return 0
        try:
            states = gateway.fetch_states([t.ritm_sys_id for t in open_tickets])
        except TicketSubmissionError as exc:
            self.store.add_event(as_of, "warning", "sync_failed", f"Could not check ticket status: {exc}")
            return 0

        closed = 0
        for ticket in open_tickets:
            state = states.get(ticket.ritm_sys_id)
            if state is None or not state.is_closed:
                continue
            if state.is_complete:
                if isinstance(source, ResetRecorder):
                    resets = [ResetRecord(name, domain, as_of, ticket.ritm_number) for name, domain in ticket.accounts]
                    try:
                        missing = source.record_resets(resets, DEFAULT_POLICY_DAYS)
                    except WriteBackError as exc:
                        self.store.add_event(
                            as_of, "warning", "writeback_failed",
                            f"{ticket.ritm_number} is complete but the account list could not be updated: {exc}. "
                            "Will retry on the next run.",
                            ticket.ritm_number,
                        )
                        continue
                    next_expiry = as_of + timedelta(days=DEFAULT_POLICY_DAYS)
                    note = f" ({len(missing)} not found in list: {', '.join(missing)})" if missing else ""
                    message = (
                        f"IAM completed {ticket.ritm_number}: {len(ticket.accounts)} password(s) reset. "
                        f"Account list updated: Last Reset {as_of:%d %b}, next expiry {next_expiry:%d %b %Y}{note}."
                    )
                else:
                    message = f"IAM completed {ticket.ritm_number}: {len(ticket.accounts)} password(s) reset."
                self.store.add_event(as_of, "success", "ticket_completed", message, ticket.ritm_number)
                self.store.add_notification(
                    as_of, self.recipients,
                    f"[Auto] {ticket.ritm_number} completed: passwords reset",
                    f"{message}\n\nIAM notes: {state.close_notes or '-'}\n\nAccounts: "
                    + ", ".join(a for a, _ in ticket.accounts),
                )
            else:
                message = (
                    f"IAM closed {ticket.ritm_number} as '{state.state}' without completing the reset. "
                    "Manual follow-up needed."
                )
                self.store.add_event(as_of, "error", "ticket_not_completed", message, ticket.ritm_number)
                self.store.add_notification(
                    as_of, self.recipients, f"[Action needed] {ticket.ritm_number} closed without reset",
                    f"{message}\n\nIAM notes: {state.close_notes or '-'}",
                )
            self.store.mark_closed(ticket.ritm_number, as_of, state.state, state.close_notes)
            closed += 1
        return closed
