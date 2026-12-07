"""Validate raw directory records. Data-quality problems become findings, never crashes."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from .models import ServiceAccount, SourceRow

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_TRUE = {"true", "yes", "y", "1"}
_FALSE = {"false", "no", "n", "0"}


class RowError(ValueError):
    """The record cannot be used at all (reported as a data error)."""

    def __init__(self, message: str, account_name: str | None = None) -> None:
        super().__init__(message)
        self.account_name = account_name


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def parse_bool(value: Any, *, default: bool) -> bool:
    if value is None or _text(value) == "":
        return default
    if isinstance(value, bool):
        return value
    text = _text(value).casefold()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"not a boolean: {value!r}")


def parse_iso_date(value: Any) -> date | None:
    """Dates must be ISO 8601 (YYYY-MM-DD). Anything else is an invalid date format."""
    if value is None or _text(value) == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ValueError(f"invalid date format {text!r} (expected YYYY-MM-DD)")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"invalid date {text!r}") from exc


def is_valid_email(value: str) -> bool:
    return bool(_EMAIL_RE.fullmatch(value))


def parse_record(row: SourceRow) -> ServiceAccount:
    v = {str(k).strip().casefold(): val for k, val in row.values.items() if k is not None}
    name = _text(v.get("account_name"))
    if not name:
        raise RowError(f"row {row.row_id}: missing account_name")

    try:
        enabled = parse_bool(v.get("enabled"), default=True)
        never_expires = parse_bool(v.get("password_never_expires"), default=False)
    except ValueError as exc:
        raise RowError(f"row {row.row_id}: {exc}", name) from exc

    date_issue = None
    try:
        last_set = parse_iso_date(v.get("password_last_set"))
        if last_set is None:
            date_issue = "missing password_last_set"
    except ValueError as exc:
        last_set, date_issue = None, str(exc)

    owner_name = _text(v.get("owner_name")) or None
    raw_email = _text(v.get("owner_email"))
    owner_email, invalid_email = None, None
    if raw_email:
        if is_valid_email(raw_email):
            owner_email = raw_email
        else:
            invalid_email = raw_email

    return ServiceAccount(
        row_id=row.row_id,
        account_name=name,
        domain=_text(v.get("domain")),
        ou=_text(v.get("ou")),
        description=_text(v.get("description")),
        application=_text(v.get("application")),
        server=_text(v.get("server")),
        owner_name=owner_name,
        owner_email=owner_email,
        password_last_set=last_set,
        password_never_expires=never_expires,
        enabled=enabled,
        date_issue=date_issue,
        invalid_owner_email=invalid_email,
    )
