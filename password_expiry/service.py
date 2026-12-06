"""Orchestration: read -> parse -> evaluate -> de-duplicate -> group -> render -> submit -> record -> notify."""

from __future__ import annotations

import logging
from datetime import date

from .config import AppConfig
from .models import FailedTicket, RunReport, SkippedAccount, SkipReason, SubmittedTicket
from .parsing import RowParseError, parse_row
from .ports import AccountSource, Notifier, TicketGateway, TicketSubmissionError
from .rules import Evaluation, evaluate, group_due
from .store import TicketStore
from .templating import build_ticket_request

log = logging.getLogger(__name__)


class PasswordExpiryService:
    def __init__(
        self,
        config: AppConfig,
        source: AccountSource,
        gateway: TicketGateway,
        store: TicketStore,
        notifier: Notifier | None = None,
    ) -> None:
        self.config = config
        self.source = source
        self.gateway = gateway
        self.store = store
        self.notifier = notifier

    def run_once(self, as_of: date, *, dry_run: bool = False) -> RunReport:
        report = RunReport(as_of=as_of, dry_run=dry_run)
        due: list[Evaluation] = []

        for row in self.source.fetch_rows():
            try:
                account = parse_row(row, self.config.columns)
            except RowParseError as exc:
                name = exc.account_name or f"row {row.row_id}"
                report.skipped.append(SkippedAccount(name, SkipReason.PARSE_ERROR, str(exc)))
                log.warning("Skipping unparseable row: %s", exc)
                continue

            evaluation = evaluate(account, as_of, self.config)
            if not evaluation.due:
                report.skipped.append(
                    SkippedAccount(account.account_name, evaluation.reason, evaluation.detail)
                )
                continue

            existing = self.store.find_ticket(account.account_name, account.domain, account.expiration_date)
            if existing:
                report.skipped.append(
                    SkippedAccount(account.account_name, SkipReason.ALREADY_TICKETED, existing)
                )
                continue
            due.append(evaluation)

        for group in group_due(due):
            request = build_ticket_request(group, self.config)
            if dry_run:
                report.previews.append(request)
                continue
            try:
                result = self.gateway.submit(request)
            except TicketSubmissionError as exc:
                log.error("Ticket for %s failed: %s", group.key, exc)
                self.store.record_failure(request, str(exc), raised_on=as_of)
                report.failed.append(FailedTicket(request, str(exc)))
                continue
            self.store.record_success(request, result, raised_on=as_of)
            report.submitted.append(SubmittedTicket(request, result))

        if self.notifier is not None:
            self.notifier.notify(report)
        return report
