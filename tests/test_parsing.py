from datetime import date, datetime

import pytest

from password_expiry.config import ColumnMap
from password_expiry.parsing import (
    RowParseError,
    parse_date,
    parse_description,
    parse_policy_days,
    parse_row,
    split_owners,
)
from tests.conftest import make_row


@pytest.mark.parametrize(
    "value, expected",
    [
        (datetime(2026, 11, 29, 0, 0), date(2026, 11, 29)),
        (date(2026, 11, 29), date(2026, 11, 29)),
        ("11/29/2026", date(2026, 11, 29)),
        ("11/29/2026 12:00 AM", date(2026, 11, 29)),
        ("2026-11-29", date(2026, 11, 29)),
        ("9/1/26", date(2026, 9, 1)),
        ("", None),
        (None, None),
    ],
)
def test_parse_date(value, expected):
    assert parse_date(value) == expected


def test_parse_date_rejects_garbage():
    with pytest.raises(ValueError):
        parse_date("next tuesday")


def test_policy_days_and_owners():
    assert parse_policy_days("90 days") == 90
    assert parse_policy_days(90) == 90
    assert parse_policy_days("n/a") is None
    assert split_owners("Alex Rivera; Priya Nair\nSam Patel;") == ["Alex Rivera", "Priya Nair", "Sam Patel"]
    assert split_owners(None) == []


def test_parse_description_labelled():
    parsed = parse_description(
        "Doc: https://kb.example.com/a.docx | Last reset: RITM3865160 | POC: Alex Rivera | KANA L&E"
    )
    assert parsed == {
        "last_ticket": "RITM3865160",
        "doc_link": "https://kb.example.com/a.docx",
        "poc": "Alex Rivera",
        "application": "KANA L&E",
    }


def test_parse_description_unlabelled_purpose():
    parsed = parse_description("ETL and Reporting Processes (SSIS) | Last reset: RITM3801177")
    assert parsed["application"] == "ETL and Reporting Processes (SSIS)"
    assert parsed["last_ticket"] == "RITM3801177"


def test_parse_row_derives_expiry_from_last_reset():
    row = make_row("5", "svc_x", None, **{"Last Reset": "09/01/2026"})
    account = parse_row(row, ColumnMap())
    assert account.expiration_date == date(2026, 11, 30)


def test_parse_row_header_case_insensitive():
    row = make_row("5", "svc_x", date(2026, 11, 29))
    row.values["ACCOUNT NAME "] = row.values.pop("Account Name")
    assert parse_row(row, ColumnMap()).account_name == "svc_x"


def test_parse_row_missing_dates_raises_with_name():
    with pytest.raises(RowParseError) as info:
        parse_row(make_row("7", "svc_nodates", None), ColumnMap())
    assert info.value.account_name == "svc_nodates"


def test_parse_row_missing_name_raises():
    with pytest.raises(RowParseError):
        parse_row(make_row("8", "", date(2026, 11, 29)), ColumnMap())
