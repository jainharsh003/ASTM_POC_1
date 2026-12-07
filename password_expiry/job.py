"""The daily job: read -> validate -> evaluate -> duplicate check -> create tickets ->
notify owners -> log + summary report."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, date, datetime
from pathlib import Path

from .config import AppConfig
from .models import AccountResult, Flag, Outcome, RunReport
from .notifications import build_owner_notification
from .parsing import RowError, parse_record
from .ports import DirectorySource, Mailer, TicketGateway, TicketingError
from .reporting import write_reports
from .rules import evaluate
from .store import Store
from .templating import build_ticket_request

log = logging.getLogger(__name__)


class PasswordExpiryJob:
    def __init__(self, config: AppConfig, source: DirectorySource, gateway: TicketGateway, store: Store,
                 mailer: Mailer, *, reports_dir: Path | None = None) -> None:
        self.config = config
        self.source = source
        self.gateway = gateway
        self.store = store
        self.mailer = mailer
        self.reports_dir = Path(reports_dir or config.output.reports_dir)
        self.lock = threading.RLock()

    def run(self, run_date: date, *, dry_run: bool = False, trigger: str = "manual",
            write_report: bool = True) -> RunReport:
        with self.lock:
            report = RunReport(run_date=run_date, dry_run=dry_run, trigger=trigger, started_at=datetime.now(UTC))
            log.info("Run %s started (%s%s)", run_date, trigger, ", dry run" if dry_run else "")
            try:
                self._run(report)
            except Exception as exc:  # e.g. source unreadable: report it, never crash the scheduler
                log.exception("Run %s failed", run_date)
                report.error = str(exc)
            if write_report:
                report.report_csv, report.report_html = write_reports(report, self.reports_dir)
            self.store.record_run(report)
            self._record_events(report)
            c = report.counts
            log.info("Run %s finished: %d created, %d duplicates skipped, %d failed, %d warnings",
                     run_date, c.get(Outcome.TICKET_CREATED.value, 0), c.get(Outcome.DUPLICATE_OPEN_TICKET.value, 0),
                     c.get(Outcome.TICKET_FAILED.value, 0), len(report.warnings))
            return report

    # ------------------------------------------------------------------------------------------

    def _warn(self, report: RunReport, message: str) -> None:
        log.warning(message)
        report.warnings.append(message)

    def _run(self, report: RunReport) -> None:
        seen: set[str] = set()
        candidates: list[AccountResult] = []

        for row in self.source.fetch_rows():
            try:
                account = parse_record(row)
            except RowError as exc:
                name = exc.account_name or f"row {row.row_id}"
                report.results.append(AccountResult(row.row_id, name, Outcome.DATA_ERROR, note=str(exc)))
                self._warn(report, f"{name}: {exc}")
                continue

            key = account.account_name.casefold()
            if key in seen:
                report.results.append(AccountResult(row.row_id, account.account_name, Outcome.DATA_ERROR,
                                                    account=account,
                                                    note="duplicate account_name in source; first occurrence used"))
                self._warn(report, f"{account.account_name} (row {row.row_id}): duplicate account_name in source, "
                                   "row ignored (first occurrence used)")
                continue
            seen.add(key)

            result = evaluate(account, report.run_date, self.config)
            if result.outcome is Outcome.IGNORED_OUTSIDE_OU:
                self._warn(report, f"{account.account_name}: {result.note}; ignored")
            elif result.outcome is Outcome.DATA_ERROR:
                self._warn(report, f"{account.account_name} (row {row.row_id}): {result.note}")
            if account.invalid_owner_email:
                self._warn(report, f"{account.account_name}: invalid owner email '{account.invalid_owner_email}'"
                                   + (f"; notification goes to {self.config.notifications.no_owner_recipient}"
                                      if result.outcome is Outcome.PENDING else ""))
            if result.outcome is Outcome.PENDING:
                candidates.append(result)
            report.results.append(result)

        if not candidates:
            return

        # Duplicate check against the ticketing system (correlation ID, open tickets only).
        try:
            open_tickets = self.gateway.find_open([c.correlation_id for c in candidates if c.correlation_id])
        except TicketingError as exc:
            for c in candidates:
                c.outcome, c.note = Outcome.TICKET_FAILED, f"duplicate check failed: {exc}"
            report.error = f"ticketing system unavailable: {exc}"
            return

        for c in candidates:
            existing = open_tickets.get(c.correlation_id or "")
            if existing:
                c.outcome, c.ticket_number = Outcome.DUPLICATE_OPEN_TICKET, existing.number
                c.note = f"open ticket {existing.number} already exists ({existing.state or 'open'})"
                continue
            if report.dry_run:
                c.outcome = Outcome.WOULD_CREATE
                continue
            try:
                created = self.gateway.create(build_ticket_request(c, self.config))
            except TicketingError as exc:
                c.outcome, c.note = Outcome.TICKET_FAILED, str(exc)
                continue
            c.outcome, c.ticket_number, c.sys_id = Outcome.TICKET_CREATED, created.number, created.sys_id
            if Flag.NO_OWNER in c.flags:
                c.note = f"no owner: routed to {c.assignment_group}"
            self._notify(report, c)

    def _notify(self, report: RunReport, result: AccountResult) -> None:
        notification = build_owner_notification(result, result.ticket_number or "", self.config)
        try:
            notification.delivered_to = self.mailer.send(notification)
            report.notifications.append(notification)
        except Exception as exc:  # a mail failure must not undo the ticket
            self._warn(report, f"{result.account_name}: ticket {result.ticket_number} created but notification "
                               f"to {notification.to} failed: {exc}")

    def _record_events(self, report: RunReport) -> None:
        d = report.run_date
        for r in report.results:
            if r.outcome is Outcome.TICKET_CREATED:
                extra = " (EXPIRED)" if Flag.EXPIRED in r.flags else ""
                extra += f", no owner: routed to {r.assignment_group}" if Flag.NO_OWNER in r.flags else ""
                level = "warning" if r.flags else "success"
                self.store.add_event(d, level, "ticket_created",
                                     f"{r.ticket_number} {r.priority} created for {r.account_name}: "
                                     f"expires {r.expiry_date} ({r.days_left} days left){extra}")
            elif r.outcome is Outcome.TICKET_FAILED:
                self.store.add_event(d, "error", "ticket_failed", f"{r.account_name}: {r.note}. Retried next run.")
        dupes = report.by_outcome(Outcome.DUPLICATE_OPEN_TICKET)
        if dupes:
            self.store.add_event(d, "info", "duplicates_skipped", f"{len(dupes)} account(s) skipped, open ticket exists: "
                                 + ", ".join(f"{r.account_name} ({r.ticket_number})" for r in dupes[:6])
                                 + (" ..." if len(dupes) > 6 else ""))
        if report.notifications:
            self.store.add_event(d, "info", "owners_notified",
                                 f"{len(report.notifications)} notification(s) sent: "
                                 + ", ".join(n.to for n in report.notifications[:4])
                                 + (" ..." if len(report.notifications) > 4 else ""))
        if report.warnings:
            self.store.add_event(d, "warning", "data_quality", f"{len(report.warnings)} data-quality warning(s); "
                                 "see the run report")
        if report.error:
            self.store.add_event(d, "error", "run_failed", f"Run failed: {report.error}")
