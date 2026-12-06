"""Command line: python -m password_expiry <command>

  run       raise tickets that are due (use --as-of to simulate a date, --dry-run to preview)
  preview   same as: run --dry-run
  history   show the ticket log
  schedule  run daily in the foreground (POC only)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .bootstrap import build_service, today_in
from .engine import AutomationEngine
from .reporting import format_report
from .scheduler import run_scheduler
from .settings import Settings
from .store import TicketStore


def _settings(args: argparse.Namespace) -> Settings:
    overrides = {}
    if getattr(args, "accounts_file", None):
        overrides["accounts_file"] = Path(args.accounts_file)
    if getattr(args, "config", None):
        overrides["config_path"] = Path(args.config)
    return Settings(**overrides)


def _cmd_run(args: argparse.Namespace, *, dry_run: bool) -> int:
    settings = _settings(args)
    as_of = args.as_of or today_in(settings.timezone)
    report = AutomationEngine(build_service(settings)).cycle(as_of, trigger="manual-cli", dry_run=dry_run).report
    print(format_report(report, include_skipped=not args.hide_skipped))
    logging.getLogger("password_expiry.cli").info(
        "Run %s finished: %d raised, %d previewed, %d failed, %d skipped",
        as_of.isoformat(), len(report.submitted), len(report.previews), len(report.failed), len(report.skipped),
    )
    return 0 if report.ok else 1


def _cmd_history(args: argparse.Namespace) -> int:
    store = TicketStore.from_url(_settings(args).database_url)
    entries = store.history(limit=args.limit)
    if not entries:
        print("Ticket log is empty.")
        return 0
    print(f"{'created (UTC)':<20} {'status':<10} {'ritm':<12} {'expires':<11} account")
    for e in entries:
        print(
            f"{e.created_at:%Y-%m-%d %H:%M:%S}  {e.status:<10} {e.ritm_number or '-':<12} "
            f"{e.expiration_date.isoformat():<11} {e.domain}\\{e.account_name}"
            + (f"  error: {e.error}" if e.error else "")
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="password-expiry", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--accounts-file", help="override PWEXP_ACCOUNTS_FILE")
        p.add_argument("--config", help="override PWEXP_CONFIG_PATH")

    for name, help_text in (("run", "raise due tickets"), ("preview", "show tickets without submitting")):
        p = sub.add_parser(name, help=help_text)
        add_common(p)
        p.add_argument("--as-of", type=date.fromisoformat, help="pretend today is YYYY-MM-DD")
        p.add_argument("--hide-skipped", action="store_true", help="do not list skipped accounts")
        if name == "run":
            p.add_argument("--dry-run", action="store_true", help="preview only")

    p = sub.add_parser("history", help="show the ticket log")
    add_common(p)
    p.add_argument("--limit", type=int, default=50)

    p = sub.add_parser("schedule", help="run daily in the foreground")
    add_common(p)
    p.add_argument("--run-now", action="store_true", help="also run once immediately")
    return parser


def _ensure_streams() -> None:
    """pythonw.exe (used by the scheduled task, no console) has no stdout/stderr."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    # Windows consoles may not be UTF-8; never crash on printing.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")


def _configure_logging(verbose: bool, log_file: Path | None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(log_file, maxBytes=1_000_000, backupCount=5, encoding="utf-8"))
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    _ensure_streams()
    args = build_parser().parse_args(argv)
    _configure_logging(args.verbose, _settings(args).log_file)
    log = logging.getLogger("password_expiry.cli")
    log.info("Command: %s", " ".join(sys.argv[1:] if argv is None else argv))

    try:
        return _dispatch(args)
    except Exception:
        log.exception("Run aborted")
        return 1


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "run":
        return _cmd_run(args, dry_run=args.dry_run)
    if args.command == "preview":
        return _cmd_run(args, dry_run=True)
    if args.command == "history":
        return _cmd_history(args)
    if args.command == "schedule":
        run_scheduler(_settings(args), run_now=args.run_now)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
