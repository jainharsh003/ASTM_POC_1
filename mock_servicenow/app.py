"""Mock IAM ticketing portal (ServiceNow Table API subset + IAM engineer UI). Dev/demo only, synthetic data.

Table API (used by the automation, Basic auth)
  GET   /api/now/table/{table}?sysparm_query=...      query (supports  fieldINa,b  field=value  joined by ^)
  POST  /api/now/table/{table}                        create ticket -> IAM000xxxx
  GET   /api/now/table/{table}/{sys_id}               read one
  PATCH /api/now/table/{table}/{sys_id}               update fields

IAM portal (browser, what an IAM engineer uses)
  GET   /                                             IAM queue (?view=all for closed tickets too)
  GET   /ticket/{number}                              ticket detail: all fields, service account, activity
  POST  /_mock/tickets/{sys_id}/start                 start work (assign to me, In Progress)
  POST  /_mock/tickets/{sys_id}/reset-password       request password reset (simulated) -> PWRxxxxxxx
  POST  /_mock/tickets/{sys_id}/resolve               resolve with resolution notes
  POST  /_mock/tickets/{sys_id}/note                  add a work note

Test helpers
  GET   /_mock/tickets   POST /_mock/fail-next?count=N   POST /_mock/reset

The password reset is SIMULATED: no directory or vault is touched and no password is generated or shown.
A host (the control center) can register `password_reset_handler` to update the synthetic directory export.
"""

# No `from __future__ import annotations`: FastAPI must resolve the local `Auth` alias at definition time.
import json
import secrets
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

STATES = {"1": "New", "2": "In Progress", "3": "On Hold", "6": "Resolved", "7": "Closed", "8": "Canceled"}
INACTIVE = {"Resolved", "Closed", "Canceled"}
PRIORITIES = {"1": "1 - Critical", "2": "2 - High", "3": "3 - Moderate", "4": "4 - Low"}
DEFAULT_SEED = Path("data/mock_existing_tickets.json")
ENGINEER = "iam.engineer (demo)"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _state_label(value: Any) -> str:
    text = str(value or "").strip()
    if text in STATES:
        return STATES[text]
    for label in STATES.values():
        if text.casefold() == label.casefold():
            return label
    return text or "New"


def _priority_label(value: Any) -> str:
    text = str(value or "").strip()
    if text.upper().startswith("P") and text[1:] in PRIORITIES:
        text = text[1:]
    return PRIORITIES.get(text, PRIORITIES.get(text[:1], text or PRIORITIES["4"]))


def _matches(ticket: dict[str, Any], query: str) -> bool:
    for term in filter(None, (query or "").split("^")):
        if "IN" in term and "=" not in term.split("IN", 1)[0]:
            field, values = term.split("IN", 1)
            if str(ticket.get(field, "")) not in values.split(","):
                return False
        elif "=" in term:
            field, value = term.split("=", 1)
            actual = ticket.get(field, "")
            if isinstance(actual, bool):
                actual = str(actual).lower()
            if str(actual).casefold() != value.casefold():
                return False
    return True


def account_of(ticket: dict[str, Any]) -> str:
    return ticket.get("u_service_account") or (ticket.get("correlation_id") or "").rsplit("_", 1)[0]


class MockStore:
    def __init__(self, path: Path | None, seed_path: Path | None = DEFAULT_SEED) -> None:
        self.path = path
        self.seed_path = seed_path
        self.lock = threading.RLock()
        self.fail_next = 0
        # Hooks a host can set (the control center does):
        self.clock: Callable[[], date] = date.today                     # business date shown on tickets
        self.max_age_days = 90                                           # password policy (host may override)
        self.threshold_days = 14                                         # ticket window before expiry
        self.password_reset_handler: Callable[[str, date], bool] | None = None
        self.listeners: list[Callable[[str, dict[str, Any], str], None]] = []
        if path and path.is_file():
            self.tickets: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
        else:
            self.tickets = self._seed()
            self._save()

    # ---- persistence -------------------------------------------------------------------------

    def _seed(self) -> list[dict[str, Any]]:
        if not self.seed_path or not Path(self.seed_path).is_file():
            return []
        seeded = []
        for row in json.loads(Path(self.seed_path).read_text(encoding="utf-8")):
            ticket = {k: v for k, v in row.items() if isinstance(v, (str, int, float, bool))}
            if "requested_for" in ticket and "u_requested_for" not in ticket:  # older seed format
                ticket["u_requested_for"] = ticket.pop("requested_for")
            state = _state_label(ticket.get("state"))
            opened_on = (ticket.get("opened_at") or "")[:10]
            ticket.update({
                "sys_id": ticket.get("sys_id") or uuid.uuid4().hex,
                "priority": _priority_label(ticket.get("priority", "4")),
                "state": state, "active": state not in INACTIVE, "seeded": True,
                "opened_on": opened_on, "opened_by": "poc_automation",
                "assigned_to": ticket.get("assigned_to", ""),
                "journal": [{"on": opened_on, "at": ticket.get("opened_at", ""), "by": "poc_automation",
                             "kind": "created", "text": "Ticket created (existing ticket before the POC run)."}],
            })
            if not ticket["active"]:
                closed_on = (ticket.get("closed_at") or "")[:10]
                ticket["resolved_on"] = closed_on
                ticket["journal"].append({"on": closed_on, "at": ticket.get("closed_at", ""), "by": ENGINEER,
                                          "kind": "resolved", "text": ticket.get("close_notes") or "Closed."})
            seeded.append(ticket)
        return seeded

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.tickets, indent=2), encoding="utf-8")

    def _next_number(self, prefix: str = "IAM", floor: int = 1000) -> str:
        nums = [int(t["number"][3:]) for t in self.tickets if t["number"][3:].isdigit()]
        return f"{prefix}{max(nums, default=floor) + 1:07d}"

    def _next_reset_number(self) -> str:
        nums = [int(t["u_reset_request"][3:]) for t in self.tickets if str(t.get("u_reset_request", ""))[3:].isdigit()]
        return f"PWR{max(nums, default=0) + 1:07d}"

    def _log(self, ticket: dict[str, Any], kind: str, text: str, by: str) -> None:
        ticket.setdefault("journal", []).append({"on": self.clock().isoformat(), "at": _now(), "by": by,
                                                 "kind": kind, "text": text})

    def _notify(self, action: str, ticket: dict[str, Any], text: str) -> None:
        for listener in self.listeners:
            try:
                listener(action, ticket, text)
            except Exception:  # a dashboard hook must never break the portal
                pass

    # ---- Table API operations ----------------------------------------------------------------

    def create(self, fields: dict[str, Any], by: str = "poc_automation") -> dict[str, Any]:
        with self.lock:
            ticket = {k: v for k, v in fields.items() if isinstance(v, (str, int, float, bool))}
            state = _state_label(fields.get("state", "1"))
            ticket.update({
                "sys_id": uuid.uuid4().hex, "number": self._next_number(),
                "priority": _priority_label(fields.get("priority", "4")),
                "state": state, "active": state not in INACTIVE,
                "opened_at": _now(), "opened_on": self.clock().isoformat(), "opened_by": by,
                "assigned_to": "", "closed_at": "", "journal": [],
            })
            self._log(ticket, "created", f"Ticket created by {by} via Table API.", by)
            self.tickets.append(ticket)
            self._save()
            return ticket

    def get(self, sys_id: str) -> dict[str, Any] | None:
        return next((t for t in self.tickets if t["sys_id"] == sys_id), None)

    def by_number(self, number: str) -> dict[str, Any] | None:
        return next((t for t in self.tickets if t["number"].casefold() == number.casefold()), None)

    def query(self, query: str) -> list[dict[str, Any]]:
        return [t for t in self.tickets if _matches(t, query)]

    def update(self, sys_id: str, fields: dict[str, Any], by: str = "api") -> dict[str, Any] | None:
        with self.lock:
            ticket = self.get(sys_id)
            if ticket is None:
                return None
            for key, value in fields.items():
                if key in ("sys_id", "number", "journal"):
                    continue
                ticket[key] = _state_label(value) if key == "state" else value
            was_active, ticket["active"] = ticket.get("active", True), ticket["state"] not in INACTIVE
            if was_active and not ticket["active"]:
                ticket["closed_at"] = ticket.get("closed_at") or _now()
                ticket["resolved_on"] = self.clock().isoformat()
            self._log(ticket, "updated", "Fields updated: " + ", ".join(sorted(fields)), by)
            self._save()
            return ticket

    # ---- IAM engineer actions (portal) -------------------------------------------------------

    def _active(self, sys_id: str) -> dict[str, Any]:
        ticket = self.get(sys_id)
        if ticket is None:
            raise KeyError("ticket not found")
        if not ticket.get("active"):
            raise ValueError(f"{ticket['number']} is already {ticket['state']}")
        return ticket

    def start_work(self, sys_id: str, by: str = ENGINEER) -> dict[str, Any]:
        with self.lock:
            ticket = self._active(sys_id)
            ticket["state"], ticket["assigned_to"] = "In Progress", by
            self._log(ticket, "work", f"Assigned to {by}; work started.", by)
            self._save()
        self._notify("start", ticket, f"{by} started work on {ticket['number']} ({account_of(ticket)}).")
        return ticket

    def request_password_reset(self, sys_id: str, note: str = "", by: str = ENGINEER) -> dict[str, Any]:
        with self.lock:
            ticket = self._active(sys_id)
            if ticket.get("u_reset_request"):
                raise ValueError(f"password reset {ticket['u_reset_request']} was already done for this ticket")
            account, today = account_of(ticket), self.clock()
            applied = bool(self.password_reset_handler and self.password_reset_handler(account, today))
            request_no = self._next_reset_number()
            max_age = int(ticket.get("u_max_password_age_days") or self.max_age_days)
            new_expiry = today + timedelta(days=max_age)
            next_ticket = new_expiry - timedelta(days=self.threshold_days)
            ticket.update({
                "u_reset_request": request_no, "u_reset_on": today.isoformat(), "u_reset_by": by,
                "u_reset_status": "Completed" if applied else "Completed (simulated, no directory connected)",
                "u_new_password_last_set": today.isoformat(), "u_new_expiry_date": new_expiry.isoformat(),
                "u_next_ticket_date": next_ticket.isoformat(),
                "state": "In Progress", "assigned_to": ticket.get("assigned_to") or by,
            })
            text = (f"Password reset request {request_no} submitted for {account}"
                    f"{' (' + ticket['u_domain'] + ')' if ticket.get('u_domain') else ''} and completed on {today}. "
                    f"New password set and stored in the vault (simulated). The password is never shown in the "
                    f"ticket. New {max_age}-day window: password last set {today}, expires {new_expiry}, "
                    f"next ticket due {next_ticket}."
                    f"{' Directory export updated.' if applied else ''}"
                    f"{' Note: ' + note if note else ''}")
            self._log(ticket, "reset", text, by)
            self._save()
        self._notify("reset", ticket, f"IAM reset the password of {account} ({request_no}) on {ticket['number']}.")
        return ticket

    def resolve(self, sys_id: str, note: str = "", by: str = ENGINEER) -> dict[str, Any] | None:
        with self.lock:
            try:
                ticket = self._active(sys_id)
            except KeyError:
                return None
            reset_done = bool(ticket.get("u_reset_request"))
            ticket.update({
                "state": "Resolved", "active": False, "closed_at": _now(), "resolved_on": self.clock().isoformat(),
                "resolved_by": by, "assigned_to": ticket.get("assigned_to") or by,
                "close_notes": note or (f"Password reset completed on {ticket.get('u_reset_on')}. New expiry "
                                        f"{ticket.get('u_new_expiry_date')}; next ticket due {ticket.get('u_next_ticket_date')}."
                                        if reset_done else "Resolved."),
            })
            warn = "" if reset_done else " WARNING: resolved without a password reset; the next run raises a new ticket."
            self._log(ticket, "resolved", f"Resolved. Resolution notes: {ticket['close_notes']}{warn}", by)
            self._save()
        self._notify("resolve", ticket, f"{by} resolved {ticket['number']} ({account_of(ticket)})"
                                        + ("" if reset_done else " without a password reset") + ".")
        return ticket

    def add_note(self, sys_id: str, note: str, by: str = ENGINEER) -> dict[str, Any]:
        with self.lock:
            ticket = self.get(sys_id)
            if ticket is None:
                raise KeyError("ticket not found")
            if not note.strip():
                raise ValueError("note is empty")
            self._log(ticket, "note", note.strip(), by)
            self._save()
        return ticket

    def reset(self) -> None:
        with self.lock:
            self.fail_next = 0
            self.tickets = self._seed()
            self._save()


def _view(ticket: dict[str, Any], fields: str | None) -> dict[str, Any]:
    if not fields:
        return dict(ticket)
    return {f: ticket.get(f, "") for f in fields.split(",") if f}


# ---- HTML ----------------------------------------------------------------------------------------

CSS = """
:root{--bg:#f3f5f7;--card:#fff;--fg:#1b2430;--muted:#5f6b7a;--line:#dde3ea;--brand:#293e40;--accent:#1f6f5c;
--ok:#1f7a4a;--okbg:#dff3e7;--warn:#8a5a00;--warnbg:#fff1d1;--bad:#b42318;--badbg:#fde4e1;--info:#1d5fa8;--infobg:#e1ecfa}
*{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 "Segoe UI",system-ui,sans-serif}
header{background:var(--brand);color:#fff;padding:10px 22px;display:flex;align-items:center;gap:16px}
header b{font-size:16px} header .env{background:#f2c66d;color:#3a2d10;font-size:11px;font-weight:700;padding:2px 8px;border-radius:4px}
header nav{margin-left:auto;display:flex;gap:16px} header a{color:#d7e3e4;text-decoration:none;font-size:13px} header a:hover{color:#fff}
main{max-width:1280px;margin:0 auto;padding:18px 22px 50px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px 18px;margin-bottom:14px}
h1{font-size:20px;margin:0} h2{font-size:14px;margin:0 0 10px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted)}
.muted{color:var(--muted);font-size:12.5px} .mono{font-family:Consolas,ui-monospace,monospace;font-size:12.5px}
table{width:100%;border-collapse:collapse} th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top;font-size:13px}
th{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em;background:#f8fafb}
tr.closed td{color:#9aa3ae} a{color:var(--info)}
td:nth-child(2){white-space:nowrap}
.badge{display:inline-block;font-size:11.5px;font-weight:650;padding:2px 9px;border-radius:999px;white-space:nowrap}
.s-new,.s-open{background:var(--warnbg);color:var(--warn)} .s-inprogress{background:var(--infobg);color:var(--info)}
.s-resolved,.s-closed{background:var(--okbg);color:var(--ok)} .p1{background:var(--badbg);color:var(--bad)}
.p2{background:var(--warnbg);color:var(--warn)} .p3{background:var(--infobg);color:var(--info)} .p4{background:#eceff3;color:var(--muted)}
.tabs{display:flex;gap:6px;margin:10px 0 12px} .tabs a{padding:5px 12px;border-radius:999px;border:1px solid var(--line);text-decoration:none;color:var(--fg);font-size:13px}
.tabs a.on{background:var(--brand);color:#fff;border-color:var(--brand)}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap}
.grid{display:grid;grid-template-columns:minmax(0,2fr) minmax(0,1fr);gap:14px}
.form{display:grid;grid-template-columns:170px 1fr 170px 1fr;gap:8px 14px;font-size:13px}
.form dt{color:var(--muted)} .form dd{margin:0;font-weight:550;word-break:break-word}
pre{white-space:pre-wrap;background:#f8fafb;border:1px solid var(--line);border-radius:6px;padding:12px;font:12.5px/1.5 Consolas,monospace;margin:0}
.actions{display:flex;flex-direction:column;gap:10px}
.actions button{font:inherit;font-weight:600;padding:9px 12px;border-radius:6px;border:1px solid var(--line);background:#fff;cursor:pointer;text-align:left}
.actions button.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
.actions button.resolve{background:var(--ok);color:#fff;border-color:var(--ok)}
.actions button:disabled{opacity:.45;cursor:default}
textarea{width:100%;min-height:70px;font:inherit;padding:8px;border:1px solid var(--line);border-radius:6px}
.journal{list-style:none;margin:0;padding:0} .journal li{border-left:3px solid var(--line);padding:6px 10px;margin:0 0 8px}
.journal .k-created{border-color:var(--info)} .journal .k-reset{border-color:var(--accent)} .journal .k-resolved{border-color:var(--ok)}
.journal .k-work{border-color:var(--warn)} .journal .meta{font-size:11.5px;color:var(--muted)}
.callout{padding:10px 12px;border-radius:6px;font-size:13px;margin-bottom:10px} .c-ok{background:var(--okbg);color:var(--ok)}
.c-warn{background:var(--warnbg);color:var(--warn)} .c-bad{background:var(--badbg);color:var(--bad)} .c-info{background:var(--infobg);color:var(--info)}
.msg{font-size:12.5px;min-height:18px}
.actions button.link{background:none;border:0;color:var(--muted);font-weight:500;font-size:12px;text-decoration:underline;padding:2px 0}
.cycle{border:1px solid var(--line);border-radius:8px;padding:12px;margin-bottom:10px}
.cycle.new{border-color:#a8dcbd;background:#f6fbf8} .cycle.pending{border-style:dashed}
.ct{font-weight:650;font-size:13px;margin-bottom:8px}
.nodes{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.node{border:1px solid var(--line);border-radius:8px;padding:6px 10px;background:#fff;min-width:150px}
.node.win{border-color:#e3c67c;background:var(--warnbg)} .node.exp{border-color:#f0b4ac;background:var(--badbg)}
.nl{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em} .nv{font-weight:700;font-size:14px}
.ns{font-size:11.5px;color:var(--muted)} .gap{font-size:12px;color:var(--muted)}
.gap::before{content:"──── "} .gap::after{content:" ──▶"}
.bar{position:relative;height:12px;background:#eef1f4;border-radius:6px;margin:16px 0 22px}
.seg{position:absolute;top:0;height:100%} .seg.safe{background:#9fd8b6;border-radius:6px 0 0 6px}
.seg.win{background:#f2c66d} .seg.over{background:#f0a59b;border-radius:0 6px 6px 0}
.mark{position:absolute;top:-6px;width:3px;height:24px;background:var(--fg)}
.mark span{position:absolute;top:24px;font-size:11px;white-space:nowrap;color:var(--fg)}
@media(max-width:900px){.grid{grid-template-columns:1fr}.form{grid-template-columns:130px 1fr}}
"""


def _badge_state(state: str) -> str:
    return f'<span class="badge s-{escape(state.lower().replace(" ", ""))}">{escape(state)}</span>'


def _badge_priority(priority: str) -> str:
    p = str(priority)[:1]
    return f'<span class="badge p{escape(p)}">{escape(str(priority))}</span>'


def _page(title: str, body: str, base: str) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>{CSS}</style></head><body>
<header><b>IAM Portal</b><span class="env">MOCK · SYNTHETIC DATA</span>
<nav><a href="{base}">IAM queue</a><a href="{base}?view=all">All tickets</a><a href="/">Automation dashboard</a></nav></header>
<main>{body}</main></body></html>"""


def render_queue(store: MockStore, view: str) -> str:
    tickets = sorted(store.tickets, key=lambda t: t["number"], reverse=True)
    if view != "all":
        tickets = [t for t in tickets if t.get("active")]
    rows = []
    for t in tickets:
        rows.append(
            f'<tr class="{"" if t.get("active") else "closed"}"><td><a class="mono" href="ticket/{escape(t["number"])}">'
            f'<b>{escape(t["number"])}</b></a></td><td>{escape(t.get("opened_on", ""))}</td>'
            f'<td>{_badge_priority(t.get("priority", ""))}</td><td>{_badge_state(t.get("state", ""))}</td>'
            f'<td class="mono">{escape(account_of(t))}</td>'
            f'<td style="white-space:nowrap">{escape(t.get("u_expiry_date", "") or "-")}'
            f'<div class="muted">window from {escape(t.get("u_ticket_window_start", "") or "-")}</div></td>'
            f'<td style="white-space:nowrap">{escape(t.get("u_new_expiry_date", "") or "-")}'
            f'<div class="muted">{"reset " + escape(t["u_reset_on"]) if t.get("u_reset_on") else "not reset yet"}</div></td>'
            f'<td>{escape(t.get("assignment_group", ""))}</td><td>{escape(t.get("assigned_to", "") or "-")}</td></tr>')
    open_n = sum(1 for t in store.tickets if t.get("active"))
    body = f"""<div class="card"><div class="top"><div><h1>IAM queue: service account password resets</h1>
<div class="muted">Assignment groups IAM-Operations and IAM-ServiceAccounts-Unassigned · {open_n} open ·
business date {store.clock().isoformat()}</div></div></div>
<div class="tabs"><a href="./" class="{'' if view == 'all' else 'on'}">Open ({open_n})</a>
<a href="./?view=all" class="{'on' if view == 'all' else ''}">All ({len(store.tickets)})</a></div>
<table><tr><th>Number</th><th>Opened</th><th>Priority</th><th>State</th><th>Service account</th><th>Expiry date</th>
<th>New expiry (after reset)</th><th>Assignment group</th><th>Assigned to</th></tr>{''.join(rows) or '<tr><td colspan=9 class="muted">No tickets in this view</td></tr>'}
</table></div><p class="muted">Click a ticket number to open it, request the password reset and resolve it.</p>"""
    return _page("IAM queue", body, "./")


def _d(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _cycle_bar(start: date, window: date, expiry: date, marker: date | None, marker_label: str) -> str:
    """Horizontal bar: safe period (green) -> ticket window (amber) -> expiry; optional marker."""
    end = max(expiry, marker) if marker else expiry
    span = max(1, (end - start).days)
    pct = lambda d: max(0.0, min(100.0, (d - start).days / span * 100))  # noqa: E731
    over = f'<div class="seg over" style="left:{pct(expiry)}%;width:{100 - pct(expiry)}%"></div>' if end > expiry else ""
    align = "right:0" if marker and pct(marker) > 80 else ("left:0" if marker and pct(marker) < 20 else "left:50%;transform:translateX(-50%)")
    mark = (f'<div class="mark" style="left:{pct(marker)}%"><span style="{align}">{escape(marker_label)}</span></div>'
            if marker else "")
    return (f'<div class="bar"><div class="seg safe" style="left:0;width:{pct(window)}%"></div>'
            f'<div class="seg win" style="left:{pct(window)}%;width:{pct(expiry) - pct(window)}%"></div>{over}{mark}</div>')


def render_expiry(store: MockStore, t: dict[str, Any]) -> str:
    """Password expiry timeline: the current cycle that triggered the ticket, and the cycle after the reset."""
    max_age = int(t.get("u_max_password_age_days") or store.max_age_days)
    threshold = store.threshold_days
    last_set, expiry = _d(t.get("u_password_last_set")), _d(t.get("u_expiry_date"))
    if not (last_set and expiry):
        return ""
    window = _d(t.get("u_ticket_window_start")) or expiry - timedelta(days=threshold)
    raised = _d(t.get("opened_on"))
    if raised:
        lead = (expiry - raised).days
        raised_text = (f"{lead} days before expiry" if lead >= 0 else f"{-lead} days after expiry")
        if lead < threshold and lead >= 0:
            raised_text += " (account was already inside the window when the automation first saw it)"
        elif lead < 0:
            raised_text += " (already expired when the automation first saw it)"
    else:
        raised_text = "-"

    def node(label: str, value: Any, sub: str = "", cls: str = "") -> str:
        return f'<div class="node {cls}"><div class="nl">{label}</div><div class="nv">{escape(str(value))}</div><div class="ns">{sub}</div></div>'

    current = (f'<div class="cycle"><div class="ct">Current cycle (why this ticket exists)</div>'
               f'<div class="nodes">{node("Password last set", last_set)}<div class="gap">+{(window - last_set).days} days</div>'
               f'{node("Ticket window opens", window, f"expiry − {threshold} days", "win")}<div class="gap">+{threshold} days</div>'
               f'{node("Password expires", expiry, f"last set + {max_age} days", "exp")}</div>'
               f'{_cycle_bar(last_set, window, expiry, raised, "ticket raised " + (raised.isoformat() if raised else ""))}'
               f'<div class="muted">Ticket raised on <b>{escape(raised.isoformat() if raised else "-")}</b>: {escape(raised_text)}.</div></div>')

    new_set, new_exp, next_ticket = (_d(t.get("u_new_password_last_set")), _d(t.get("u_new_expiry_date")),
                                     _d(t.get("u_next_ticket_date")))
    if new_set and new_exp and next_ticket:
        after = (f'<div class="cycle new"><div class="ct">New cycle after the reset (90-day window restarts)</div>'
                 f'<div class="nodes">{node("Password reset", new_set, t.get("u_reset_request", ""))}'
                 f'<div class="gap">+{(next_ticket - new_set).days} days</div>'
                 f'{node("Next ticket due", next_ticket, f"new expiry − {threshold} days", "win")}'
                 f'<div class="gap">+{threshold} days</div>'
                 f'{node("New expiry", new_exp, f"reset date + {max_age} days", "exp")}</div>'
                 f'{_cycle_bar(new_set, next_ticket, new_exp, None, "")}'
                 f'<div class="muted">The automation will raise the next ticket on {next_ticket}, '
                 f'{threshold} days before {new_exp}.</div></div>')
    else:
        after = ('<div class="cycle pending"><div class="ct">New cycle after the reset</div>'
                 f'<div class="muted">Not started yet. <b>Request password reset</b> to restart the {max_age}-day window: '
                 f'new expiry = reset date + {max_age} days, next ticket = new expiry − {threshold} days.</div></div>')
    return f'<div class="card"><h2>Password expiry timeline</h2>{current}{after}</div>'


def render_ticket(store: MockStore, t: dict[str, Any]) -> str:
    def field(label: str, key: str, mono: bool = False) -> str:
        value = t.get(key, "") or "-"
        return f'<dt>{label}</dt><dd class="{"mono" if mono else ""}">{escape(str(value))}</dd>'

    active, reset_done = bool(t.get("active")), bool(t.get("u_reset_request"))
    days = t.get("u_days_left", "")
    expired = str(days).lstrip("-").isdigit() and int(days) < 0
    callouts = []
    if expired:
        callouts.append(f'<div class="callout c-bad"><b>Password already expired</b> on {escape(t.get("u_expiry_date", ""))}. '
                        "Reset as soon as possible.</div>")
    if t.get("assignment_group") == "IAM-ServiceAccounts-Unassigned":
        callouts.append('<div class="callout c-warn"><b>No owner recorded.</b> Routed to the default group; '
                        "please find and record an owner.</div>")
    if reset_done:
        callouts.append(f'<div class="callout c-ok"><b>Password reset {escape(t["u_reset_request"])}</b>: '
                        f'{escape(t.get("u_reset_status", ""))} on {escape(t.get("u_reset_on", ""))} by '
                        f'{escape(t.get("u_reset_by", ""))}.</div>')
    if not active:
        callouts.append(f'<div class="callout c-info"><b>{escape(t["state"])}</b> on {escape(t.get("resolved_on", ""))}. '
                        f'{escape(t.get("close_notes", ""))}</div>')
    journal = "".join(
        f'<li class="k-{escape(j.get("kind", ""))}"><div class="meta">{escape(j.get("on", ""))} · {escape(j.get("by", ""))} · '
        f'{escape(j.get("kind", ""))}</div>{escape(j.get("text", ""))}</li>'
        for j in reversed(t.get("journal", [])))
    sys_id = escape(t["sys_id"])
    dis = "" if active else "disabled"
    body = f"""<div class="muted"><a href="../">IAM queue</a> › {escape(t["number"])}</div>
<div class="card"><div class="top"><div><h1 class="mono">{escape(t["number"])}</h1>
<div style="margin-top:4px;font-size:15px">{escape(t.get("short_description", ""))}</div></div>
<div>{_badge_priority(t.get("priority", ""))} {_badge_state(t.get("state", ""))}</div></div></div>
{''.join(callouts)}
<div class="grid"><div>
<div class="card"><h2>Ticket</h2><dl class="form">
{field("Number", "number", True)}{field("State", "state")}
{field("Category", "category")}{field("Priority", "priority")}
{field("Assignment group", "assignment_group")}{field("Assigned to", "assigned_to")}
{field("Requested for", "u_requested_for")}{field("Opened", "opened_on")}
{field("Opened by", "opened_by")}{field("Correlation ID", "correlation_id", True)}
</dl></div>
<div class="card"><h2>Service account</h2><dl class="form">
<dt>Account</dt><dd class="mono">{escape(account_of(t))}</dd>{field("Domain", "u_domain")}
{field("Application", "u_application")}{field("Server", "u_server", True)}
{field("Password last set", "u_password_last_set")}{field("Expiry date", "u_expiry_date")}
{field("Ticket window opens", "u_ticket_window_start")}{field("Days left (at creation)", "u_days_left")}
{field("Owner email", "u_requested_for_email")}{field("OU", "u_ou", True)}
{field("Description", "u_account_description")}<dt>Password policy</dt><dd>{escape(str(t.get("u_max_password_age_days") or store.max_age_days))} days max age</dd>
</dl></div>
{render_expiry(store, t)}
<div class="card"><h2>Description</h2><pre>{escape(t.get("description", ""))}</pre></div>
</div><div>
<div class="card"><h2>IAM actions</h2><div class="actions">
<button onclick="act('start')" {dis if active and t.get("state") != "In Progress" else "disabled"}>1. Start work (assign to me)</button>
<button class="primary" onclick="act('reset-password')" {"disabled" if (not active or reset_done) else ""}>2. Request password reset<br><span style="font-weight:400;font-size:12px">restarts the 90-day window</span></button>
<textarea id="note" placeholder="Resolution notes or work note (optional)"></textarea>
<button class="resolve" onclick="act('resolve')" {"" if (active and reset_done) else "disabled"}>3. Resolve ticket</button>
{'' if (not active or reset_done) else '<div class="muted">Resolve unlocks after the password reset.</div>'}
<button onclick="act('note')">Add work note</button>
<button class="link" onclick="act('resolve', true)" {"" if (active and not reset_done) else "disabled"}>Resolve without reset (test: ticket will be raised again)</button>
<div class="msg" id="msg"></div>
<div class="muted">The password reset is simulated: nothing real is changed, and no password is generated or shown.
In the demo it updates password_last_set in the synthetic directory export, so the next automation run sees the new date.</div>
</div></div>
<div class="card"><h2>Activity</h2><ul class="journal">{journal}</ul></div>
</div></div>
<script>
async function act(action, withoutReset) {{
  const note = document.getElementById('note').value;
  if (withoutReset &&
      !confirm('Resolve WITHOUT a password reset? The expiry date does not change, so the next automation run will raise a new ticket.')) return;
  if (action === 'note' && !note.trim()) {{ document.getElementById('msg').textContent = 'Type a note first.'; return; }}
  const res = await fetch('../_mock/tickets/{sys_id}/' + action, {{method: 'POST', headers: {{'Content-Type': 'application/json'}},
                          body: JSON.stringify({{note, without_reset: !!withoutReset}})}});
  if (res.ok) location.reload();
  else document.getElementById('msg').textContent = (await res.json()).detail || 'Action failed';
}}
</script>"""
    return _page(t["number"], body, "../")


# ---- app ------------------------------------------------------------------------------------------

def create_app(data_path: Path | None = None, username: str = "poc_automation",
               password: str = "poc-dummy-password", seed_path: Path | None = DEFAULT_SEED) -> FastAPI:
    store = MockStore(data_path, seed_path)
    security = HTTPBasic()

    def check(credentials: Annotated[HTTPBasicCredentials, Depends(security)]) -> str:
        ok = secrets.compare_digest(credentials.username, username) and secrets.compare_digest(
            credentials.password, password)
        if not ok:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid credentials",
                                headers={"WWW-Authenticate": "Basic"})
        return credentials.username

    Auth = Annotated[str, Depends(check)]
    app = FastAPI(title="Mock IAM ticketing portal (ServiceNow Table API)")
    app.state.store = store

    # Table API ---------------------------------------------------------------------------------
    @app.get("/api/now/table/{table}")
    def query(table: str, _: Auth, sysparm_query: str = "", sysparm_fields: str | None = None,
              sysparm_limit: int = Query(default=1000)) -> dict:
        return {"result": [_view(t, sysparm_fields) for t in store.query(sysparm_query)[:sysparm_limit]]}

    @app.post("/api/now/table/{table}", status_code=201)
    def create(table: str, user: Auth, body: Annotated[dict[str, Any], Body()]) -> dict:
        if store.fail_next > 0:
            store.fail_next -= 1
            raise HTTPException(500, "simulated ticketing outage")
        if not body.get("short_description"):
            raise HTTPException(400, "short_description is required")
        return {"result": store.create(body, by=user)}

    @app.get("/api/now/table/{table}/{sys_id}")
    def read(table: str, sys_id: str, _: Auth) -> dict:
        ticket = store.get(sys_id)
        if ticket is None:
            raise HTTPException(404, "record not found")
        return {"result": ticket}

    @app.patch("/api/now/table/{table}/{sys_id}")
    def update(table: str, sys_id: str, user: Auth, body: Annotated[dict[str, Any], Body()]) -> dict:
        ticket = store.update(sys_id, body, by=user)
        if ticket is None:
            raise HTTPException(404, "record not found")
        return {"result": ticket}

    # IAM portal actions -------------------------------------------------------------------------
    def run_action(fn, *args):
        try:
            return {"result": fn(*args)}
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def note_of(body: dict[str, Any] | None) -> str:
        return str((body or {}).get("note", "")).strip()

    @app.post("/_mock/tickets/{sys_id}/start")
    def start(sys_id: str) -> dict:
        return run_action(store.start_work, sys_id)

    @app.post("/_mock/tickets/{sys_id}/reset-password")
    def reset_password(sys_id: str, body: Annotated[dict[str, Any] | None, Body()] = None) -> dict:
        return run_action(store.request_password_reset, sys_id, note_of(body))

    @app.post("/_mock/tickets/{sys_id}/resolve")
    def resolve(sys_id: str, body: Annotated[dict[str, Any] | None, Body()] = None) -> dict:
        ticket = store.get(sys_id)
        if ticket is None:
            raise HTTPException(404, "ticket not found")
        if not ticket.get("active"):
            raise HTTPException(400, f"{ticket['number']} is already {ticket['state']}")
        if not ticket.get("u_reset_request") and not (body or {}).get("without_reset"):
            raise HTTPException(400, "request the password reset first (or resolve explicitly without a reset)")
        return {"result": store.resolve(sys_id, note_of(body))}

    @app.post("/_mock/tickets/{sys_id}/note")
    def note(sys_id: str, body: Annotated[dict[str, Any] | None, Body()] = None) -> dict:
        return run_action(store.add_note, sys_id, note_of(body))

    # helpers ------------------------------------------------------------------------------------
    @app.get("/_mock/tickets")
    def all_tickets() -> list[dict[str, Any]]:
        return store.tickets

    @app.post("/_mock/fail-next")
    def fail_next(count: int = 1) -> dict:
        store.fail_next = max(0, count)
        return {"fail_next": store.fail_next}

    @app.post("/_mock/reset")
    def reset() -> dict:
        store.reset()
        return {"tickets": len(store.tickets)}

    # pages --------------------------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def queue(view: str = "open") -> str:
        return render_queue(store, view)

    @app.get("/ticket/{number}", response_class=HTMLResponse)
    def ticket_page(number: str) -> str:
        ticket = store.by_number(number)
        if ticket is None:
            raise HTTPException(404, f"ticket {number} not found")
        return render_ticket(store, ticket)

    return app
