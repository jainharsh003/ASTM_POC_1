"""Ticketing adapter for the ServiceNow Table API (works with the local mock, a free PDI or production).

  GET  /api/now/table/{table}?sysparm_query=correlation_idIN<ids>^active=true   duplicate check
  POST /api/now/table/{table}                                                   create ticket
  GET  /api/now/table/{table}?sysparm_query=sys_idIN<ids>                       status lookup
"""

from __future__ import annotations

import logging
import re

import httpx

from ..config import TicketingConfig
from ..models import TicketRecord, TicketRequest, TicketResult
from ..ports import TicketingError

log = logging.getLogger(__name__)
_TAG_RE = re.compile(r"<[^>]+>")
_BATCH = 50  # keep query strings short


def _short(text: str, limit: int = 200) -> str:
    text = " ".join(_TAG_RE.sub(" ", text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _truthy(value) -> bool:
    return str(value).strip().casefold() in {"true", "1", "yes"}


class TableApiGateway:
    def __init__(self, config: TicketingConfig, *, base_url: str | None = None, username: str | None = None,
                 password: str | None = None, client: httpx.Client | None = None,
                 max_age_days: int | None = None) -> None:
        self.config = config
        self.max_age_days = max_age_days
        self.path = f"/api/now/table/{config.table}"
        self._client = client or httpx.Client(
            base_url=(base_url or config.base_url).rstrip("/"),
            auth=(username or config.username, password or config.password.get_secret_value()),
            timeout=config.timeout_seconds,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def _request(self, method: str, **kwargs) -> dict:
        try:
            response = self._client.request(method, self.path, **kwargs)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            hint = {401: " (check ticketing username/password)", 403: " (user lacks permission on the table)",
                    404: " (check ticketing base_url / table)"}.get(code, "")
            raise TicketingError(f"ticketing system returned HTTP {code}{hint}: {_short(exc.response.text)}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise TicketingError(f"ticketing system call failed: {exc}") from exc

    def _records(self, query: str) -> list[TicketRecord]:
        f = self.config.fields
        data = self._request("GET", params={
            "sysparm_query": query,
            "sysparm_fields": f"sys_id,number,state,active,{f.correlation_id}",
            "sysparm_display_value": "true",
        })
        return [
            TicketRecord(
                number=row.get("number", ""),
                sys_id=row.get("sys_id"),
                correlation_id=row.get(f.correlation_id),
                state=str(row.get("state", "")),
                active=_truthy(row.get("active", "true")),
            )
            for row in data.get("result") or []
        ]

    def find_open(self, correlation_ids: list[str]) -> dict[str, TicketRecord]:
        found: dict[str, TicketRecord] = {}
        field = self.config.fields.correlation_id
        for i in range(0, len(correlation_ids), _BATCH):
            batch = correlation_ids[i:i + _BATCH]
            for record in self._records(f"{field}IN{','.join(batch)}^active=true"):
                if record.active and record.correlation_id:
                    found.setdefault(record.correlation_id, record)
        return found

    def create(self, request: TicketRequest) -> TicketResult:
        f, t = self.config.fields, self.config
        body = {
            f.short_description: request.short_description,
            f.description: request.description,
            f.category: request.category,
            f.assignment_group: request.assignment_group,
            f.priority: t.priority_values.get(request.priority, request.priority),
            f.correlation_id: request.correlation_id,
        }
        if request.requested_for:
            body[f.requested_for] = request.requested_for
        if request.requested_for_email:
            body[f.requested_for_email] = request.requested_for_email
        structured = {
            f.service_account: request.account_name,
            f.domain: request.domain,
            f.ou: request.ou,
            f.application: request.application,
            f.server: request.server,
            f.account_description: request.account_description,
            f.password_last_set: request.password_last_set.isoformat() if request.password_last_set else "",
            f.expiry_date: request.expiry_date.isoformat(),
            f.days_left: str(request.days_left),
            f.window_start: request.window_start.isoformat() if request.window_start else "",
            f.max_password_age_days: str(self.max_age_days) if self.max_age_days else "",
        }
        body.update({name: value for name, value in structured.items() if name})
        data = self._request("POST", json=body, params={"sysparm_input_display_value": "true"})
        result = data.get("result") or {}
        if not result.get("number"):
            raise TicketingError(f"ticket created but no number returned: {_short(str(data))}")
        log.info("Created %s (%s) for %s", result["number"], request.priority, request.correlation_id)
        return TicketResult(number=result["number"], sys_id=result.get("sys_id"))

    def get(self, sys_ids: list[str]) -> dict[str, TicketRecord]:
        found: dict[str, TicketRecord] = {}
        for i in range(0, len(sys_ids), _BATCH):
            for record in self._records("sys_idIN" + ",".join(sys_ids[i:i + _BATCH])):
                if record.sys_id:
                    found[record.sys_id] = record
        return found
