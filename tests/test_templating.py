from datetime import date

from password_expiry.rules import evaluate, group_due
from password_expiry.templating import build_ticket_request, format_expiry
from tests.conftest import make_account


def _request(config, accounts, as_of=date(2026, 11, 24)):
    (group,) = group_due(evaluate(a, as_of, config) for a in accounts)
    return build_ticket_request(group, config)


def test_ticket_follows_template(config):
    request = _request(config, [make_account("svc_kana_le02"), make_account("svc_kana_le01")])

    assert request.short_description == "Password Reset for KANA L&E Service Accounts"
    assert request.catalog_item_name == "New, or Modify Domain Accounts"
    assert request.assignment_group == "Identity & Access Management"
    assert request.client_lob == "KANA L&E"
    assert request.description == (
        "Please update the password for the following service accounts as they will be expiring on 11/29:\n"
        "\n"
        "1. svc_kana_le01 (svc_kana_le01@corp.example.com)\n"
        "2. svc_kana_le02 (svc_kana_le02@corp.example.com)\n"
        "\n"
        "Reset weekdays 4-6 AM EST.\n"
    )


def test_due_date_is_expiry_date(config):
    request = _request(config, [make_account("svc_kana_le01")])
    assert request.due_date == date(2026, 11, 29)


def test_previous_reset_tickets_listed_once(config):
    request = _request(
        config,
        [
            make_account("svc_kana_le01", last_ticket="RITM3865160"),
            make_account("svc_kana_le02", last_ticket="RITM3865160"),
            make_account("svc_kana_le03", last_ticket="RITM3700001"),
            make_account("svc_kana_le04"),
        ],
    )
    assert request.accounts[0].last_ticket == "RITM3865160"
    assert request.description.endswith(
        "Reset weekdays 4-6 AM EST.\n\nPrevious reset request(s): RITM3700001, RITM3865160\n"
    )


def test_catch_up_ticket_is_marked_urgent(config):
    request = _request(config, [make_account("svc_other", expiry=date(2026, 11, 26))])
    assert request.short_description.startswith("URGENT - ")
    assert request.description.startswith("URGENT: these accounts expire in 2 day(s).")
    assert request.description.rstrip().endswith("Reset any time.")


def test_expired_ticket_wording(config):
    request = _request(config, [make_account("svc_other", expiry=date(2026, 11, 23))])
    assert request.description.startswith("URGENT: these accounts EXPIRED on 11/23.")


def test_email_omitted_when_no_domain_mapping(config):
    request = _request(config, [make_account("svc_kana_x", domain="OTHER")])
    assert request.accounts[0].email is None
    assert "1. svc_kana_x\n" in request.description


def test_format_expiry():
    assert format_expiry(date(2026, 9, 1), "{month}/{day}") == "9/1"
    assert format_expiry(date(2026, 9, 1), "{month}/{day}/{year}") == "9/1/2026"


def test_repo_config_is_valid(repo_config):
    assert repo_config.ticket.lead_days == 5
    assert {p.key for p in repo_config.profiles} >= {"kana", "ssis"}
