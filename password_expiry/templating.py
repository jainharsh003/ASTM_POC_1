"""Build the ticket (brief section 3.6). Never includes passwords or secrets."""

from __future__ import annotations

from datetime import timedelta
from functools import lru_cache

from jinja2 import Environment, PackageLoader, StrictUndefined

from .config import AppConfig
from .models import AccountResult, TicketRequest


@lru_cache(maxsize=1)
def _environment() -> Environment:
    return Environment(
        loader=PackageLoader("password_expiry", "templates"),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,  # plain-text ticket body
    )


def build_ticket_request(result: AccountResult, config: AppConfig) -> TicketRequest:
    account = result.account
    if account is None or result.expiry_date is None or result.days_left is None or result.priority is None:
        raise ValueError(f"{result.account_name}: not a ticket candidate")
    t = config.ticketing
    window_start = result.expiry_date - timedelta(days=config.policy.threshold_days)
    short = t.short_description.format(account_name=account.account_name,
                                       expiry_date=result.expiry_date.isoformat())
    description = _environment().get_template("ticket_description.j2").render(
        a=account,
        last_set=account.password_last_set.isoformat() if account.password_last_set else "-",
        expiry=result.expiry_date.isoformat(),
        days_left=result.days_left,
        priority=result.priority,
        group=result.assignment_group,
        correlation_id=result.correlation_id,
        window_start=window_start.isoformat(),
        threshold=config.policy.threshold_days,
        max_age=config.policy.max_password_age_days,
        footer=t.footer,
    ).strip() + "\n"
    if account.owner_name and account.owner_email:
        requested_for = f"{account.owner_name} <{account.owner_email}>"
    else:
        requested_for = account.owner_name or account.owner_email
    return TicketRequest(
        correlation_id=result.correlation_id or "",
        account_name=account.account_name,
        priority=result.priority,
        short_description=short,
        description=description,
        category=t.category,
        assignment_group=result.assignment_group or t.assignment_group,
        requested_for=requested_for,
        requested_for_email=account.owner_email,
        expiry_date=result.expiry_date,
        days_left=result.days_left,
        domain=account.domain,
        ou=account.ou,
        application=account.application,
        server=account.server,
        account_description=account.description,
        password_last_set=account.password_last_set,
        window_start=window_start,
    )
