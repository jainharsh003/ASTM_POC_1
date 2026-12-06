"""ServiceNow Service Catalog client.

Uses the standard REST endpoints, so the same code works against the local mock,
a free Personal Developer Instance and the production instance:

  POST /api/sn_sc/servicecatalog/items/{item_sys_id}/order_now  -> creates REQ + RITM
  GET  /api/now/table/sc_req_item?sysparm_query=request=<sys_id> -> look up the RITM number
  PATCH /api/now/table/sc_req_item/{ritm_sys_id}                  -> set the RITM due date
"""

from __future__ import annotations

import logging
import re

import httpx

from ..config import ServiceNowVariables
from ..models import TicketRequest, TicketResult, TicketState
from ..ports import TicketSubmissionError

log = logging.getLogger(__name__)

_TAG_RE = re.compile(r"<[^>]+>")


def _short(text: str, limit: int = 200) -> str:
    """One-line, tag-free excerpt of a response body for logs and the ticket log."""
    text = " ".join(_TAG_RE.sub(" ", text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


class ServiceNowCatalogGateway:
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        catalog_item_sys_id: str,
        variable_names: ServiceNowVariables | None = None,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
        set_due_date: bool = True,
    ) -> None:
        self.catalog_item_sys_id = catalog_item_sys_id
        self.variable_names = variable_names or ServiceNowVariables()
        self.set_due_date = set_due_date
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"),
            auth=(username, password),
            timeout=timeout,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def build_payload(self, request: TicketRequest) -> dict:
        names = self.variable_names
        variables = {
            names.requested_for: request.requested_for,
            names.location: request.location,
            names.client_lob: request.client_lob,
            names.short_description: request.short_description,
            names.description: request.description,
            names.assignment_group: request.assignment_group,
            names.expiration_date: request.expiration_date.isoformat(),
        }
        return {"sysparm_quantity": "1", "variables": variables}

    def submit(self, request: TicketRequest) -> TicketResult:
        try:
            order = self._client.post(
                f"/api/sn_sc/servicecatalog/items/{self.catalog_item_sys_id}/order_now",
                json=self.build_payload(request),
            )
            order.raise_for_status()
            order_result = order.json().get("result") or {}
            request_sys_id = order_result.get("sys_id") or order_result.get("request_id")
            request_number = order_result.get("number") or order_result.get("request_number")
            if not request_sys_id:
                raise TicketSubmissionError(f"order_now returned no request sys_id: {_short(order.text)}")

            items = self._client.get(
                "/api/now/table/sc_req_item",
                params={
                    "sysparm_query": f"request={request_sys_id}",
                    "sysparm_fields": "number,sys_id",
                    "sysparm_limit": "1",
                },
            )
            items.raise_for_status()
            rows = items.json().get("result") or []
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            hint = {
                401: " (check PWEXP_SNOW_USERNAME / PWEXP_SNOW_PASSWORD)",
                403: " (the user lacks the role needed to order this catalog item)",
                404: " (check PWEXP_SNOW_BASE_URL and PWEXP_SNOW_CATALOG_ITEM_SYS_ID)",
            }.get(code, "")
            raise TicketSubmissionError(
                f"ServiceNow returned HTTP {code}{hint}: {_short(exc.response.text)}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise TicketSubmissionError(f"ServiceNow call failed: {exc}") from exc

        if not rows:
            raise TicketSubmissionError(f"no RITM found for request {request_number or request_sys_id}")

        result = TicketResult(
            ritm_number=rows[0]["number"],
            request_number=request_number,
            sys_id=rows[0].get("sys_id"),
        )
        log.info("Created %s (%s) for %s", result.ritm_number, request_number, request.group_key)
        if self.set_due_date and result.sys_id:
            self._set_due_date(result, request)
        return result

    def _set_due_date(self, result: TicketResult, request: TicketRequest) -> None:
        """Best effort: the RITM already exists, so a failure here must not fail the submission
        (that would make the next run raise a duplicate). It is logged for follow-up instead."""
        due = f"{request.due_date.isoformat()} 00:00:00"
        try:
            response = self._client.patch(
                f"/api/now/table/sc_req_item/{result.sys_id}",
                json={"due_date": due},
                params={"sysparm_fields": "number,due_date"},
            )
            response.raise_for_status()
            log.info("Set due date %s on %s", due, result.ritm_number)
        except httpx.HTTPStatusError as exc:
            log.warning(
                "Could not set due date on %s: HTTP %s %s",
                result.ritm_number, exc.response.status_code, _short(exc.response.text),
            )
        except httpx.HTTPError as exc:
            log.warning("Could not set due date on %s: %s", result.ritm_number, exc)

    def fetch_states(self, sys_ids: list[str]) -> dict[str, TicketState]:
        """Read RITM states (display values, e.g. 'Open', 'Closed Complete')."""
        if not sys_ids:
            return {}
        try:
            response = self._client.get(
                "/api/now/table/sc_req_item",
                params={
                    "sysparm_query": "sys_idIN" + ",".join(sys_ids),
                    "sysparm_fields": "sys_id,number,state,close_notes",
                    "sysparm_display_value": "true",
                    "sysparm_limit": str(len(sys_ids)),
                },
            )
            response.raise_for_status()
            rows = response.json().get("result") or []
        except httpx.HTTPStatusError as exc:
            raise TicketSubmissionError(
                f"ServiceNow status check returned HTTP {exc.response.status_code}: {_short(exc.response.text)}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise TicketSubmissionError(f"ServiceNow status check failed: {exc}") from exc
        return {
            row["sys_id"]: TicketState(
                sys_id=row["sys_id"],
                number=row.get("number", ""),
                state=str(row.get("state", "")),
                close_notes=row.get("close_notes") or None,
            )
            for row in rows
            if row.get("sys_id")
        }

    def update_ritm(self, sys_id: str, fields: dict) -> None:
        """Generic RITM update (used by the demo's simulated IAM agent)."""
        response = self._client.patch(f"/api/now/table/sc_req_item/{sys_id}", json=fields)
        response.raise_for_status()
