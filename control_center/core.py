"""Control center: runs the automation unattended and exposes its state to the dashboard.

Modes
  live  The real date. Runs a full cycle at startup (catch-up) and then daily at the configured
        time. IAM closes tickets in ServiceNow (here: the 'Close as IAM' button on the
        ServiceNow page); the next cycle picks that up and updates the account list.
  demo  A simulated clock. Each tick advances one day, a simulated IAM engineer closes tickets
        after N days, and a full cycle runs, so weeks of automation play out in minutes.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from password_expiry.bootstrap import build_service, today_in
from password_expiry.engine import AutomationEngine
from password_expiry.models import SkipReason
from password_expiry.parsing import RowParseError, parse_row
from password_expiry.rules import evaluate
from password_expiry.settings import Settings

from .sample_data import write_workbook

log = logging.getLogger(__name__)

# Assumption shown on the dashboard: time a person spends noticing the alert, collecting the
# accounts and filling in one IAM request by hand.
MANUAL_MINUTES_PER_TICKET = 20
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
    ticks: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


class ControlCenter:
    def __init__(
        self,
        settings: Settings,
        *,
        mode: str = "demo",
        demo_start: date | None = None,
        tick_seconds: float = 4.0,
        iam_turnaround_days: int = 2,
        mock_store: Any = None,
    ) -> None:
        if mode not in ("demo", "live"):
            raise ValueError("mode must be 'demo' or 'live'")
        self.settings = settings
        self.mode = mode
        self.mock_store = mock_store  # embedded ServiceNow stand-in (demo reset clears it)
        self.service = build_service(settings, notifier=_NullNotifier())
        self.engine = AutomationEngine(self.service)
        self.store = self.service.store
        self.config = self.service.config
        self.lock = threading.RLock()
        start = demo_start or today_in(settings.timezone)
        self.demo = DemoState(start=start, today=start, tick_seconds=tick_seconds,
                              iam_turnaround_days=iam_turnaround_days)
        self.scheduler = BackgroundScheduler(timezone=settings.timezone)
        self.last_error: str | None = None

    # ----- lifecycle --------------------------------------------------------------------------

    def start(self) -> None:
        self.scheduler.start()
        if self.mode == "live":
            self.scheduler.add_job(
                self._safe(self.run_now, "scheduled"),
                CronTrigger(hour=self.settings.schedule_hour, minute=self.settings.schedule_minute,
                            timezone=self.settings.timezone),
                id=DAILY_JOB, max_instances=1, coalesce=True, misfire_grace_time=6 * 3600,
            )
            # Catch up straight after startup (machine was off / service restarted).
            self.scheduler.add_job(self._safe(self.run_now, "startup"), "date",
                                   run_date=datetime.now(self.scheduler.timezone) + timedelta(seconds=3))
            self.store.add_event(self.today, "info", "service_started",
                                 f"Automation service started (live). Daily run at "
                                 f"{self.settings.schedule_hour:02d}:{self.settings.schedule_minute:02d} "
                                 f"{self.settings.timezone}.")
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
            except Exception as exc:  # keep the scheduler alive; the error is on the dashboard
                log.exception("Automation job failed")
                self.last_error = str(exc)
        return wrapper

    # ----- clock ------------------------------------------------------------------------------

    @property
    def today(self) -> date:
        return self.demo.today if self.mode == "demo" else today_in(self.settings.timezone)

    # ----- actions ----------------------------------------------------------------------------

    def run_now(self, trigger: str = "manual") -> None:
        with self.lock:
            self.engine.cycle(self.today, trigger=trigger)
            if self.mode == "demo":
                self.demo.processed_today = True

    def tick(self) -> None:
        """Demo: next simulated day -> simulated IAM work -> full automation cycle."""
        with self.lock:
            if self.demo.processed_today:
                self.demo.today += timedelta(days=1)
            self.demo.ticks += 1
            self.simulate_iam()
            self.engine.cycle(self.demo.today, trigger="scheduled")
            self.demo.processed_today = True

    def simulate_iam(self) -> None:
        gateway = self.service.gateway
        if not hasattr(gateway, "update_ritm"):
            return
        for ticket in self.store.tickets(open_only=True):
            if not ticket.ritm_sys_id or ticket.raised_on is None:
                continue
            if (self.demo.today - ticket.raised_on).days < self.demo.iam_turnaround_days:
                continue
            gateway.update_ritm(
                ticket.ritm_sys_id,
                {
                    "state": "Closed Complete",
                    "close_notes": f"All password has been reset and emailed to {ticket.requested_for}",
                },
            )
            self.store.add_event(
                self.demo.today, "info", "iam_activity",
                f"IAM (simulated) reset {len(ticket.accounts)} password(s) and closed {ticket.ritm_number}.",
                ticket.ritm_number,
            )

    def play(self) -> None:
        self._require_demo()
        self.demo.playing = True
        self.scheduler.resume_job(TICK_JOB)
        # first tick right away so the audience sees something happen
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
        with self.lock:
            self.pause()
            start = start or today_in(self.settings.timezone)
            self.store.reset_all()
            if self.mock_store is not None:
                self.mock_store.reset()
            write_workbook(self.settings.accounts_file, start, story=True)
            self.demo.start = self.demo.today = start
            self.demo.processed_today = False
            self.demo.ticks = 0
            self.store.add_event(start, "info", "demo_reset",
                                 "Demo reset: account list reloaded from SharePoint (sample), no tickets yet.")

    def _require_demo(self) -> None:
        if self.mode != "demo":
            raise RuntimeError("only available in demo mode")

    # ----- dashboard state --------------------------------------------------------------------

    def next_run(self) -> str | None:
        job = self.scheduler.get_job(TICK_JOB if self.mode == "demo" else DAILY_JOB)
        if job is None or job.next_run_time is None:
            return None
        return job.next_run_time.isoformat()

    def state(self) -> dict[str, Any]:
        today = self.today
        lead = self.config.ticket.lead_days
        tickets = self.store.tickets(limit=200)
        by_ritm = {t.ritm_number: t for t in tickets}

        accounts, data_errors = [], 0
        try:
            rows = self.service.source.fetch_rows()
            source_error = None
        except Exception as exc:  # list unreadable: show it, don't crash the dashboard
            rows, source_error = [], str(exc)

        for row in rows:
            try:
                account = parse_row(row, self.config.columns)
            except RowParseError as exc:
                data_errors += 1
                accounts.append({
                    "name": exc.account_name or f"row {row.row_id}", "status": "data_error",
                    "detail": str(exc).split(": ", 1)[-1], "days": None, "owners": "", "profile": "",
                })
                continue
            ev = evaluate(account, today, self.config)
            ritm = self.store.find_ticket(account.account_name, account.domain, account.expiration_date)
            ticket = by_ritm.get(ritm) if ritm else None
            status, detail = _account_status(ev, ticket, lead)
            accounts.append({
                "name": account.account_name,
                "domain": account.domain,
                "owners": ", ".join(account.owners),
                "profile": ev.profile.short_description.replace("Password Reset for ", ""),
                "timing": ev.profile.timing,
                "expires": account.expiration_date.isoformat(),
                "last_reset": account.last_reset.isoformat() if account.last_reset else None,
                "last_ticket": account.last_ticket,
                "ticket_date": ev.ticket_date.isoformat(),
                "days": ev.days_to_expiry,
                "status": status,
                "detail": detail,
                "ritm": ritm,
            })

        order = {"due_now": 0, "ticket_open": 1, "upcoming": 2, "healthy": 3, "data_error": 4,
                 "stale": 5, "inactive": 6, "excluded": 7, "other_team": 8}
        accounts.sort(key=lambda a: (order.get(a["status"], 9), a["days"] if a["days"] is not None else 9999, a["name"]))
        counts = Counter(a["status"] for a in accounts)
        team = [a for a in accounts if a["status"] in ("due_now", "ticket_open", "upcoming", "healthy", "stale")]

        open_t = [t for t in tickets if t.is_open]
        done_t = [t for t in tickets if not t.is_open and (t.close_state or "").lower() == "closed complete"]
        runs = self.store.runs(limit=25)

        timeline = Counter()
        for a in team:
            if a.get("expires"):
                d = date.fromisoformat(a["expires"])
                if 0 <= (d - today).days <= 45:
                    timeline[d.isoformat()] += 1

        return {
            "mode": self.mode,
            "today": today.isoformat(),
            "demo": {
                "start": self.demo.start.isoformat(), "playing": self.demo.playing,
                "tick_seconds": self.demo.tick_seconds, "day": (self.demo.today - self.demo.start).days,
                "iam_turnaround_days": self.demo.iam_turnaround_days,
            } if self.mode == "demo" else None,
            "next_run": self.next_run(),
            "schedule": f"{self.settings.schedule_hour:02d}:{self.settings.schedule_minute:02d} {self.settings.timezone}",
            "last_error": self.last_error,
            "source_error": source_error,
            "config": {
                "team": self.config.team.members,
                "lead_days": lead,
                "skip_weekends": self.config.ticket.skip_weekends,
                "catalog_item": self.config.ticket.catalog_item_name,
                "assignment_group": self.config.ticket.assignment_group,
                "opened_by": self.config.ticket.opened_by,
                "excluded_patterns": self.config.eligibility.exclude_account_patterns,
                "profiles": [
                    {"name": p.short_description, "timing": self.config.timing_notes[p.timing],
                     "requested_for": p.requested_for}
                    for p in [*self.config.profiles, self.config.default_profile]
                ],
            },
            "kpis": {
                "monitored": len(team),
                "upcoming": counts["upcoming"] + counts["due_now"],
                "open_tickets": len(open_t),
                "completed_tickets": len(done_t),
                "passwords_reset": sum(len(t.accounts) for t in done_t),
                "tickets_raised": len(tickets),
                "failures": sum(r.failed for r in runs),
                "excluded": counts["excluded"] + counts["other_team"],
                "data_errors": data_errors,
                "minutes_saved": len(tickets) * MANUAL_MINUTES_PER_TICKET,
                "minutes_per_ticket": MANUAL_MINUTES_PER_TICKET,
                "expired": sum(1 for a in team if a["days"] is not None and a["days"] < 0 and a["status"] != "ticket_open"),
            },
            "pipeline": {
                "listed": len(accounts),
                "team": len(team),
                "due": counts["due_now"] + counts["ticket_open"],
                "raised": len(tickets),
                "completed": len(done_t),
                "list_updated": len(done_t),
            },
            "accounts": accounts,
            "tickets": [
                {
                    "ritm": t.ritm_number, "request": t.request_number, "title": t.short_description,
                    "accounts": [a for a, _ in t.accounts], "expires": t.expiration_date.isoformat(),
                    "due": t.due_date.isoformat() if t.due_date else None,
                    "raised": t.raised_on.isoformat() if t.raised_on else None,
                    "closed": t.closed_on.isoformat() if t.closed_on else None,
                    "state": t.close_state or "Open", "notes": t.close_notes,
                    "requested_for": t.requested_for,
                }
                for t in tickets
            ],
            "timeline": sorted(timeline.items()),
            "events": [
                {"at": e.created_at.isoformat(), "day": e.as_of.isoformat(), "level": e.level,
                 "kind": e.kind, "message": e.message, "id": e.id}
                for e in self.store.events(limit=60)
            ],
            "notifications": [
                {"id": n.id, "day": n.as_of.isoformat(), "to": n.recipients, "subject": n.subject, "body": n.body}
                for n in self.store.notifications(limit=30)
            ],
            "runs": [
                {"day": r.as_of.isoformat(), "at": r.started_at.isoformat(), "trigger": r.trigger,
                 "raised": r.raised, "closed": r.closed, "failed": r.failed, "skipped": r.skipped, "ok": r.ok}
                for r in runs
            ],
        }


def _account_status(ev, ticket, lead_days: int) -> tuple[str, str]:
    if ev.reason is SkipReason.INACTIVE:
        return "inactive", ev.detail
    if ev.reason is SkipReason.EXCLUDED:
        return "excluded", "excluded account pattern"
    if ev.reason is SkipReason.NOT_TEAM:
        return "other_team", ev.detail
    if ev.reason is SkipReason.STALE:
        return "stale", ev.detail
    if ticket is not None:
        return ("ticket_open", "waiting for IAM") if ticket.is_open else ("ticket_open", f"IAM: {ticket.close_state}")
    if ev.due:
        return "due_now", "ticket goes out on the next run"
    days_to_ticket = ev.days_to_expiry - lead_days
    if days_to_ticket <= 7:
        return "upcoming", f"ticket on {ev.ticket_date:%d %b}"
    return "healthy", f"ticket on {ev.ticket_date:%d %b}"


class _NullNotifier:
    """The control center records notifications in the store (outbox) instead of report files."""

    def notify(self, report) -> None:  # noqa: D401
        return None
