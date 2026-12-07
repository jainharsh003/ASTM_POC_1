"""Command line: python -m password_expiry <command>

  run        one run (run date from config, or --run-date); --dry-run creates no tickets
  simulate   consecutive daily runs: --days N from the run date (multi-run results)
  history    tickets created so far
  schedule   run daily in the foreground (real scheduling: see control_center / Task Scheduler)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .bootstrap import build_job, resolve_run_date
from .models import Outcome
from .reporting import format_console
from .settings import Settings


def _ensure_streams() -> None:
    """pythonw.exe (Task Scheduler, no console) has no stdout/stderr."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")


def configure_logging(log_file: Path | None, verbose: bool = False) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, handlers=handlers, force=True,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _settings(args: argparse.Namespace) -> Settings:
    overrides = {}
    if getattr(args, "config", None):
        overrides["config_path"] = Path(args.config)
    if getattr(args, "accounts", None):
        overrides["accounts_file"] = Path(args.accounts)
    return Settings(**overrides)


def cmd_run(args: argparse.Namespace) -> int:
    job = build_job(_settings(args))
    report = job.run(resolve_run_date(job.config, args.run_date), dry_run=args.dry_run, trigger="manual-cli")
    print(format_console(report, verbose=not args.quiet))
    return 0 if report.ok else 1


def cmd_simulate(args: argparse.Namespace) -> int:
    job = build_job(_settings(args))
    start = resolve_run_date(job.config, args.run_date)
    print(f"{'run date':<12}{'created':>8}{'dupes':>7}{'failed':>8}{'window':>8}  tickets")
    ok = True
    for i in range(args.days):
        report = job.run(start + timedelta(days=i), trigger="simulate")
        created = report.by_outcome(Outcome.TICKET_CREATED)
        c = report.counts
        in_window = sum(c.get(o.value, 0) for o in (Outcome.TICKET_CREATED, Outcome.DUPLICATE_OPEN_TICKET,
                                                    Outcome.TICKET_FAILED))
        print(f"{report.run_date.isoformat():<12}{len(created):>8}{c.get(Outcome.DUPLICATE_OPEN_TICKET.value, 0):>7}"
              f"{c.get(Outcome.TICKET_FAILED.value, 0):>8}{in_window:>8}  "
              + ", ".join(f"{r.ticket_number} {r.priority} {r.account_name}" for r in created))
        ok = ok and report.ok
    return 0 if ok else 1


def cmd_history(args: argparse.Namespace) -> int:
    job = build_job(_settings(args))
    tickets = job.store.tickets(limit=args.limit)
    if not tickets:
        print("No tickets created yet.")
    for t in tickets:
        print(f"{t.run_date}  {t.number:<11} {t.priority or '':<3} {t.account_name:<22} expires {t.expiry_date} "
              f"({t.days_left}d)  {t.assignment_group}  {' '.join(t.flags)}")
    return 0


def cmd_schedule(args: argparse.Namespace) -> int:
    from .scheduler import run_scheduler

    run_scheduler(_settings(args), run_now=args.run_now)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="password-expiry", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--config", help="config file (default config/password_expiry.yaml)")
        p.add_argument("--accounts", help="override the account source file")

    p = sub.add_parser("run", help="one run")
    common(p)
    p.add_argument("--run-date", type=date.fromisoformat, help="override config run.run_date (YYYY-MM-DD)")
    p.add_argument("--dry-run", action="store_true", help="evaluate and report, create no tickets")
    p.add_argument("--quiet", action="store_true", help="summary only")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("simulate", help="consecutive daily runs")
    common(p)
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--run-date", type=date.fromisoformat, help="first day (default: config run date)")
    p.set_defaults(func=cmd_simulate)

    p = sub.add_parser("history", help="tickets created")
    common(p)
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("schedule", help="daily scheduler in the foreground")
    common(p)
    p.add_argument("--run-now", action="store_true")
    p.set_defaults(func=cmd_schedule)
    return parser


def main(argv: list[str] | None = None) -> int:
    _ensure_streams()
    args = build_parser().parse_args(argv)
    from .config import load_config

    try:
        log_file = load_config(_settings(args).config_path).output.log_file
    except Exception:  # config errors are reported by the command itself
        log_file = None
    configure_logging(log_file, args.verbose)
    try:
        return args.func(args)
    except Exception:
        logging.getLogger("password_expiry.cli").exception("Command failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
