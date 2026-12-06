"""Human-readable run summary (used by the CLI, report files and webhook notifications)."""

from __future__ import annotations

from collections import Counter

from .models import RunReport, SkipReason, TicketRequest


def _ticket_block(request: TicketRequest, heading: str) -> list[str]:
    lines = [
        f"### {heading}",
        f"- Short description: {request.short_description}",
        f"- Catalog item: {request.catalog_item_name}",
        f"- Assignment group: {request.assignment_group}",
        f"- Opened by / Requested for: {request.opened_by} / {request.requested_for}",
        f"- Location / Client-LOB: {request.location} / {request.client_lob}",
        f"- Expires: {request.expiration_date.isoformat()} ({request.days_to_expiry} day(s)); "
        f"due {request.due_date.isoformat()}; ticket date {request.ticket_date.isoformat()}"
        + ("; CATCH-UP" if request.catch_up else ""),
        f"- Accounts ({len(request.accounts)}): " + ", ".join(a.account_name for a in request.accounts),
        "",
        "```text",
        request.description.rstrip(),
        "```",
        "",
    ]
    return lines


def format_report(report: RunReport, *, include_skipped: bool = True) -> str:
    mode = "DRY RUN (nothing submitted)" if report.dry_run else "LIVE"
    lines = [f"## Password-expiry run for {report.as_of.isoformat()} [{mode}]", ""]

    if report.dry_run:
        lines.append(f"Tickets that would be raised: {len(report.previews)}")
    else:
        lines.append(f"Tickets raised: {len(report.submitted)}")
        lines.append(f"Tickets failed: {len(report.failed)}")
    counts = Counter(s.reason for s in report.skipped)
    if counts:
        lines.append("Accounts skipped: " + ", ".join(f"{r.value}={n}" for r, n in sorted(counts.items())))
    lines.append("")

    for item in report.submitted:
        lines += _ticket_block(item.request, f"{item.result.ritm_number} ({item.result.request_number})")
    for request in report.previews:
        lines += _ticket_block(request, f"PREVIEW: {request.group_key}")
    for item in report.failed:
        lines += _ticket_block(item.request, f"FAILED: {item.request.group_key}")
        lines += [f"Error: {item.error}", ""]

    if include_skipped and report.skipped:
        lines.append("### Skipped accounts")
        order = list(SkipReason)
        for skipped in sorted(report.skipped, key=lambda s: (order.index(s.reason), s.account_name.casefold())):
            detail = f" ({skipped.detail})" if skipped.detail else ""
            lines.append(f"- {skipped.account_name}: {skipped.reason.value}{detail}")
        lines.append("")

    return "\n".join(lines)


def format_short_summary(report: RunReport) -> str:
    """Compact text for chat notifications."""
    parts = [f"Password-expiry run {report.as_of.isoformat()}:"]
    for item in report.submitted:
        r = item.request
        parts.append(
            f"- Raised {item.result.ritm_number} for {len(r.accounts)} account(s) "
            f"expiring {r.expiration_date.isoformat()} ({r.short_description})"
        )
    for item in report.failed:
        parts.append(f"- FAILED {item.request.group_key}: {item.error}")
    if len(parts) == 1:
        parts.append("- No tickets needed today.")
    return "\n".join(parts)
