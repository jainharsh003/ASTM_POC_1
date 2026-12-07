"""Synthetic test data (brief sections 3.2-3.5). Made-up names, example.com / example.local only.

  SCENARIOS          the 10 scenario accounts of section 3.3, with the expected result for 2026-12-07
  DATA_QUALITY       rows that must be logged as warnings without stopping the run
  EXISTING_TICKETS   mock tickets already in the ticketing system (section 3.5)
  random_accounts()  200-500 random accounts for volume testing
"""

from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

RUN_DATE = date(2026, 12, 7)
DOMAIN = "corp.example.local"
SA_OU = "OU=ServiceAccounts,DC=corp,DC=example,DC=local"
FIELDS = ["account_name", "domain", "ou", "description", "application", "server", "owner_name", "owner_email",
          "password_last_set", "password_never_expires", "enabled"]


def _row(name: str, last_set: str, *, app: str, server: str, owner: str | None, email: str | None,
         ou: str = SA_OU, never_expires: bool = False, enabled: bool = True, description: str = "") -> dict:
    return {
        "account_name": name, "domain": DOMAIN, "ou": ou,
        "description": description or f"Service account for {app}", "application": app, "server": server,
        "owner_name": owner or "", "owner_email": email or "", "password_last_set": last_set,
        "password_never_expires": str(never_expires).lower(), "enabled": str(enabled).lower(),
    }


@dataclass(frozen=True)
class Expected:
    """Expected result on RUN_DATE (section 3.3)."""

    account_name: str
    expiry_date: str | None
    days_left: int | None
    outcome: str                 # Outcome value
    priority: str | None = None
    ticket: str | None = None    # existing ticket number for duplicates
    flags: tuple[str, ...] = ()
    group: str | None = None
    doc_text: str = ""           # wording of the brief, for the evidence table


IAM = "IAM-Operations"
UNASSIGNED = "IAM-ServiceAccounts-Unassigned"

SCENARIOS: list[tuple[dict, Expected]] = [
    (_row("svc_web_api", "2026-11-07", app="Customer Web API", server="web01.corp.example.local",
          owner="Jordan Fenwick", email="jordan.fenwick@example.com"),
     Expected("svc_web_api", "2027-02-05", 60, "no_ticket_outside_window", doc_text="60 days left, no ticket")),
    (_row("svc_payroll_batch", "2026-09-28", app="Payroll Batch", server="batch02.corp.example.local",
          owner="Casey Marlowe", email="casey.marlowe@example.com"),
     Expected("svc_payroll_batch", "2026-12-27", 20, "no_ticket_outside_window", doc_text="20 days left, no ticket")),
    (_row("svc_crm_sync", "2026-09-22", app="CRM Sync", server="app03.corp.example.local",
          owner="Riley Ashdown", email="riley.ashdown@example.com"),
     Expected("svc_crm_sync", "2026-12-21", 14, "ticket_created", "P4", group=IAM, doc_text="14 days left, P4")),
    (_row("svc_monitoring", "2026-09-18", app="Monitoring Agent", server="mon01.corp.example.local",
          owner=None, email=None),
     Expected("svc_monitoring", "2026-12-17", 10, "ticket_created", "P4", flags=("NO_OWNER",), group=UNASSIGNED,
              doc_text="10 days left, no owner: P4 to default group, flagged")),
    (_row("svc_backup_agent", "2026-09-15", app="Backup Agent", server="bkp01.corp.example.local",
          owner="Morgan Tallis", email="morgan.tallis@example.com"),
     Expected("svc_backup_agent", "2026-12-14", 7, "ticket_created", "P3", group=IAM,
              doc_text="7 days left, P3 (closed ticket IAM0000950 does not block)")),
    (_row("svc_hr_interface", "2026-09-14", app="HR Interface", server="hr02.corp.example.local",
          owner="Quinn Holloway", email="quinn.holloway@example.com"),
     Expected("svc_hr_interface", "2026-12-13", 6, "skipped_duplicate", "P3", ticket="IAM0001001", group=IAM,
              doc_text="6 days left, open ticket IAM0001001: skipped as duplicate")),
    (_row("svc_old_portal", "2026-09-13", app="Legacy Portal", server="web09.corp.example.local",
          owner="Taylor Brennick", email="taylor.brennick@example.com", enabled=False),
     Expected("svc_old_portal", "2026-12-12", 5, "excluded_disabled", doc_text="5 days left, disabled: listed, no ticket")),
    (_row("svc_sql_reporting", "2026-09-11", app="SQL Reporting", server="sql04.corp.example.local",
          owner="Sam Okafor-Reyes", email="sam.okafor-reyes@example.com"),
     Expected("svc_sql_reporting", "2026-12-10", 3, "ticket_created", "P2", group=IAM, doc_text="3 days left, P2")),
    (_row("svc_ftp_transfer", "2026-09-06", app="FTP Transfer", server="ftp01.corp.example.local",
          owner="Avery Lindqvist", email="avery.lindqvist@example.com"),
     Expected("svc_ftp_transfer", "2026-12-05", -2, "ticket_created", "P1", flags=("EXPIRED",), group=IAM,
              doc_text="expired 2 days ago, P1, highlighted")),
    (_row("svc_legacy_app", "2024-03-15", app="Legacy App", server="leg01.corp.example.local",
          owner="Drew Castellan", email="drew.castellan@example.com", never_expires=True),
     Expected("svc_legacy_app", None, None, "excluded_password_never_expires",
              doc_text="password never expires: listed for audit, no ticket")),
]

DATA_QUALITY: list[tuple[dict, str, str]] = [  # row, expected outcome, warning must mention
    (_row("svc_missing_date", "", app="Print Spooler", server="prt01.corp.example.local",
          owner="Harper Quill", email="harper.quill@example.com"),
     "data_error", "missing password_last_set"),
    (_row("svc_bad_date_format", "07/09/2026", app="Report Export", server="rpt02.corp.example.local",
          owner="Rowan Ellery", email="rowan.ellery@example.com"),
     "data_error", "invalid date format"),
    (_row("svc_crm_sync", "2026-10-30", app="CRM Sync (duplicate row)", server="app03.corp.example.local",
          owner="Riley Ashdown", email="riley.ashdown@example.com"),
     "data_error", "duplicate account_name"),
    (_row("svc_bad_owner_email", "2026-11-20", app="Ticket Bridge", server="app07.corp.example.local",
          owner="Dana Vale", email="dana.vale(at)example.com"),
     "no_ticket_outside_window", "invalid owner email"),
    (_row("svc_outside_ou", "2026-09-10", app="Kiosk", server="ws-kiosk01.corp.example.local",
          owner="Ellis Brandt", email="ellis.brandt@example.com", ou="OU=Workstations,DC=corp,DC=example,DC=local"),
     "ignored_outside_ou", "outside"),
]

FOOTER = "Auto-generated by service account expiry automation"


def _seed_ticket(number: str, state: str, priority: str, account: str, app: str, server: str, owner: str,
                 email: str, last_set: str, expiry: str, days_left: int, opened: str, closed: str = "") -> dict:
    description = "\n".join([
        f"Account:            {account}",
        f"Domain:             {DOMAIN}",
        f"Application:        {app}",
        f"Server:             {server}",
        f"Password last set:  {last_set}",
        f"Expiry date:        {expiry}  (password last set + 90 days)",
        f"Ticket window:      from {(date.fromisoformat(expiry) - timedelta(days=14)).isoformat()}  (14 days before expiry)",
        f"Days left:          {days_left}",
        f"Priority:           P{priority}",
        f"Owner:              {owner} <{email}>",
        "",
        f"Correlation ID:     {account}_{expiry}",
        "",
        FOOTER,
    ]) + "\n"
    return {
        "number": number, "state": state, "priority": priority, "assignment_group": IAM,
        "category": "IAM > Service Account > Password Reset",
        "short_description": f"Password reset required – service account {account} expires on {expiry}",
        "description": description,
        "u_requested_for": f"{owner} <{email}>", "u_requested_for_email": email,
        "u_service_account": account, "u_domain": DOMAIN, "u_ou": SA_OU, "u_application": app,
        "u_server": server, "u_account_description": f"Service account for {app}",
        "u_password_last_set": last_set, "u_expiry_date": expiry, "u_days_left": str(days_left),
        "u_ticket_window_start": (date.fromisoformat(expiry) - timedelta(days=14)).isoformat(),
        "u_max_password_age_days": "90",
        "correlation_id": f"{account}_{expiry}", "opened_at": opened, "closed_at": closed,
        "close_notes": "Password reset completed by IAM." if closed else "",
    }


# Tickets already in the ticketing system before the first run (brief 3.5).
EXISTING_TICKETS = [
    _seed_ticket("IAM0001001", "Open", "3", "svc_hr_interface", "HR Interface", "hr02.corp.example.local",
                 "Quinn Holloway", "quinn.holloway@example.com", "2026-09-14", "2026-12-13", 7,
                 "2026-12-06T12:00:00+00:00"),
    _seed_ticket("IAM0000950", "Closed", "4", "svc_backup_agent", "Backup Agent", "bkp01.corp.example.local",
                 "Morgan Tallis", "morgan.tallis@example.com", "2026-06-18", "2026-09-16", 10,
                 "2026-09-06T12:00:00+00:00", "2026-09-15T12:00:00+00:00"),
]

# --- random volume data -------------------------------------------------------------------------

_FIRST = ["Avery", "Blair", "Casey", "Dana", "Ellis", "Finley", "Harper", "Jordan", "Kendall", "Logan", "Morgan",
          "Noel", "Parker", "Quinn", "Reese", "Rowan", "Sage", "Taylor", "Wren", "Arden"]
_LAST = ["Ashdown", "Brennick", "Castellan", "Dunmore", "Ellery", "Fenwick", "Galloway", "Holloway", "Ingram",
         "Kestrel", "Lindqvist", "Marlowe", "Northcote", "Pembry", "Quill", "Ravensworth", "Tallis", "Vale",
         "Whitlock", "Yarrow"]
_APPS = ["billing", "crm", "etl", "hr", "intranet", "ledger", "mail", "monitor", "orders", "payroll", "portal",
         "reporting", "search", "sftp", "sql", "sync", "telemetry", "vault", "web", "workflow"]
_ROLES = ["api", "agent", "batch", "connector", "export", "import", "job", "reader", "service", "writer"]


def random_accounts(n: int, run_date: date = RUN_DATE, seed: int = 42) -> list[dict]:
    """n random service accounts. About 20-25% fall inside the 14-day window; a few are disabled,
    never-expire or have no owner."""
    rng = random.Random(seed)
    rows, used = [], set()
    while len(rows) < n:
        app, role = rng.choice(_APPS), rng.choice(_ROLES)
        name = f"svc_{app}_{role}{rng.randint(1, 99):02d}"
        if name in used:
            continue
        used.add(name)
        first, last = rng.choice(_FIRST), rng.choice(_LAST)
        no_owner = rng.random() < 0.04
        age = rng.randint(0, 100)
        rows.append(_row(
            name, (run_date - timedelta(days=age)).isoformat(),
            app=f"{app.title()} {role}", server=f"{app[:4]}{rng.randint(1, 30):02d}.{DOMAIN}",
            owner=None if no_owner else f"{first} {last}",
            email=None if no_owner else f"{first.lower()}.{last.lower()}@example.com",
            never_expires=rng.random() < 0.03, enabled=rng.random() > 0.05,
        ))
    return rows


def scenario_rows(*, data_quality: bool = True) -> list[dict]:
    rows = [row for row, _ in SCENARIOS]
    if data_quality:
        rows += [row for row, _, _ in DATA_QUALITY]
    return rows


def write_csv(path: str | Path, rows: list[dict]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_existing_tickets(path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(EXISTING_TICKETS, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def set_password_last_set(path: str | Path, account_name: str, new_date: date) -> bool:
    """Simulates IAM resetting the password: updates password_last_set in the CSV export."""
    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    changed = False
    for row in rows:
        if row["account_name"] == account_name and not changed:
            row["password_last_set"], changed = new_date.isoformat(), True
    if changed:
        write_csv(path, rows)
    return changed
