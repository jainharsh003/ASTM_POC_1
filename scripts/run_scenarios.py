"""Runs the brief's test scenarios end to end and writes the evidence to docs/TEST_EVIDENCE.md.

  python scripts/run_scenarios.py

Uses the real job, an in-process mock ticketing system seeded with IAM0001001 (open) and IAM0000950
(closed), and a scratch folder under outputs/evidence/. Nothing outside that folder is changed.
Exit code 0 when every check passes.
"""

from __future__ import annotations

import shutil
import sys
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from password_expiry.models import Outcome  # noqa: E402
from synthetic_data import (  # noqa: E402
    DATA_QUALITY, RUN_DATE, SCENARIOS, random_accounts, scenario_rows, set_password_last_set, write_csv,
)
from synthetic_data.harness import build_harness  # noqa: E402

EVIDENCE = ROOT / "outputs" / "evidence"
DOC = ROOT / "docs" / "TEST_EVIDENCE.md"
LABEL = {
    "ticket_created": "Ticket created", "skipped_duplicate": "Skipped (open ticket)",
    "no_ticket_outside_window": "No ticket", "excluded_disabled": "Listed, no ticket (disabled)",
    "excluded_password_never_expires": "Listed for audit, no ticket", "data_error": "Data error (warning)",
    "ignored_outside_ou": "Ignored (outside OU)",
}

checks: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> bool:
    checks.append((name, ok))
    return ok


def mark(ok: bool) -> str:
    return "PASS" if ok else "**FAIL**"


def fresh(name: str, rows: list[dict]):
    folder = EVIDENCE / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    return build_harness(folder, write_csv(folder / "accounts.csv", rows))


# ------------------------------------------------------------------------------------------------

def scenario_section(out: list[str]) -> None:
    h = fresh("scenarios", scenario_rows())
    report = h.job.run(RUN_DATE, trigger="evidence")
    by_name = {}
    for r in report.results:
        by_name.setdefault(r.account_name, r)

    out += ["## 1. Scenario accounts (brief 3.3), run date 2026-12-07", "",
            "| Account | Expected (brief) | Expiry | Days left | Actual | Priority | Group | Ticket | Result |",
            "|---|---|---|---|---|---|---|---|---|"]
    for _, exp in SCENARIOS:
        r = by_name[exp.account_name]
        ok = (r.outcome.value == exp.outcome and r.priority == exp.priority and r.days_left == exp.days_left
              and (exp.expiry_date is None or str(r.expiry_date) == exp.expiry_date)
              and tuple(f.value for f in r.flags) == exp.flags
              and (exp.group is None or r.assignment_group == exp.group)
              and (exp.ticket is None or r.ticket_number == exp.ticket)
              and ((r.ticket_number is not None) == (exp.outcome in ("ticket_created", "skipped_duplicate"))))
        check(f"3.3 {exp.account_name}", ok)
        flags = f" [{', '.join(f.value for f in r.flags)}]" if r.flags else ""
        out.append(f"| {exp.account_name} | {exp.doc_text} | {r.expiry_date or '-'} | "
                   f"{r.days_left if r.days_left is not None else '-'} | {LABEL[r.outcome.value]}{flags} | "
                   f"{r.priority or '-'} | {r.assignment_group or '-'} | {r.ticket_number or '-'} | {mark(ok)} |")

    created = report.by_outcome(Outcome.TICKET_CREATED)
    one_each = len({r.account_name for r in created}) == len(created) == 5
    check("exactly one ticket per flagged account", one_each)
    out += ["", f"Tickets created: {len(created)} (expected 5, one per flagged account): {mark(one_each)}  ",
            f"Owner notifications sent: {len(report.notifications)} (expected 5): "
            f"{mark(check('one notification per ticket', len(report.notifications) == 5))}  ",
            f"Run report: `{Path(report.report_html).relative_to(ROOT)}` and `.csv`", ""]

    # data quality
    out += ["## 2. Data-quality cases (logged as warnings, run continues)", "",
            "| Row | Expected outcome | Actual | Warning logged | Result |", "|---|---|---|---|---|"]
    dq_results = report.results[len(SCENARIOS):]
    for (row, expected, must_mention), r in zip(DATA_QUALITY, dq_results, strict=True):
        warned = [w for w in report.warnings if w.startswith(row["account_name"]) and must_mention in w]
        ok = r.outcome.value == expected and bool(warned)
        check(f"data quality {row['account_name']}", ok)
        out.append(f"| {row['account_name']} | {LABEL[expected]} | {LABEL[r.outcome.value]} | "
                   f"{warned[0] if warned else '(none)'} | {mark(ok)} |")
    out += ["", f"Run completed with {len(report.warnings)} warnings and no crash: "
            f"{mark(check('run completes despite bad data', report.error is None))}", ""]

    # ticket content
    ticket = next(t for t in h.mock.tickets if t.get("correlation_id") == "svc_ftp_transfer_2026-12-05")
    required = ["short_description", "category", "assignment_group", "priority", "u_requested_for",
                "description", "correlation_id"]
    content_ok = (ticket["short_description"] ==
                  "Password reset required – service account svc_ftp_transfer expires on 2026-12-05"
                  and ticket["category"] == "IAM > Service Account > Password Reset"
                  and "Auto-generated by service account expiry automation" in ticket["description"]
                  and all(ticket.get(f) for f in required))
    check("ticket fields complete (brief 3.4)", content_ok)
    out += ["## 3. Ticket content (brief 3.4): IAM ticket for svc_ftp_transfer as stored in the mock", "",
            "| Field | Value |", "|---|---|"]
    for f in required:
        value = str(ticket.get(f, "")).replace("\n", "<br>")
        out.append(f"| {f} | {value} |")
    out += ["", f"All required fields filled and wording as specified: {mark(content_ok)}", ""]

    # secrets
    secret = h.job.config.ticketing.password.get_secret_value()
    haystacks = [str(t) for t in h.mock.tickets] + [n.body + n.subject for n in report.notifications]
    haystacks += [p.read_text(encoding="utf-8") for p in (h.workdir / "reports").glob("*")]
    haystacks += [p.read_text(encoding="utf-8") for p in (h.workdir / "mailbox").glob("*.eml")]
    log_file = ROOT / "outputs" / "logs" / "password_expiry.log"
    if log_file.exists():
        haystacks.append(log_file.read_text(encoding="utf-8", errors="replace"))
    no_secret = not any(secret in text for text in haystacks)
    check("no credentials in tickets, reports, mails, logs", no_secret)
    out += ["## 4. No passwords or secrets", "",
            f"Searched {len(haystacks)} artefacts (tickets, notifications, mailbox files, reports, log) for the "
            f"configured ticketing password: {'not found' if no_secret else 'FOUND'}: {mark(no_secret)}", ""]

    # same-day rerun
    again = h.job.run(RUN_DATE, trigger="evidence-rerun")
    rerun_ok = not again.by_outcome(Outcome.TICKET_CREATED) and len(again.by_outcome(Outcome.DUPLICATE_OPEN_TICKET)) == 6
    check("rerun same day creates no duplicates", rerun_ok)
    out += ["## 5. Duplicate prevention: second run on the same day", "",
            f"Created: {len(again.by_outcome(Outcome.TICKET_CREATED))} (expected 0), skipped as duplicates: "
            f"{len(again.by_outcome(Outcome.DUPLICATE_OPEN_TICKET))} (expected 6): {mark(rerun_ok)}", ""]


# ------------------------------------------------------------------------------------------------

# Simulated IAM actions before each day's run: (account, reset_password)
IAM_ACTIONS = {
    date(2026, 12, 9): [("svc_sql_reporting", True), ("svc_ftp_transfer", True)],
    date(2026, 12, 10): [("svc_backup_agent", False)],   # closed without the password being changed
}
EXPECTED_CREATED = {
    date(2026, 12, 7): {"svc_crm_sync", "svc_monitoring", "svc_backup_agent", "svc_sql_reporting", "svc_ftp_transfer"},
    date(2026, 12, 10): {"svc_backup_agent"},
    date(2026, 12, 13): {"svc_payroll_batch"},
}


def multi_run_section(out: list[str]) -> None:
    h = fresh("multi_run", scenario_rows(data_quality=False))
    out += ["## 6. Multiple runs: consecutive days 2026-12-07 to 2026-12-15", "",
            "IAM is simulated between runs: on 12-09 it resolves the svc_sql_reporting and svc_ftp_transfer "
            "tickets and resets both passwords (password_last_set updated in the export); on 12-10 it closes the "
            "svc_backup_agent ticket **without** a reset, so the next run must raise a new ticket (closed tickets "
            "do not block). svc_payroll_batch enters the 14-day window on 12-13.", "",
            "| Run date | IAM activity before run | Created | Skipped (open) | In window | Expected new | Result |",
            "|---|---|---|---|---|---|---|"]
    day = RUN_DATE
    while day <= date(2026, 12, 15):
        activity = []
        for account, reset in IAM_ACTIONS.get(day, []):
            for t in h.mock.tickets:
                if t.get("active") and t.get("correlation_id", "").startswith(account + "_"):
                    h.mock.resolve(t["sys_id"])
                    activity.append(f"{t['number']} resolved" + (" + password reset" if reset else " (no reset)"))
            if reset:
                set_password_last_set(h.accounts, account, day)
        report = h.job.run(day, trigger="evidence-multi")
        created = report.by_outcome(Outcome.TICKET_CREATED)
        dupes = report.by_outcome(Outcome.DUPLICATE_OPEN_TICKET)
        names = {r.account_name for r in created}
        ok = names == EXPECTED_CREATED.get(day, set()) and report.ok
        check(f"multi-run {day}", ok)
        out.append(f"| {day} | {'; '.join(activity) or '-'} | "
                   f"{', '.join(f'{r.ticket_number} {r.priority} {r.account_name}' for r in created) or '0'} | "
                   f"{len(dupes)} | {len(created) + len(dupes)} | "
                   f"{', '.join(sorted(EXPECTED_CREATED.get(day, set()))) or 'none'} | {mark(ok)} |")
        day += timedelta(days=1)
    total = len(h.job.store.tickets(limit=1000))
    out += ["", f"Tickets raised over 9 runs: {total} (7 expected: 5 on day 1, the re-raise of svc_backup_agent, "
            f"svc_payroll_batch): {mark(check('multi-run ticket total', total == 7))}", ""]


def volume_section(out: list[str]) -> None:
    rows = random_accounts(500, RUN_DATE, seed=7)
    h = fresh("volume", rows)
    started = time.perf_counter()
    report = h.job.run(RUN_DATE, trigger="evidence-volume")
    seconds = time.perf_counter() - started
    created = report.by_outcome(Outcome.TICKET_CREATED)
    in_window = [r for r in report.results if r.days_left is not None and r.days_left <= 14
                 and r.outcome not in (Outcome.EXCLUDED_DISABLED,)]
    ok = (len(created) == len(in_window) and len({r.correlation_id for r in created}) == len(created)
          and report.ok and seconds < 60)
    check("volume 500 accounts", ok)
    second = h.job.run(RUN_DATE, trigger="evidence-volume-rerun")
    ok2 = not second.by_outcome(Outcome.TICKET_CREATED)
    check("volume rerun no duplicates", ok2)
    c = report.counts
    out += ["## 7. Volume: 500 random synthetic accounts", "",
            f"- Accounts: {len(report.results)}; in window: {len(in_window)}; tickets created: {len(created)}; "
            f"disabled: {c.get('excluded_disabled', 0)}; never expires: {c.get('excluded_password_never_expires', 0)}; "
            f"no owner (default group): {sum(1 for r in created if r.assignment_group == h.job.config.ticketing.default_group)}",
            f"- Run time: {seconds:.1f} s (including ticket creation and notifications): {mark(ok)}",
            f"- Rerun the same day: {len(second.by_outcome(Outcome.TICKET_CREATED))} created, "
            f"{len(second.by_outcome(Outcome.DUPLICATE_OPEN_TICKET))} skipped as duplicates: {mark(ok2)}", ""]


def main() -> int:
    out: list[str] = []
    scenario_section(out)
    multi_run_section(out)
    volume_section(out)
    passed = sum(ok for _, ok in checks)
    header = ["# Test evidence: service account password expiry POC", "",
              "Generated by `python scripts/run_scenarios.py` (synthetic data and mock systems only). "
              "Actual results are produced by the real job; expected results are taken from the brief.", "",
              f"**{passed} of {len(checks)} checks passed.**", ""]
    DOC.parent.mkdir(parents=True, exist_ok=True)
    DOC.write_text("\n".join(header + out) + "\n", encoding="utf-8")
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print(f"\n{passed}/{len(checks)} checks passed. Evidence: {DOC.relative_to(ROOT)}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
