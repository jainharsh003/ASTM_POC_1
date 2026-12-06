"""Turn raw list rows into Account objects. Tolerant of the messy formats SharePoint exports produce."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from .config import ColumnMap
from .models import Account, SourceRow

_DATE_FORMATS = ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y", "%d-%b-%Y", "%d %b %Y", "%b %d, %Y")

_RITM_RE = re.compile(r"\bRITM\d{5,}\b", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s|;,]+", re.IGNORECASE)
_POC_RE = re.compile(r"\bPOC\s*[:\-]\s*([^|;\n]+)", re.IGNORECASE)
_APP_RE = re.compile(r"\b(?:Application|App|Purpose)\s*[:\-]\s*([^|;\n]+)", re.IGNORECASE)
_LABELLED_SEGMENT_RE = re.compile(r"^\s*(?:doc|link|last reset|poc)\b", re.IGNORECASE)
_OWNER_SPLIT_RE = re.compile(r"[;\n]+")


class RowParseError(ValueError):
    def __init__(self, message: str, account_name: str | None = None) -> None:
        super().__init__(message)
        self.account_name = account_name


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _clean(value)
    # SharePoint exports sometimes include a time component: "11/29/2026 12:00 AM"
    text = text.split(" ")[0] if re.match(r"^\d{1,2}/\d{1,2}/\d{2,4}\s", text) else text
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognised date: {value!r}")


def parse_policy_days(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value)
    match = re.search(r"\d+", str(value))
    return int(match.group()) if match else None


def split_owners(value: Any) -> list[str]:
    """Owner is a multi-person field. Exports separate people with ';' or new lines."""
    text = _clean(value)
    if not text:
        return []
    owners = [part.strip() for part in _OWNER_SPLIT_RE.split(text)]
    return [o for o in owners if o]


def parse_description(text: str) -> dict[str, str | None]:
    """Pull doc link, last ticket, POC and application out of the free-text Description."""
    tickets = _RITM_RE.findall(text)
    url = _URL_RE.search(text)
    poc = _POC_RE.search(text)
    app = _APP_RE.search(text)

    application = app.group(1).strip() if app else None
    if application is None:
        # Unlabelled purpose, e.g. "ETL and Reporting Processes (SSIS)": take the first
        # segment that is not a link, ticket reference or POC.
        for segment in re.split(r"[|\n]", text):
            segment = segment.strip()
            if (
                segment
                and not _URL_RE.search(segment)
                and not _RITM_RE.search(segment)
                and not _LABELLED_SEGMENT_RE.match(segment)
            ):
                application = segment
                break

    return {
        "last_ticket": tickets[-1].upper() if tickets else None,
        "doc_link": url.group(0) if url else None,
        "poc": poc.group(1).strip() if poc else None,
        "application": application,
    }


def parse_row(row: SourceRow, columns: ColumnMap) -> Account:
    values = {str(k).strip().casefold(): v for k, v in row.values.items() if k is not None}

    def get(column: str) -> Any:
        return values.get(column.strip().casefold())

    name = _clean(get(columns.account_name))
    if not name:
        raise RowParseError(f"row {row.row_id}: missing account name")

    try:
        last_reset = parse_date(get(columns.last_reset))
        expiration = parse_date(get(columns.expiration_date))
    except ValueError as exc:
        raise RowParseError(f"row {row.row_id}: {exc}", account_name=name) from exc

    policy_days = parse_policy_days(get(columns.policy))
    if expiration is None and last_reset is not None and policy_days:
        expiration = last_reset + timedelta(days=policy_days)
    if expiration is None:
        raise RowParseError(
            f"row {row.row_id}: no Expiration Date and cannot derive it from Last Reset + policy",
            account_name=name,
        )

    description = _clean(get(columns.description))
    return Account(
        row_id=row.row_id,
        account_name=name,
        domain=_clean(get(columns.domain)),
        status=_clean(get(columns.status)),
        last_reset=last_reset,
        policy_days=policy_days,
        expiration_date=expiration,
        owners=split_owners(get(columns.owner)),
        description=description,
        **parse_description(description),
    )
