"""Closed loop: raise -> IAM closes in ServiceNow -> list written back -> next cycle quiet."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from control_center.sample_data import write_workbook
from mock_servicenow import create_app
from password_expiry.adapters import ExcelAccountSource, ServiceNowCatalogGateway
from password_expiry.engine import AutomationEngine
from password_expiry.parsing import parse_row
from password_expiry.ports import WriteBackError
from password_expiry.service import PasswordExpiryService
from password_expiry.store import TicketStore

START = date(2026, 12, 7)  # Monday


@pytest.fixture
def setup(tmp_path, repo_config):
    xlsx = tmp_path / "accounts.xlsx"
    write_workbook(xlsx, START, story=True)
    mock = create_app(data_path=None)
    client = TestClient(mock, base_url="http://mock")
    client.auth = ("admin", "admin")
    gateway = ServiceNowCatalogGateway("http://mock", "admin", "admin", "item", client=client)
    source = ExcelAccountSource(xlsx, columns=repo_config.columns)
    store = TicketStore.from_url("sqlite:///:memory:")
    engine = AutomationEngine(PasswordExpiryService(repo_config, source, gateway, store))
    return engine, gateway, source, store, mock


def _account(source, config, name):
    for row in source.fetch_rows():
        a = parse_row(row, config.columns) if row.values.get("Account Name") == name else None
        if a:
            return a
    raise AssertionError(name)


def test_full_closed_loop(setup, repo_config):
    engine, gateway, source, store, _ = setup

    day0 = engine.cycle(START)
    assert [t.request.accounts[0].account_name for t in day0.report.submitted] == ["svc_batch_sched01"]
    assert day0.report.submitted[0].request.catch_up
    (ticket,) = store.tickets(open_only=True)

    # IAM resets the password and closes the RITM
    gateway.update_ritm(ticket.ritm_sys_id, {"state": "Closed Complete", "close_notes": "All password has been reset"})
    day1 = engine.cycle(START + timedelta(days=1))
    assert day1.completed == 1
    assert store.tickets(open_only=True) == []

    account = _account(source, repo_config, "svc_batch_sched01")
    assert account.last_reset == START + timedelta(days=1)
    assert account.expiration_date == START + timedelta(days=91)
    assert account.last_ticket == ticket.ritm_number
    assert "RITM3712045" not in account.description  # old reference replaced

    kinds = [e.kind for e in store.events()]
    assert "ticket_completed" in kinds and "ticket_raised" in kinds
    assert any("completed" in n.subject for n in store.notifications())

    # the account is healthy again: no new ticket on later days
    day2 = engine.cycle(START + timedelta(days=2))
    assert all(t.request.accounts[0].account_name != "svc_batch_sched01" for t in day2.report.submitted)
    assert len(store.runs()) == 3


def test_closed_without_reset_raises_alert(setup):
    engine, gateway, source, store, _ = setup
    engine.cycle(START)
    (ticket,) = store.tickets(open_only=True)
    gateway.update_ritm(ticket.ritm_sys_id, {"state": "Closed Incomplete", "close_notes": "wrong group"})

    assert engine.cycle(START + timedelta(days=1)).completed == 1
    assert store.events()[0].kind in {"ticket_not_completed", "ticket_raised"}
    assert any(e.kind == "ticket_not_completed" for e in store.events())
    assert any(n.subject.startswith("[Action needed]") for n in store.notifications())


def test_writeback_failure_keeps_ticket_open_and_retries(setup, monkeypatch):
    engine, gateway, source, store, _ = setup
    engine.cycle(START)
    (ticket,) = store.tickets(open_only=True)
    gateway.update_ritm(ticket.ritm_sys_id, {"state": "Closed Complete"})

    original = source.record_resets
    monkeypatch.setattr(source, "record_resets", lambda *a, **k: (_ for _ in ()).throw(WriteBackError("locked")))
    assert engine.cycle(START + timedelta(days=1)).completed == 0
    assert any(e.kind == "writeback_failed" for e in store.events())
    assert len(store.tickets(open_only=True)) == 1

    monkeypatch.setattr(source, "record_resets", original)
    assert engine.cycle(START + timedelta(days=1)).completed == 1


def test_old_database_is_upgraded(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE pwexp_ticket_log (id INTEGER PRIMARY KEY, account_key VARCHAR(300), account_name VARCHAR(256), "
        "domain VARCHAR(128), expiration_date DATE, status VARCHAR(16), ritm_number VARCHAR(32), "
        "request_number VARCHAR(32), group_key VARCHAR(128), short_description VARCHAR(256), error TEXT, created_at DATETIME)"
    )
    con.execute(
        "INSERT INTO pwexp_ticket_log (account_key, account_name, domain, expiration_date, status, ritm_number, "
        "group_key, short_description) VALUES ('corp\\svc_a', 'svc_a', 'CORP', '2026-12-11', 'submitted', "
        "'RITM1', 'g', 'old ticket')"
    )
    con.commit()
    con.close()

    store = TicketStore.from_url(f"sqlite:///{db.as_posix()}")
    assert store.find_ticket("svc_a", "CORP", date(2026, 12, 11)) == "RITM1"
    assert [t.ritm_number for t in store.tickets()] == ["RITM1"]


def test_story_unfolds_over_days(setup):
    engine, gateway, source, store, _ = setup
    raised_by_day = {}
    for offset in range(0, 13):
        day = START + timedelta(days=offset)
        for t in store.tickets(open_only=True):  # IAM closes after 2 days
            if (day - t.raised_on).days >= 2:
                gateway.update_ritm(t.ritm_sys_id, {"state": "Closed Complete"})
        result = engine.cycle(day)
        if result.report.submitted:
            raised_by_day[offset] = sorted(t.request.profile_key for t in result.report.submitted)

    assert raised_by_day[0] == ["general"]          # missed-notification catch-up on day one
    assert raised_by_day[2] == ["general"]          # reporting API at T-5
    # KANA/SSIS expire Thu 17 Dec: T-5 is Sat 12 Dec, so the ticket goes out Fri 11 Dec (day 4)
    assert raised_by_day[4] == ["kana", "ssis"]     # 10 KANA accounts in one ticket + SSIS group
    assert raised_by_day[11] == ["ssis"]            # etl03, same weekend rule
    assert set(raised_by_day) == {0, 2, 4, 11}
    assert store.tickets(open_only=True)[0].ritm_number  # last one still with IAM
    assert sum(r.failed for r in store.runs()) == 0
