"""Build the ServiceNow ticket from a group of accounts using the fixed template."""

from __future__ import annotations

from datetime import date
from functools import lru_cache

from jinja2 import Environment, PackageLoader, StrictUndefined

from .config import AppConfig
from .models import Account, TicketAccount, TicketRequest
from .rules import TicketGroup

TEMPLATE_NAME = "ticket_description.j2"
URGENT_PREFIX = "URGENT - "


@lru_cache(maxsize=1)
def _environment() -> Environment:
    return Environment(
        loader=PackageLoader("password_expiry", "templates"),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        autoescape=False,  # plain-text ticket body, not HTML
    )


def format_expiry(day: date, fmt: str) -> str:
    return fmt.format(month=day.month, day=day.day, year=day.year)


def email_for(account: Account, config: AppConfig) -> str | None:
    if "@" in account.account_name:
        return account.account_name
    domain = config.email_domain_for(account.domain)
    return f"{account.account_name}@{domain}" if domain else None


def build_ticket_request(group: TicketGroup, config: AppConfig) -> TicketRequest:
    profile = group.profile
    timing_note = config.timing_notes[profile.timing]
    expiry_display = format_expiry(group.expiration_date, config.ticket.date_format)
    accounts = [
        TicketAccount(
            account_name=a.account_name,
            domain=a.domain,
            email=email_for(a, config),
            last_ticket=a.last_ticket,
        )
        for a in group.accounts
    ]
    previous_tickets = sorted({a.last_ticket for a in accounts if a.last_ticket})

    description = _environment().get_template(TEMPLATE_NAME).render(
        accounts=accounts,
        previous_tickets=previous_tickets,
        expiry_display=expiry_display,
        timing_note=timing_note,
        catch_up=group.catch_up,
        days_to_expiry=group.days_to_expiry,
        lead_days=config.ticket.lead_days,
    ).strip() + "\n"

    short_description = profile.short_description
    if group.catch_up:
        short_description = URGENT_PREFIX + short_description

    return TicketRequest(
        group_key=group.key,
        profile_key=profile.key,
        expiration_date=group.expiration_date,
        due_date=group.expiration_date,
        ticket_date=group.ticket_date,
        days_to_expiry=group.days_to_expiry,
        catch_up=group.catch_up,
        catalog_item_name=config.ticket.catalog_item_name,
        assignment_group=config.ticket.assignment_group,
        opened_by=config.ticket.opened_by,
        requested_for=profile.requested_for,
        location=profile.location,
        client_lob=profile.client_lob,
        timing_note=timing_note,
        short_description=short_description,
        description=description,
        accounts=accounts,
    )
