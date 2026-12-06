"""Local mock of the ServiceNow endpoints the automation uses. Dev/demo only.

  POST /api/sn_sc/servicecatalog/items/{item_sys_id}/order_now   create REQ + RITM
  GET  /api/now/table/sc_req_item?sysparm_query=request=<sys_id>  look up RITM
  PATCH /api/now/table/sc_req_item/{sys_id}                       update RITM fields (e.g. due_date)
  GET  /                                                          browser view of tickets
  GET  /_mock/tickets                                             all tickets as JSON
  POST /_mock/fail-next?count=N                                   make the next N orders fail (HTTP 500)
  POST /_mock/reset                                               delete all tickets
"""

# No `from __future__ import annotations` here: FastAPI must resolve the local
# `Auth` dependency alias at definition time.
import json
import secrets
import threading
import uuid
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

REQ_START = 2100001
RITM_START = 3900001


class MockStore:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.fail_next = 0
        self.fail_patch = False
        self.tickets: list[dict[str, Any]] = []
        if path and path.is_file():
            self.tickets = json.loads(path.read_text(encoding="utf-8"))

    def _save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.tickets, indent=2), encoding="utf-8")

    def create(self, item_sys_id: str, variables: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            n = len(self.tickets)
            ticket = {
                "request_sys_id": uuid.uuid4().hex,
                "request_number": f"REQ{REQ_START + n:07d}",
                "ritm_sys_id": uuid.uuid4().hex,
                "ritm_number": f"RITM{RITM_START + n:07d}",
                "cat_item": item_sys_id,
                "state": "Open",
                "due_date": "",
                "opened_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "variables": variables,
            }
            self.tickets.append(ticket)
            self._save()
            return ticket

    def by_request(self, request_sys_id: str) -> dict[str, Any] | None:
        return next((t for t in self.tickets if t["request_sys_id"] == request_sys_id), None)

    def update_ritm(self, ritm_sys_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        with self.lock:
            ticket = next((t for t in self.tickets if t["ritm_sys_id"] == ritm_sys_id), None)
            if ticket is None:
                return None
            for key in ("due_date", "state", "close_notes"):
                if key in fields:
                    ticket[key] = str(fields[key])
            if str(fields.get("state", "")).lower().startswith("closed"):
                ticket["closed_at"] = datetime.now(UTC).isoformat(timespec="seconds")
            self._save()
            return ticket

    def reset(self) -> None:
        with self.lock:
            self.tickets = []
            self.fail_next = 0
            self._save()


def create_app(data_path: Path | None = None, username: str = "admin", password: str = "admin") -> FastAPI:
    app = FastAPI(title="Mock ServiceNow", version="0.1.0")
    store = MockStore(data_path)
    app.state.store = store
    security = HTTPBasic()

    def authenticate(credentials: Annotated[HTTPBasicCredentials, Depends(security)]) -> str:
        ok = secrets.compare_digest(credentials.username, username) and secrets.compare_digest(
            credentials.password, password
        )
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User Not Authenticated",
                headers={"WWW-Authenticate": "Basic"},
            )
        return credentials.username

    Auth = Annotated[str, Depends(authenticate)]

    @app.post("/api/sn_sc/servicecatalog/items/{item_sys_id}/order_now")
    def order_now(item_sys_id: str, body: dict[str, Any], _: Auth) -> dict[str, Any]:
        if store.fail_next > 0:
            store.fail_next -= 1
            raise HTTPException(status_code=500, detail="Simulated ServiceNow failure")
        variables = body.get("variables")
        if not isinstance(variables, dict) or not variables:
            raise HTTPException(status_code=400, detail="variables are required")
        ticket = store.create(item_sys_id, variables)
        return {
            "result": {
                "sys_id": ticket["request_sys_id"],
                "number": ticket["request_number"],
                "request_number": ticket["request_number"],
                "request_id": ticket["request_sys_id"],
                "table": "sc_request",
            }
        }

    @app.get("/api/now/table/sc_req_item")
    def sc_req_item(_: Auth, sysparm_query: str = Query("")) -> dict[str, Any]:
        tickets = store.tickets
        for part in sysparm_query.split("^"):
            if part.startswith("sys_idIN"):
                wanted = set(part[len("sys_idIN"):].split(","))
                tickets = [t for t in tickets if t["ritm_sys_id"] in wanted]
            elif part.startswith("request="):
                match = store.by_request(part[len("request="):])
                tickets = [match] if match else []
        return {
            "result": [
                {
                    "sys_id": t["ritm_sys_id"],
                    "number": t["ritm_number"],
                    "request": t["request_sys_id"],
                    "short_description": t["variables"].get("short_description", ""),
                    "state": t["state"],
                    "due_date": t.get("due_date", ""),
                    "close_notes": t.get("close_notes", ""),
                }
                for t in tickets
            ]
        }

    @app.patch("/api/now/table/sc_req_item/{sys_id}")
    def update_sc_req_item(sys_id: str, body: dict[str, Any], _: Auth) -> dict[str, Any]:
        if store.fail_patch:
            raise HTTPException(status_code=403, detail="Simulated: no write access to sc_req_item")
        ticket = store.update_ritm(sys_id, body)
        if ticket is None:
            raise HTTPException(status_code=404, detail="No Record found")
        return {"result": {"number": ticket["ritm_number"], "due_date": ticket["due_date"]}}

    @app.get("/_mock/tickets")
    def all_tickets() -> list[dict[str, Any]]:
        return store.tickets

    @app.post("/_mock/fail-next")
    def fail_next(count: int = 1) -> dict[str, int]:
        store.fail_next = max(0, count)
        return {"fail_next": store.fail_next}

    @app.post("/_mock/reset")
    def reset() -> dict[str, str]:
        store.reset()
        return {"status": "reset"}

    @app.post("/_mock/close/{sys_id}")
    def close_as_iam(sys_id: str, request: Request) -> RedirectResponse:
        """'Close as IAM' button on the page: plays the IAM engineer completing the reset."""
        ticket = next((t for t in store.tickets if t["ritm_sys_id"] == sys_id), None)
        if ticket is None:
            raise HTTPException(status_code=404, detail="No Record found")
        who = ticket["variables"].get("requested_for", "the requester")
        store.update_ritm(
            sys_id,
            {"state": "Closed Complete", "close_notes": f"All password has been reset and emailed to {who}"},
        )
        return RedirectResponse(request.scope.get("root_path", "") + "/", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _render_index(store.tickets)

    return app


def _render_index(tickets: list[dict[str, Any]]) -> str:
    rows = []
    for t in reversed(tickets):
        v = t["variables"]
        is_open = not t["state"].lower().startswith("closed")
        state_class = "open" if is_open else "closed"
        action = (
            f"<form method=post action='_mock/close/{escape(t['ritm_sys_id'])}'>"
            "<button type=submit>Close as IAM (passwords reset)</button></form>"
            if is_open
            else f"<p class=notes>Close notes: {escape(t.get('close_notes') or '-')}</p>"
        )
        rows.append(
            "<article>"
            f"<header><strong>{escape(t['ritm_number'])}</strong> <span class='state {state_class}'>{escape(t['state'])}</span> "
            f"<span class=muted>{escape(t['request_number'])} · opened {escape(t['opened_at'])}</span></header>"
            f"<h3>{escape(str(v.get('short_description', '')))}</h3>"
            "<dl>"
            f"<dt>Assignment group</dt><dd>{escape(str(v.get('assignment_group', '')))}</dd>"
            f"<dt>Requested for</dt><dd>{escape(str(v.get('requested_for', '')))}</dd>"
            f"<dt>Location / LOB</dt><dd>{escape(str(v.get('location', '')))} / "
            f"{escape(str(v.get('client_line_of_business', '')))}</dd>"
            f"<dt>Expiration</dt><dd>{escape(str(v.get('expiration_date', '')))}</dd>"
            f"<dt>Due date</dt><dd>{escape(t.get('due_date') or 'not set')}</dd>"
            "</dl>"
            f"<pre>{escape(str(v.get('description', '')))}</pre>"
            f"{action}"
            "</article>"
        )
    body = "".join(rows) or "<p class=muted>No requests yet.</p>"
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="10"><title>Mock ServiceNow</title>
<style>
:root{{--bg:#f6f7f9;--card:#fff;--fg:#1d2330;--muted:#667085;--line:#e3e6eb;--accent:#2f6f4f}}
@media (prefers-color-scheme:dark){{:root{{--bg:#14171c;--card:#1d2128;--fg:#e6e8eb;--muted:#9aa3af;--line:#2c313a;--accent:#7cc49b}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}}
main{{max-width:900px;margin:0 auto;padding:24px 16px}}
h1{{font-size:20px;margin:0 0 4px}} h3{{margin:6px 0 10px;font-size:16px}}
article{{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px;margin:16px 0}}
header strong{{color:var(--accent)}} .muted{{color:var(--muted);font-size:13px}}
dl{{display:grid;grid-template-columns:max-content 1fr;gap:2px 16px;margin:0 0 10px}} dt{{color:var(--muted)}} dd{{margin:0}}
pre{{white-space:pre-wrap;background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:12px;margin:0;font-size:13px}}
.state{{font-size:12px;font-weight:600;padding:2px 8px;border-radius:999px;margin-left:6px}}
.state.open{{background:#fff4d6;color:#7a5200}} .state.closed{{background:#dcf3e5;color:#1d6b3f}}
@media (prefers-color-scheme:dark){{.state.open{{background:#3d3112;color:#f3cf7a}} .state.closed{{background:#163826;color:#8fd8ad}}}}
button{{margin-top:12px;font:inherit;font-size:14px;padding:8px 14px;border-radius:6px;border:1px solid var(--accent);background:var(--accent);color:#fff;cursor:pointer}}
.notes{{margin:12px 0 0;color:var(--muted);font-size:13px}}
</style></head><body><main>
<h1>ServiceNow (local stand-in): requested items</h1>
<p class=muted>{len(tickets)} request(s). Catalog item: New, or Modify Domain Accounts. Refreshes every 10 s.</p>
{body}
</main></body></html>"""
