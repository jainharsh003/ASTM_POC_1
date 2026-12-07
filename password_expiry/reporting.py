"""Per-run summary report (brief action item 8): CSV + self-contained HTML, and console text."""

from __future__ import annotations

import csv
from datetime import datetime
from html import escape
from pathlib import Path

from .models import AccountResult, Flag, Outcome, RunReport

LABELS = {
    Outcome.TICKET_CREATED: "Ticket created",
    Outcome.WOULD_CREATE: "Would create ticket (dry run)",
    Outcome.TICKET_FAILED: "Ticket FAILED (retry next run)",
    Outcome.DUPLICATE_OPEN_TICKET: "Skipped: open ticket exists",
    Outcome.OUTSIDE_WINDOW: "No ticket: outside window",
    Outcome.EXCLUDED_DISABLED: "Excluded: disabled",
    Outcome.EXCLUDED_NEVER_EXPIRES: "Excluded: password never expires",
    Outcome.IGNORED_OUTSIDE_OU: "Ignored: outside service-account OU",
    Outcome.DATA_ERROR: "Data error",
}
ORDER = [Outcome.TICKET_FAILED, Outcome.TICKET_CREATED, Outcome.WOULD_CREATE, Outcome.DUPLICATE_OPEN_TICKET,
         Outcome.OUTSIDE_WINDOW, Outcome.EXCLUDED_DISABLED, Outcome.EXCLUDED_NEVER_EXPIRES,
         Outcome.IGNORED_OUTSIDE_OU, Outcome.DATA_ERROR]
CSV_COLUMNS = ["account_name", "domain", "application", "server", "owner_name", "owner_email", "password_last_set",
               "expiry_date", "days_left", "priority", "result", "ticket_number", "assignment_group",
               "correlation_id", "flags", "note"]


def _row(r: AccountResult) -> dict[str, str]:
    a = r.account
    expiry = r.expiry_date.isoformat() if r.expiry_date else ("Never" if a and a.password_never_expires else "")
    return {
        "account_name": r.account_name,
        "domain": a.domain if a else "",
        "application": a.application if a else "",
        "server": a.server if a else "",
        "owner_name": (a.owner_name or "") if a else "",
        "owner_email": ((a.owner_email or a.invalid_owner_email or "") if a else ""),
        "password_last_set": a.password_last_set.isoformat() if a and a.password_last_set else "",
        "expiry_date": expiry,
        "days_left": "" if r.days_left is None else str(r.days_left),
        "priority": r.priority or "",
        "result": LABELS.get(r.outcome, r.outcome.value),
        "ticket_number": r.ticket_number or "",
        "assignment_group": r.assignment_group or "",
        "correlation_id": r.correlation_id or "",
        "flags": " ".join(f.value for f in r.flags),
        "note": r.note,
    }


def write_reports(report: RunReport, reports_dir: Path) -> tuple[str, str]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = reports_dir / f"run-{report.run_date.isoformat()}-{stamp}{'-dryrun' if report.dry_run else ''}"
    csv_path, html_path = base.with_suffix(".csv"), base.with_suffix(".html")
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for r in report.results:
            writer.writerow(_row(r))
    html_path.write_text(render_html(report), encoding="utf-8")
    return str(csv_path), str(html_path)


def render_html(report: RunReport) -> str:
    counts = report.counts
    cards = "".join(
        f"<div class=card><b>{counts.get(o.value, 0)}</b><span>{escape(LABELS[o])}</span></div>"
        for o in ORDER if counts.get(o.value, 0) or o in (Outcome.TICKET_CREATED, Outcome.DUPLICATE_OPEN_TICKET)
    )
    rows = []
    for r in sorted(report.results, key=lambda r: (ORDER.index(r.outcome) if r.outcome in ORDER else 99,
                                                    r.days_left if r.days_left is not None else 9999)):
        d = _row(r)
        cls = " ".join(c for c in (
            "expired" if Flag.EXPIRED in r.flags else "",
            "noowner" if Flag.NO_OWNER in r.flags else "",
            "muted" if r.outcome in (Outcome.OUTSIDE_WINDOW, Outcome.IGNORED_OUTSIDE_OU) else "",
            "error" if r.outcome in (Outcome.DATA_ERROR, Outcome.TICKET_FAILED) else "",
        ) if c)
        rows.append(
            f"<tr class='{cls}'><td class=mono>{escape(d['account_name'])}</td><td>{escape(d['application'])}</td>"
            f"<td>{escape(d['owner_name'] or '-')}</td><td>{escape(d['password_last_set'])}</td>"
            f"<td>{escape(d['expiry_date'])}</td><td class=num>{escape(d['days_left'])}</td>"
            f"<td>{escape(d['priority'])}</td><td>{escape(d['result'])}</td><td class=mono>{escape(d['ticket_number'])}</td>"
            f"<td>{escape(d['assignment_group'])}</td><td>{escape(d['flags'])}</td><td>{escape(d['note'])}</td></tr>"
        )
    warnings = "".join(f"<li>{escape(w)}</li>" for w in report.warnings) or "<li>None</li>"
    mode = "DRY RUN (no tickets created)" if report.dry_run else "Live run"
    return f"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>Expiry run {report.run_date}</title>
<style>
:root{{--bg:#f6f7f9;--card:#fff;--fg:#17202b;--muted:#5f6b7a;--line:#e2e7ed;--bad:#b42318;--badbg:#fde4e1;--warnbg:#fff1d1}}
@media (prefers-color-scheme:dark){{:root{{--bg:#111418;--card:#1a1f26;--fg:#e5e9ee;--muted:#98a2b0;--line:#2a323c;--bad:#ff8b7f;--badbg:#3d1a17;--warnbg:#3a2d10}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,sans-serif}} main{{max-width:1300px;margin:0 auto;padding:20px 16px}}
h1{{font-size:20px;margin:0}} .sub{{color:var(--muted);margin:4px 0 16px}}
.cards{{display:flex;flex-wrap:wrap;gap:10px;margin-bottom:16px}} .card{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 14px;min-width:150px}}
.card b{{display:block;font-size:24px}} .card span{{color:var(--muted);font-size:12px}}
.wrap{{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:8px}}
table{{border-collapse:collapse;width:100%;font-size:13px}} th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{color:var(--muted);font-size:11.5px;text-transform:uppercase}} .mono{{font-family:ui-monospace,Consolas,monospace}} .num{{text-align:right}}
tr.expired td{{background:var(--badbg);color:var(--bad);font-weight:600}} tr.noowner td:nth-child(10){{background:var(--warnbg)}}
tr.muted td{{color:var(--muted)}} tr.error td:nth-child(8){{color:var(--bad);font-weight:600}}
td:nth-child(4),td:nth-child(5),td:nth-child(9){{white-space:nowrap}}
h2{{font-size:15px;margin:20px 0 6px}}
</style></head><body><main>
<h1>Service account password expiry: run report</h1>
<p class=sub>Run date {report.run_date} · {mode} · trigger: {escape(report.trigger)} · generated {datetime.now():%Y-%m-%d %H:%M}
· {len(report.results)} accounts · {len(report.notifications)} owner notification(s)</p>
<div class=cards>{cards}</div>
<div class=wrap><table><thead><tr><th>Account</th><th>Application</th><th>Owner</th><th>Pwd last set</th><th>Expiry</th>
<th>Days left</th><th>Priority</th><th>Result</th><th>Ticket</th><th>Assignment group</th><th>Flags</th><th>Note</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<h2>Data-quality warnings ({len(report.warnings)})</h2><ul>{warnings}</ul>
{f'<h2>Run error</h2><p>{escape(report.error)}</p>' if report.error else ''}
</main></body></html>"""


def format_console(report: RunReport, *, verbose: bool = True) -> str:
    counts = report.counts
    lines = [f"Run {report.run_date} [{'DRY RUN' if report.dry_run else 'LIVE'}] - {len(report.results)} accounts"]
    for o in ORDER:
        if counts.get(o.value):
            lines.append(f"  {LABELS[o]:<42} {counts[o.value]}")
    if verbose:
        lines.append("")
        for r in report.results:
            if r.outcome in (Outcome.OUTSIDE_WINDOW,):
                continue
            flags = f" [{' '.join(f.value for f in r.flags)}]" if r.flags else ""
            days = "" if r.days_left is None else f"{r.days_left:>4}d"
            lines.append(f"  {r.account_name:<22} {days:>5} {r.priority or '':<3} {LABELS[r.outcome]:<36} "
                         f"{r.ticket_number or '':<11} {r.assignment_group or ''}{flags}")
    if report.warnings:
        lines.append(f"\n  Warnings ({len(report.warnings)}):")
        lines += [f"   - {w}" for w in report.warnings]
    if report.report_html:
        lines.append(f"\n  Report: {report.report_html}\n          {report.report_csv}")
    if report.error:
        lines.append(f"\n  ERROR: {report.error}")
    return "\n".join(lines)
