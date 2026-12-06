"""Sample 'Account Maintenance' list (stand-in for the SharePoint list).

build_rows(demo)       fixed scenarios relative to a demo date (see scripts/generate_sample_data.py)
build_story_rows(start) the same scenarios laid out as a story that unfolds day by day from
                       `start` in the control center's demo mode, plus a missed-notification
                       account that needs a catch-up ticket on day one.
"""


from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

HEADERS = [
    "Account Name",
    "Domain",
    "Status",
    "Last Reset",
    "Password Policy Expiration",
    "Expiration Date",
    "Owner",
    "Description",
]
POLICY_DAYS = 90
DOC = "https://kb.example.com/sites/AppSupportKB/Docs"


def build_rows(demo: date) -> list[list]:
    def row(name, expiry_offset, owners, description, status="Active", domain="CORP", blank_dates=False):
        if blank_dates:
            return [name, domain, status, None, f"{POLICY_DAYS} days", None, owners, description]
        expiry = demo + timedelta(days=expiry_offset)
        last_reset = expiry - timedelta(days=POLICY_DAYS)
        return [name, domain, status, last_reset, f"{POLICY_DAYS} days", expiry, owners, description]

    team = "Jinky Merenciano; Tiwari Ravikant"
    rows = [
        row(
            f"svc_kana_le{i:02d}",
            5,
            team,
            f"Doc: {DOC}/KANA.docx | Last reset: RITM3865160 | POC: Jinky Merenciano | KANA L&E chat platform",
        )
        for i in range(1, 11)
    ]
    rows += [
        row(
            f"svc_ssis_etl{i:02d}",
            5,
            "Tiwari Ravikant",
            f"Doc: {DOC}/SSIS.docx | Last reset: RITM3790012 | POC: Tiwari Ravikant | ETL and Reporting Processes (SSIS)",
        )
        for i in (1, 2)
    ]
    rows += [
        row("svc_ssis_etl03", 12, "Tiwari Ravikant", "ETL and Reporting Processes (SSIS) | Last reset: RITM3801177"),
        row("svc_report_api01", 2, "Jinky Merenciano", f"Doc: {DOC}/ReportAPI.docx | Last reset: RITM3777210 | POC: Jinky Merenciano | Reporting API"),
        row("SQL_SVR_DCSTWSQL01", 3, "Kristine Vinarao", "Database team SQL Server service account"),
        row("SQL_SVR_DCSTWSQL02", 3, "Kristine Vinarao; Jinky Merenciano", "Database team SQL Server service account"),
        row("svc_legacy_ftp01", 4, "Jinky Merenciano", "Decommissioned FTP integration", status="Disabled"),
        row("svc_kana_le11", 40, team, "KANA L&E chat platform | Last reset: RITM3899001"),
        row("svc_missing_dates", 0, "Jinky Merenciano", "Row with missing dates (data quality check)", blank_dates=True),
    ]
    return rows


def write_workbook(path: Path, demo: date, *, story: bool = False) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Account Maintenance"
    ws.append(HEADERS)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2F6F4F")
    for r in (build_story_rows(demo) if story else build_rows(demo)):
        ws.append(r)
    for col in (4, 6):  # date columns
        for cell in ws.iter_cols(min_col=col, max_col=col, min_row=2):
            for c in cell:
                c.number_format = "mm/dd/yyyy"
    widths = [22, 9, 10, 12, 16, 15, 28, 95]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def build_story_rows(start: date) -> list[list]:
    """Demo story from `start`: day 0 catch-up, then tickets on ~day 2, 5 and 12 as accounts reach T-5."""
    rows = build_rows(start + timedelta(days=5))
    expiry = start + timedelta(days=2)
    rows.insert(
        0,
        [
            "svc_batch_sched01", "CORP", "Active", expiry - timedelta(days=POLICY_DAYS), f"{POLICY_DAYS} days",
            expiry, "Jinky Merenciano",
            f"Doc: {DOC}/BatchScheduler.docx | Last reset: RITM3712045 | POC: Jinky Merenciano | Batch scheduler "
            "(SharePoint alert was missed)",
        ],
    )
    return rows
