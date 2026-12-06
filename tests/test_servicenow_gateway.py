"""The real HTTP gateway against the mock ServiceNow app (in-process, no network)."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from mock_servicenow import create_app
from password_expiry.adapters.servicenow import ServiceNowCatalogGateway
from password_expiry.models import TicketAccount, TicketRequest
from password_expiry.ports import TicketSubmissionError


def _request() -> TicketRequest:
    return TicketRequest(
        group_key="2026-11-29:kana",
        profile_key="kana",
        expiration_date=date(2026, 11, 29),
        due_date=date(2026, 11, 29),
        ticket_date=date(2026, 11, 24),
        days_to_expiry=5,
        catch_up=False,
        catalog_item_name="New, or Modify Domain Accounts",
        assignment_group="Identity & Access Management",
        opened_by="Alex Rivera",
        requested_for="Alex Rivera",
        location="WAH",
        client_lob="KANA L&E",
        timing_note="Reset weekdays 4-6 AM EST.",
        short_description="Password Reset for KANA L&E Service Accounts",
        description="Please update the password...",
        accounts=[TicketAccount(account_name="svc_kana_le01", domain="CORP")],
    )


@pytest.fixture
def app():
    return create_app(data_path=None)


def _gateway(app, auth=("admin", "admin")):
    client = TestClient(app, base_url="http://mock")
    client.auth = auth
    return ServiceNowCatalogGateway("http://mock", *auth, catalog_item_sys_id="item1", client=client)


def test_submit_returns_ritm(app):
    result = _gateway(app).submit(_request())
    assert result.ritm_number == "RITM3900001"
    assert result.request_number == "REQ2100001"

    (ticket,) = app.state.store.tickets
    assert ticket["cat_item"] == "item1"
    assert ticket["variables"]["assignment_group"] == "Identity & Access Management"
    assert ticket["variables"]["expiration_date"] == "2026-11-29"
    assert ticket["due_date"] == "2026-11-29 00:00:00"


def test_due_date_failure_does_not_fail_submission(app, caplog):
    app.state.store.fail_patch = True
    result = _gateway(app).submit(_request())

    assert result.ritm_number == "RITM3900001"  # ticket exists, so it must count as raised
    assert app.state.store.tickets[0]["due_date"] == ""
    assert "Could not set due date on RITM3900001" in caplog.text


def test_due_date_can_be_disabled(app):
    client = TestClient(app, base_url="http://mock")
    client.auth = ("admin", "admin")
    gateway = ServiceNowCatalogGateway(
        "http://mock", "admin", "admin", catalog_item_sys_id="item1", client=client, set_due_date=False
    )
    gateway.submit(_request())
    assert app.state.store.tickets[0]["due_date"] == ""


def test_server_error_becomes_submission_error(app):
    app.state.store.fail_next = 1
    with pytest.raises(TicketSubmissionError, match="HTTP 500"):
        _gateway(app).submit(_request())


def test_bad_credentials(app):
    with pytest.raises(TicketSubmissionError, match="HTTP 401"):
        _gateway(app, auth=("admin", "wrong")).submit(_request())
