from datetime import date

import pytest

from password_expiry.models import SkipReason
from password_expiry.rules import evaluate, group_due, match_profile, ticket_date_for
from tests.conftest import make_account

# Calendar reference: 2026-11-24 Tue, 11-27 Fri, 11-29 Sun, 12-01 Tue, 12-03 Thu


@pytest.mark.parametrize(
    "expiry, expected",
    [
        (date(2026, 11, 29), date(2026, 11, 24)),  # Sun - 5 = Tue
        (date(2026, 12, 3), date(2026, 11, 27)),   # Thu - 5 = Sat -> Fri
        (date(2026, 12, 4), date(2026, 11, 27)),   # Fri - 5 = Sun -> Fri
        (date(2026, 12, 7), date(2026, 12, 2)),    # Mon - 5 = Wed
    ],
)
def test_ticket_date_moves_off_weekends(expiry, expected):
    assert ticket_date_for(expiry, 5) == expected


def test_ticket_date_without_weekend_shift():
    assert ticket_date_for(date(2026, 12, 3), 5, skip_weekends=False) == date(2026, 11, 28)


def test_ticket_date_skips_holidays_then_weekend():
    # Fri 11-27 is a holiday -> Thu 11-26
    assert ticket_date_for(date(2026, 12, 3), 5, holidays=[date(2026, 11, 27)]) == date(2026, 11, 26)


def test_due_on_ticket_date(config):
    ev = evaluate(make_account(expiry=date(2026, 11, 29)), date(2026, 11, 24), config)
    assert ev.due and not ev.catch_up and ev.days_to_expiry == 5


def test_not_due_before_ticket_date(config):
    ev = evaluate(make_account(expiry=date(2026, 11, 29)), date(2026, 11, 23), config)
    assert ev.reason is SkipReason.NOT_DUE


def test_catch_up_inside_window(config):
    ev = evaluate(make_account(expiry=date(2026, 11, 26)), date(2026, 11, 24), config)
    assert ev.due and ev.catch_up and ev.days_to_expiry == 2


def test_other_team_is_skipped(config):
    ev = evaluate(make_account(owners=["Morgan Lee"]), date(2026, 11, 24), config)
    assert ev.reason is SkipReason.NOT_TEAM


def test_owner_matching_ignores_case_and_spaces(config):
    ev = evaluate(make_account(owners=["  alex   RIVERA "]), date(2026, 11, 24), config)
    assert ev.due


def test_excluded_pattern_wins_even_if_team_owns_it(config):
    account = make_account("SQL_SVR_DCSTWSQL02", owners=["Alex Rivera"])
    assert evaluate(account, date(2026, 11, 24), config).reason is SkipReason.EXCLUDED


def test_inactive_is_skipped(config):
    ev = evaluate(make_account(status="Disabled"), date(2026, 11, 24), config)
    assert ev.reason is SkipReason.INACTIVE


def test_recently_expired_still_raised(config):
    ev = evaluate(make_account(expiry=date(2026, 11, 22)), date(2026, 11, 24), config)
    assert ev.due and ev.days_to_expiry == -2


def test_long_expired_is_stale(config):
    ev = evaluate(make_account(expiry=date(2026, 10, 1)), date(2026, 11, 24), config)
    assert ev.reason is SkipReason.STALE


def test_expired_skipped_when_disabled(config):
    config.ticket.raise_for_expired = False
    ev = evaluate(make_account(expiry=date(2026, 11, 22)), date(2026, 11, 24), config)
    assert ev.reason is SkipReason.EXPIRED


def test_profile_by_pattern_keyword_and_default(config):
    profiles, default = config.profiles, config.default_profile
    assert match_profile(make_account("svc_kana_le01"), profiles, default).key == "kana"
    assert match_profile(make_account("svc_chat", description="KANA L&E"), profiles, default).key == "kana"
    assert match_profile(make_account("svc_other"), profiles, default).key == "general"


def test_grouping_by_expiry_and_profile(config):
    as_of = date(2026, 11, 24)
    accounts = [make_account(f"svc_kana_le{i:02d}") for i in range(10, 0, -1)]
    accounts += [
        make_account("svc_other01"),                                # same date, other profile
        make_account("svc_kana_le99", expiry=date(2026, 11, 26)),  # other date
        make_account("svc_kana_le01"),                              # duplicate row
    ]
    groups = group_due(evaluate(a, as_of, config) for a in accounts)

    assert [(g.expiration_date, g.profile.key, len(g.accounts)) for g in groups] == [
        (date(2026, 11, 26), "kana", 1),
        (date(2026, 11, 29), "general", 1),
        (date(2026, 11, 29), "kana", 10),
    ]
    assert groups[2].accounts[0].account_name == "svc_kana_le01"  # sorted
    assert groups[0].catch_up and not groups[2].catch_up


def test_group_excludes_not_due(config):
    as_of = date(2026, 11, 24)
    evs = [evaluate(make_account(owners=["Morgan Lee"]), as_of, config)]
    assert group_due(evs) == []
