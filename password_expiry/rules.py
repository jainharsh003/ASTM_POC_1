"""Business rules (brief section 3.1). Pure functions: no I/O, no system clock."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta

from .config import AppConfig, PriorityRule
from .models import AccountResult, Flag, Outcome, ServiceAccount


def expiry_date(password_last_set: date, max_age_days: int) -> date:
    return password_last_set + timedelta(days=max_age_days)


def days_left(expiry: date, run_date: date) -> int:
    return (expiry - run_date).days


def priority_for(days: int, rules: Iterable[PriorityRule]) -> str | None:
    """First rule whose max_days_left >= days. None = outside every band."""
    for rule in rules:
        if days <= rule.max_days_left:
            return rule.priority
    return None


def _ou_parts(ou: str) -> list[str]:
    return [p.strip().casefold() for p in ou.split(",") if p.strip()]


def in_service_account_ou(ou: str, base_ou: str) -> bool:
    """True if `ou` is the service-account OU or a child of it."""
    parts, base = _ou_parts(ou), _ou_parts(base_ou)
    return bool(parts) and len(parts) >= len(base) and parts[-len(base):] == base


def correlation_id(account_name: str, expiry: date) -> str:
    return f"{account_name}_{expiry.isoformat()}"


def evaluate(account: ServiceAccount, run_date: date, config: AppConfig) -> AccountResult:
    """Decide what to do with one account. In-window accounts come back as PENDING:
    the duplicate check and ticket creation happen in the job."""
    policy, ticketing = config.policy, config.ticketing
    result = AccountResult(row_id=account.row_id, account_name=account.account_name,
                           outcome=Outcome.PENDING, account=account)

    if not in_service_account_ou(account.ou, policy.service_account_ou):
        result.outcome = Outcome.IGNORED_OUTSIDE_OU
        result.note = f"OU '{account.ou or '(blank)'}' is outside {policy.service_account_ou}"
        return result
    if account.password_last_set is not None and not account.password_never_expires:
        # shown in the report for disabled accounts too
        expiry = expiry_date(account.password_last_set, policy.max_password_age_days)
        result.expiry_date, result.days_left = expiry, days_left(expiry, run_date)
        result.correlation_id = correlation_id(account.account_name, expiry)
    if not account.enabled:
        result.outcome = Outcome.EXCLUDED_DISABLED
        result.note = "account is disabled: no ticket"
        return result
    if account.password_never_expires:
        result.outcome = Outcome.EXCLUDED_NEVER_EXPIRES
        result.note = "password never expires: no ticket, listed for audit"
        return result
    if account.password_last_set is None or result.days_left is None:
        result.outcome = Outcome.DATA_ERROR
        result.note = account.date_issue or "missing password_last_set"
        return result

    left = result.days_left

    if left > policy.threshold_days:
        result.outcome = Outcome.OUTSIDE_WINDOW
        return result

    result.priority = priority_for(left, policy.priority_rules)
    if left < 0:
        result.flags.append(Flag.EXPIRED)
    if not account.has_owner:
        result.flags.append(Flag.NO_OWNER)
        result.assignment_group = ticketing.default_group
    else:
        result.assignment_group = ticketing.assignment_group
    if account.invalid_owner_email:
        result.flags.append(Flag.INVALID_OWNER_EMAIL)
    return result
