"""Notifications after each run: a Markdown report file, and optionally a chat webhook."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import httpx

from .models import RunReport
from .reporting import format_report, format_short_summary

log = logging.getLogger(__name__)


class FileReportNotifier:
    """Writes outputs/run-<as_of>-<timestamp>.md for every run (audit trail for the POC)."""

    def __init__(self, output_dir: str | Path) -> None:
        self.output_dir = Path(output_dir)

    def notify(self, report: RunReport) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        suffix = "-dryrun" if report.dry_run else ""
        path = self.output_dir / f"run-{report.as_of.isoformat()}-{stamp}{suffix}.md"
        path.write_text(format_report(report), encoding="utf-8")
        log.info("Run report written to %s", path)


class WebhookNotifier:
    """Posts a short summary to a Teams/Slack-style incoming webhook. Skips quiet dry runs."""

    def __init__(self, url: str, timeout: float = 15.0) -> None:
        self.url = url
        self.timeout = timeout

    def notify(self, report: RunReport) -> None:
        if report.dry_run or not (report.submitted or report.failed):
            return
        try:
            httpx.post(self.url, json={"text": format_short_summary(report)}, timeout=self.timeout).raise_for_status()
        except httpx.HTTPError as exc:  # a failed notification must not fail the run
            log.warning("Webhook notification failed: %s", exc)


class CompositeNotifier:
    def __init__(self, *notifiers) -> None:
        self.notifiers = notifiers

    def notify(self, report: RunReport) -> None:
        for notifier in self.notifiers:
            try:
                notifier.notify(report)
            except Exception:  # noqa: BLE001 - one notifier failing must not stop the others
                log.exception("Notifier %s failed", type(notifier).__name__)
