"""Business rules. Pure functions: no I/O, no system clock, so they are easy to test and review."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from fnmatch import fnmatchcase

from .config import AppConfig, AppProfile
from .models import Account, SkipReason


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def _matches_any(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(name.casefold(), p.casefold()) for p in patterns)


def is_active(account: Account, active_statuses: Iterable[str]) -> bool:
    return _norm(account.status) in {_norm(s) for s in active_statuses}


def is_excluded(account: Account, patterns: Iterable[str]) -> bool:
    return _matches_any(account.account_name, patterns)


def is_team_account(account: Account, members: Iterable[str]) -> bool:
    team = {_norm(m) for m in members}
    return any(_norm(owner) in team for owner in account.owners)


def ticket_date_for(
    expiry: date,
    lead_days: int,
    *,
    skip_weekends: bool = True,
    holidays: Iterable[date] = (),
) -> date:
    """Day the ticket should be raised: expiry - lead_days, moved back off weekends/holidays."""
    holiday_set = set(holidays)
    day = expiry - timedelta(days=lead_days)
    while (skip_weekends and day.weekday() >= 5) or day in holiday_set:
        day -= timedelta(days=1)
    return day


def match_profile(account: Account, profiles: Iterable[AppProfile], default: AppProfile) -> AppProfile:
    haystack = f"{account.application or ''} {account.description}".casefold()
    for profile in profiles:
        if _matches_any(account.account_name, profile.match.account_patterns):
            return profile
        if any(k.casefold() in haystack for k in profile.match.description_keywords):
            return profile
    return default


@dataclass(frozen=True)
class Evaluation:
    account: Account
    profile: AppProfile
    ticket_date: date
    days_to_expiry: int
    catch_up: bool
    reason: SkipReason | None = None
    detail: str = ""

    @property
    def due(self) -> bool:
        return self.reason is None


def evaluate(account: Account, as_of: date, config: AppConfig) -> Evaluation:
    """Decide whether an account needs a ticket today, and why not if it doesn't."""
    ticket_cfg = config.ticket
    profile = match_profile(account, config.profiles, config.default_profile)
    ticket_day = ticket_date_for(
        account.expiration_date,
        ticket_cfg.lead_days,
        skip_weekends=ticket_cfg.skip_weekends,
        holidays=ticket_cfg.holidays,
    )
    days_to_expiry = (account.expiration_date - as_of).days

    def result(reason: SkipReason | None = None, detail: str = "") -> Evaluation:
        return Evaluation(
            account=account,
            profile=profile,
            ticket_date=ticket_day,
            days_to_expiry=days_to_expiry,
            catch_up=as_of > ticket_day,
            reason=reason,
            detail=detail,
        )

    if not is_active(account, config.eligibility.active_statuses):
        return result(SkipReason.INACTIVE, f"status is '{account.status or 'blank'}'")
    if is_excluded(account, config.eligibility.exclude_account_patterns):
        return result(SkipReason.EXCLUDED, "matches an excluded account pattern")
    if not is_team_account(account, config.team.members):
        owners = ", ".join(account.owners) or "none"
        return result(SkipReason.NOT_TEAM, f"owners: {owners}")
    if days_to_expiry < 0:
        if not ticket_cfg.raise_for_expired:
            return result(SkipReason.EXPIRED, f"expired {-days_to_expiry} day(s) ago")
        if -days_to_expiry > ticket_cfg.max_overdue_days:
            return result(SkipReason.STALE, f"expired {-days_to_expiry} day(s) ago; list data looks stale")
    if as_of < ticket_day:
        return result(SkipReason.NOT_DUE, f"ticket due on {ticket_day.isoformat()}")
    return result()


@dataclass
class TicketGroup:
    expiration_date: date
    profile: AppProfile
    evaluations: list[Evaluation]

    @property
    def key(self) -> str:
        return f"{self.expiration_date.isoformat()}:{self.profile.key}"

    @property
    def accounts(self) -> list[Account]:
        return [e.account for e in self.evaluations]

    @property
    def ticket_date(self) -> date:
        return min(e.ticket_date for e in self.evaluations)

    @property
    def catch_up(self) -> bool:
        return any(e.catch_up for e in self.evaluations)

    @property
    def days_to_expiry(self) -> int:
        return min(e.days_to_expiry for e in self.evaluations)


def group_due(evaluations: Iterable[Evaluation]) -> list[TicketGroup]:
    """One ticket per (expiry date, application profile). Duplicate rows are collapsed."""
    groups: dict[tuple[date, str], TicketGroup] = {}
    seen: set[str] = set()
    for ev in evaluations:
        if not ev.due or ev.account.key in seen:
            continue
        seen.add(ev.account.key)
        group_key = (ev.account.expiration_date, ev.profile.key)
        if group_key not in groups:
            groups[group_key] = TicketGroup(ev.account.expiration_date, ev.profile, [])
        groups[group_key].evaluations.append(ev)

    ordered = sorted(groups.values(), key=lambda g: (g.expiration_date, g.profile.key))
    for group in ordered:
        group.evaluations.sort(key=lambda e: e.account.account_name.casefold())
    return ordered
