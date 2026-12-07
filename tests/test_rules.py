from datetime import date, timedelta

import pytest

from password_expiry.models import Flag, Outcome, ServiceAccount, SourceRow
from password_expiry.parsing import RowError, parse_iso_date, parse_record
from password_expiry.rules import correlation_id, evaluate, in_service_account_ou, priority_for

RUN = date(2026, 12, 7)
OU = "OU=ServiceAccounts,DC=corp,DC=example,DC=local"


def account(days_left: int | None = 10, **kw) -> ServiceAccount:
    last_set = None if days_left is None else RUN + timedelta(days=days_left) - timedelta(days=90)
    base = dict(row_id="2", account_name="svc_test", domain="corp.example.local", ou=OU,
                owner_name="Test Owner", owner_email="test.owner@example.com", password_last_set=last_set)
    base.update(kw)
    return ServiceAccount(**base)


@pytest.mark.parametrize("days,expected", [
    (60, None), (15, None), (14, "P4"), (8, "P4"), (7, "P3"), (4, "P3"), (3, "P2"), (0, "P2"), (-1, "P1"), (-30, "P1"),
])
def test_priority_bands(config, days, expected):
    result = evaluate(account(days), RUN, config)
    assert result.priority == expected
    assert result.days_left == days
    assert result.outcome is (Outcome.OUTSIDE_WINDOW if expected is None else Outcome.PENDING)


def test_priority_for_uses_configured_rules(config):
    assert priority_for(14, config.policy.priority_rules) == "P4"
    assert priority_for(15, config.policy.priority_rules) is None


def test_expiry_and_correlation_id(config):
    result = evaluate(account(14), RUN, config)
    assert result.expiry_date == date(2026, 12, 21)
    assert result.correlation_id == "svc_test_2026-12-21" == correlation_id("svc_test", date(2026, 12, 21))


def test_expired_flag_and_no_owner_routing(config):
    expired = evaluate(account(-2), RUN, config)
    assert Flag.EXPIRED in expired.flags and expired.assignment_group == "IAM-Operations"
    no_owner = evaluate(account(10, owner_name=None, owner_email=None), RUN, config)
    assert Flag.NO_OWNER in no_owner.flags
    assert no_owner.assignment_group == "IAM-ServiceAccounts-Unassigned"


def test_exclusions_take_precedence(config):
    assert evaluate(account(5, enabled=False), RUN, config).outcome is Outcome.EXCLUDED_DISABLED
    never = evaluate(account(-500, password_never_expires=True), RUN, config)
    assert never.outcome is Outcome.EXCLUDED_NEVER_EXPIRES and never.days_left is None
    outside = evaluate(account(3, ou="OU=Workstations,DC=corp,DC=example,DC=local"), RUN, config)
    assert outside.outcome is Outcome.IGNORED_OUTSIDE_OU


def test_missing_date_is_data_error(config):
    assert evaluate(account(None), RUN, config).outcome is Outcome.DATA_ERROR


@pytest.mark.parametrize("ou,inside", [
    (OU, True),
    ("OU=Apps,OU=ServiceAccounts,DC=corp,DC=example,DC=local", True),
    ("ou=serviceaccounts, dc=corp, dc=example, dc=local", True),
    ("OU=Workstations,DC=corp,DC=example,DC=local", False),
    ("OU=ServiceAccounts,DC=other,DC=example,DC=local", False),
    ("", False),
])
def test_ou_scope(ou, inside):
    assert in_service_account_ou(ou, OU) is inside


def test_run_date_is_configurable(config):
    a = account(14)
    assert evaluate(a, RUN, config).priority == "P4"
    assert evaluate(a, RUN + timedelta(days=11), config).priority == "P2"


# --- parsing ---------------------------------------------------------------------------------------

def row(**values) -> SourceRow:
    base = {"account_name": "svc_x", "domain": "corp.example.local", "ou": OU, "owner_name": "A B",
            "owner_email": "a.b@example.com", "password_last_set": "2026-09-22",
            "password_never_expires": "false", "enabled": "true"}
    base.update(values)
    return SourceRow("2", base)


def test_parse_valid_record():
    acc = parse_record(row())
    assert acc.password_last_set == date(2026, 9, 22) and acc.enabled and not acc.password_never_expires


@pytest.mark.parametrize("value", ["07/09/2026", "2026/09/22", "22-09-2026", "2026-13-01", "yesterday"])
def test_invalid_dates_are_findings_not_crashes(value):
    acc = parse_record(row(password_last_set=value))
    assert acc.password_last_set is None and acc.date_issue


def test_invalid_email_kept_as_finding():
    acc = parse_record(row(owner_email="a.b(at)example.com"))
    assert acc.owner_email is None and acc.invalid_owner_email == "a.b(at)example.com" and acc.has_owner


def test_bad_boolean_and_missing_name_raise_row_error():
    with pytest.raises(RowError):
        parse_record(row(enabled="maybe"))
    with pytest.raises(RowError):
        parse_record(row(account_name=" "))


def test_parse_iso_date():
    assert parse_iso_date("2026-12-07") == date(2026, 12, 7)
    assert parse_iso_date("") is None
