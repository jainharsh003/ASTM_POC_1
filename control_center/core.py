"""Control center: runs the daily job unattended and exposes its state to the dashboard.

Modes
  demo  Simulated clock starting at the configured run date (2026-12-07). Each step advances one day:
        a simulated IAM engineer resolves tickets after N days and resets the password (updates
        password_last_set in the demo export), then the daily job runs. Uses data/demo/ only.
  live  Runs the job at startup and daily at the configured time. IAM resolves tickets on the mock
        ticketing page (/servicenow/).
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from password_expiry.bootstrap import resolve_run_date
from password_expiry.job import PasswordExpiryJob
from password_expiry.models import Outcome, RunReport
from password_expiry.parsing import RowError, parse_record
from password_expiry.rules import evaluate
from password_expiry.settings import Settings
from synthetic_data import EXISTING_TICKETS, set_password_last_set

log = logging.getLogger(__name__)

TICK_JOB = "demo_tick"
DAILY_JOB = "daily_run"


@dataclass
class DemoState:
    start: date
    today: date
    tick_seconds: float = 4.0
    playing: bool = False
    processed_today: bool = False
    iam_turnaround_days: int = 2
    auto_iam: bool = False   # False: IAM works tickets by hand in the IAM portal


class ControlCenter:
    def __init__(self, job: PasswordExpiryJob, settings: Settings, *, mode: str = "demo",
                 demo_start: date | None = None, tick_seconds: float = 4.0, iam_turnaround_days: int = 2,
                 auto_iam: bool = False, mock_store: Any = None, reset_rows: list[dict] | None = None) -> None:
        if mode not in ("demo", "live"):
            raise ValueError("mode must be 'demo' or 'live'")
        self.job, self.settings, self.mode = job, settings, mode
        self.config, self.store = job.config, job.store
        self.mock_store = mock_store          # embedded mock ticketing system (None = external)
        self.reset_rows = reset_rows          # demo: account export written on reset
        self.lock = threading.RLock()
        start = demo_start or resolve_run_date(self.config)
        self.demo = DemoState(start=start, today=start, tick_seconds=tick_seconds,
                              iam_turnaround_days=iam_turnaround_days, auto_iam=auto_iam)
        self.scheduler = BackgroundScheduler(timezone=self.config.run.timezone)
        self.last_report: RunReport | None = None
        self.last_error: str | None = None
        self.passwords_reset = 0
        if mock_store is not None:
            self._connect_portal(mock_store)

    def _connect_portal(self, portal) -> None:
        """IAM portal actions -> synthetic directory export + dashboard activity."""
        portal.clock = lambda: self.today
        portal.max_age_days = self.config.policy.max_password_age_days
        portal.threshold_days = self.config.policy.threshold_days

        def reset_handler(account: str, day: date) -> bool:
            changed = set_password_last_set(self.config.source.path, account, day)
            self.passwords_reset += int(changed)
            return changed

        def listener(action: str, ticket: dict, text: str) -> None:
            level = {"reset": "success", "resolve": "info", "start": "info"}.get(action, "info")
            if action == "resolve" and not ticket.get("u_reset_request"):
                level = "warning"
            self.store.add_event(self.today, level, "iam_activity", text)

        portal.password_reset_handler = reset_handler
        portal.listeners.append(listener)

    # ----- lifecycle --------------------------------------------------------------------------

    def start(self) -> None:
        self.scheduler.start()
        if self.mode == "live":
            tz = self.config.run.timezone
            self.scheduler.add_job(self._safe(self.run_now, "scheduled"),
                                   CronTrigger(hour=self.settings.schedule_hour, minute=self.settings.schedule_minute,
                                               timezone=tz),
                                   id=DAILY_JOB, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600)
            self.scheduler.add_job(self._safe(self.run_now, "startup"), "date",
                                   run_date=datetime.now(self.scheduler.timezone) + timedelta(seconds=3))
            self.store.add_event(self.today, "info", "service_started",
                                 f"Automation started (live). Daily run at {self.schedule_text}.")
        else:
            self.scheduler.add_job(self._safe(self.tick), "interval", seconds=self.demo.tick_seconds,
                                   id=TICK_JOB, max_instances=1, coalesce=True)
            self.scheduler.pause_job(TICK_JOB)

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def _safe(self, fn, *args):
        def wrapper() -> None:
            try:
                fn(*args)
                self.last_error = None
            except Exception as exc:  # keep the scheduler alive; the error shows on the dashboard
                log.exception("Automation job failed")
                self.last_error = str(exc)
        return wrapper

    @property
    def schedule_text(self) -> str:
        return f"{self.settings.schedule_hour:02d}:{self.settings.schedule_minute:02d} {self.config.run.timezone}"

    @property
    def today(self) -> date:
        return self.demo.today if self.mode == "demo" else resolve_run_date(self.config)

    # ----- actions ----------------------------------------------------------------------------

    def run_now(self, trigger: str = "manual") -> None:
        with self.lock:
            self.last_report = self.job.run(self.today, trigger=trigger)
            if self.mode == "demo":
                self.demo.processed_today = True

    def tick(self) -> None:
        """Demo: next simulated day -> (optional simulated IAM) -> daily job."""
        with self.lock:
            if self.demo.processed_today:
                self.demo.today += timedelta(days=1)
            if self.demo.auto_iam:
                self.simulate_iam()
            self.last_report = self.job.run(self.demo.today, trigger="scheduled")
            self.demo.processed_today = True

    def simulate_iam(self) -> None:
        """Only with --auto-iam: IAM requests the reset and resolves tickets after the turnaround,
        through the same portal actions an engineer would click."""
        if self.mock_store is None or self.demo.today <= self.demo.start:
            return  # nothing happens before the first run
        today = self.demo.today
        for ticket in list(self.mock_store.tickets):
            if not ticket.get("active") or not ticket.get("correlation_id"):
                continue
            opened = _opened_on(ticket, self.store, today)
            if opened is None or (today - opened).days < self.demo.iam_turnaround_days:
                continue
            if not ticket.get("u_reset_request"):
                self.mock_store.request_password_reset(ticket["sys_id"], "automatic demo IAM", by="iam.auto (demo)")
            self.mock_store.resolve(ticket["sys_id"], f"Password reset completed on {today} (automatic demo IAM)",
                                    by="iam.auto (demo)")

    def play(self) -> None:
        self._require_demo()
        self.demo.playing = True
        self.scheduler.resume_job(TICK_JOB)
        self.scheduler.modify_job(TICK_JOB, next_run_time=datetime.now(self.scheduler.timezone))

    def pause(self) -> None:
        self._require_demo()
        self.demo.playing = False
        if self.scheduler.get_job(TICK_JOB) is not None:
            self.scheduler.pause_job(TICK_JOB)

    def set_speed(self, seconds: float) -> None:
        self._require_demo()
        self.demo.tick_seconds = max(1.0, min(30.0, seconds))
        self.scheduler.reschedule_job(TICK_JOB, trigger="interval", seconds=self.demo.tick_seconds)
        if not self.demo.playing:
            self.scheduler.pause_job(TICK_JOB)

    def reset_demo(self, start: date | None = None) -> None:
        self._require_demo()
        from synthetic_data import write_csv

        with self.lock:
            self.pause()
            start = start or resolve_run_date(self.config)
            self.store.reset_all()
            if self.mock_store is not None:
                self.mock_store.reset()
            if self.reset_rows is not None:
                write_csv(self.config.source.path, self.reset_rows)
            for f in Path(self.config.notifications.mailbox_dir).glob("*.eml"):
                f.unlink()
            self.demo.start = self.demo.today = start
            self.demo.processed_today = False
            self.last_report, self.last_error, self.passwords_reset = None, None, 0
            self.store.add_event(start, "info", "demo_reset",
                                 f"Demo reset: synthetic account export reloaded, ticketing system holds the "
                                 f"{len(EXISTING_TICKETS)} existing tickets (IAM0001001 open, IAM0000950 closed).")

    def _require_demo(self) -> None:
        if self.mode != "demo":
            raise RuntimeError("only available in demo mode")

    # ----- dashboard state --------------------------------------------------------------------

    def next_run(self) -> str | None:
        job = self.scheduler.get_job(TICK_JOB if self.mode == "demo" else DAILY_JOB)
        return job.next_run_time.isoformat() if job is not None and job.next_run_time else None

    def _open_tickets(self) -> dict[str, dict]:
        if self.mock_store is None:
            return {}
        return {t["correlation_id"]: t for t in self.mock_store.tickets if t.get("active") and t.get("correlation_id")}

    def _accounts(self, today: date) -> tuple[list[dict], str | None]:
        try:
            rows = self.job.source.fetch_rows()
        except Exception as exc:  # export unreadable: show it, don't crash the dashboard
            return [], str(exc)
        open_by_cid = self._open_tickets()
        open_by_account = {}
        for t in open_by_cid.values():
            open_by_account.setdefault(t.get("u_service_account") or t["correlation_id"].rsplit("_", 1)[0], t)
        last = {r.account_name: r for r in (self.last_report.results if self.last_report else [])}
        threshold = self.config.policy.threshold_days
        seen, out = set(), []
        for row in rows:
            try:
                account = parse_record(row)
            except RowError as exc:
                out.append({"name": exc.account_name or f"row {row.row_id}", "status": "data_error",
                            "detail": str(exc)})
                continue
            if account.account_name.casefold() in seen:
                out.append({"name": account.account_name, "status": "data_error",
                            "detail": "duplicate account_name in source"})
                continue
            seen.add(account.account_name.casefold())
            r = evaluate(account, today, self.config)
            item = {
                "name": account.account_name, "application": account.application, "server": account.server,
                "owner": account.owner_name or "", "owner_email": account.owner_email or account.invalid_owner_email or "",
                "last_set": account.password_last_set.isoformat() if account.password_last_set else None,
                "expires": r.expiry_date.isoformat() if r.expiry_date else None, "days": r.days_left,
                "window": (r.expiry_date - timedelta(days=threshold)).isoformat() if r.expiry_date else None,
                "priority": r.priority, "group": r.assignment_group, "flags": [f.value for f in r.flags],
                "correlation_id": r.correlation_id, "ticket": None, "detail": r.note,
            }
            if r.outcome is Outcome.PENDING:
                ticket = open_by_cid.get(r.correlation_id or "")
                prev = last.get(account.account_name)
                if ticket:
                    item.update(status="ticket_open", ticket=ticket["number"], detail=f"{ticket['state']} at IAM")
                elif prev and prev.ticket_number and prev.correlation_id == r.correlation_id and self.mock_store is None:
                    item.update(status="ticket_open", ticket=prev.ticket_number, detail="ticket raised")
                else:
                    item.update(status="due", detail="ticket on the next run")
            elif r.outcome is Outcome.OUTSIDE_WINDOW and account.account_name in open_by_account:
                t = open_by_account[account.account_name]
                item.update(status="reset_pending_resolve", ticket=t["number"],
                            detail=f"reset {t.get('u_reset_on')}: new 90-day window, resolve the ticket"
                            if t.get("u_reset_request") else "ticket still open at IAM")
            elif r.outcome is Outcome.OUTSIDE_WINDOW:
                upcoming = r.days_left is not None and r.days_left <= threshold + 7
                item.update(status="upcoming" if upcoming else "healthy",
                            detail=f"enters the window on {r.expiry_date - timedelta(days=threshold)}"
                            if r.expiry_date else "")
            elif r.outcome is Outcome.DATA_ERROR:
                item.update(status="data_error", detail=r.note)
            else:
                item["status"] = {Outcome.EXCLUDED_DISABLED: "disabled",
                                  Outcome.EXCLUDED_NEVER_EXPIRES: "never_expires",
                                  Outcome.IGNORED_OUTSIDE_OU: "outside_ou"}[r.outcome]
            if account.invalid_owner_email and "INVALID_OWNER_EMAIL" not in item["flags"]:
                item["flags"].append("INVALID_OWNER_EMAIL")
            out.append(item)
        order = {"due": 0, "ticket_open": 1, "reset_pending_resolve": 2, "upcoming": 2, "healthy": 3, "disabled": 4, "never_expires": 5,
                 "data_error": 6, "outside_ou": 7}
        out.sort(key=lambda a: (order.get(a["status"], 9), a.get("days") if a.get("days") is not None else 9999,
                                a["name"]))
        return out, None

    def state(self) -> dict[str, Any]:
        today = self.today
        accounts, source_error = self._accounts(today)
        counts = Counter(a["status"] for a in accounts)
        in_window = [a for a in accounts if a["status"] in ("due", "ticket_open")]
        created = self.store.tickets(limit=500)
        runs = self.store.runs(limit=30)
        last = runs[0] if runs else None
        last_counts = last.count_map if last else {}
        mock_tickets = sorted(self.mock_store.tickets, key=lambda t: t["number"], reverse=True) if self.mock_store else []
        cfg, policy, t = self.config, self.config.policy, self.config.ticketing

        timeline = Counter()
        for a in accounts:
            if a.get("expires") and a["status"] in ("due", "ticket_open", "upcoming", "healthy"):
                d = date.fromisoformat(a["expires"])
                if -7 <= (d - today).days <= 45:
                    timeline[d.isoformat()] += 1

        return {
            "mode": self.mode,
            "portal": self.mock_store is not None,
            "today": today.isoformat(),
            "demo": {"start": self.demo.start.isoformat(), "playing": self.demo.playing,
                     "tick_seconds": self.demo.tick_seconds, "day": (self.demo.today - self.demo.start).days,
                     "processed_today": self.demo.processed_today,
                     "iam_turnaround_days": self.demo.iam_turnaround_days,
                     "auto_iam": self.demo.auto_iam} if self.mode == "demo" else None,
            "next_run": self.next_run(),
            "schedule": self.schedule_text,
            "last_error": self.last_error or (last.error if last else None),
            "source_error": source_error,
            "config": {
                "max_password_age_days": policy.max_password_age_days, "threshold_days": policy.threshold_days,
                "service_account_ou": policy.service_account_ou,
                "priority_rules": [{"max_days_left": r.max_days_left, "priority": r.priority} for r in policy.priority_rules],
                "assignment_group": t.assignment_group, "default_group": t.default_group, "category": t.category,
                "short_description": t.short_description, "source": str(cfg.source.path),
                "endpoint": t.base_url, "table": t.table,
            },
            "kpis": {
                "accounts": len(accounts),
                "in_scope": sum(1 for a in accounts if a["status"] not in ("outside_ou", "data_error")),
                "in_window": len(in_window),
                "expired": sum(1 for a in in_window if (a.get("days") or 0) < 0),
                "open_tickets": len(self._open_tickets()) if self.mock_store else None,
                "tickets_created": len(created),
                "no_owner": sum(1 for a in in_window if "NO_OWNER" in a.get("flags", [])),
                "excluded": counts["disabled"] + counts["never_expires"],
                "warnings": last.warnings if last else 0,
                "duplicates_skipped": last_counts.get(Outcome.DUPLICATE_OPEN_TICKET.value, 0),
                "passwords_reset": self.passwords_reset,
                "runs": len(runs),
            },
            "pipeline": {
                "read": len(accounts),
                "valid": len(accounts) - counts["data_error"] - counts["outside_ou"],
                "in_window": len(in_window),
                "duplicates": last_counts.get(Outcome.DUPLICATE_OPEN_TICKET.value, 0),
                "created": last_counts.get(Outcome.TICKET_CREATED.value, 0),
                "notified": len([n for n in self.store.notifications(limit=500) if last and n.run_date == last.run_date]),
            },
            "accounts": accounts,
            "tickets": [
                {"number": m["number"], "state": m.get("state", ""), "active": m.get("active", False),
                 "priority": m.get("priority", ""), "group": m.get("assignment_group", ""),
                 "short_description": m.get("short_description", ""), "requested_for": m.get("u_requested_for", ""),
                 "correlation_id": m.get("correlation_id", ""), "opened": (m.get("opened_at") or "")[:10],
                 "closed": (m.get("closed_at") or "")[:10], "seeded": bool(m.get("seeded")),
                 "expiry": m.get("u_expiry_date", ""), "window": m.get("u_ticket_window_start", ""),
                 "reset_on": m.get("u_reset_on", ""), "new_expiry": m.get("u_new_expiry_date", ""),
                 "next_ticket": m.get("u_next_ticket_date", "")}
                for m in mock_tickets
            ] if self.mock_store else [
                {"number": c.number, "state": "Created", "active": True, "priority": c.priority,
                 "group": c.assignment_group, "short_description": "", "requested_for": "",
                 "correlation_id": c.correlation_id, "opened": c.run_date.isoformat(), "closed": "", "seeded": False}
                for c in created
            ],
            "created_on": {c.number: c.run_date.isoformat() for c in created},
            "timeline": sorted(timeline.items()),
            "events": [{"at": e.created_at.isoformat(), "day": e.run_date.isoformat(), "level": e.level,
                        "kind": e.kind, "message": e.message, "id": e.id} for e in self.store.events(limit=80)],
            "notifications": [{"id": n.id, "day": n.run_date.isoformat(), "to": n.recipient, "subject": n.subject,
                               "body": n.body} for n in self.store.notifications(limit=40)],
            "runs": [{"day": r.run_date.isoformat(), "at": r.started_at.isoformat(), "trigger": r.trigger,
                      "counts": r.count_map, "warnings": r.warnings, "ok": r.ok, "error": r.error,
                      "html": _report_url(r.report_html), "csv": _report_url(r.report_csv)} for r in runs],
            "last_warnings": self.last_report.warnings if self.last_report else [],
        }


def _report_url(path: str | None) -> str | None:
    return f"/reports/{Path(path).name}" if path else None


def _opened_on(ticket: dict, store, today: date) -> date | None:
    """Simulated date the ticket was raised (the automation's run date), else the seed's date."""
    for t in store.tickets(limit=500):
        if t.number == ticket["number"]:
            return t.run_date
    if ticket.get("seeded"):
        return today - timedelta(days=30)  # pre-existing ticket: IAM works it on the second simulated day
    return None

