"""End-to-end tests of the orchestration with in-memory fakes."""

from datetime import date

import pytest

from password_expiry.models import SkipReason, TicketRequest, TicketResult
from password_expiry.ports import TicketSubmissionError
from password_expiry.service import PasswordExpiryService
from password_expiry.store import TicketStore
from tests.conftest import make_row

AS_OF = date(2026, 11, 24)
KANA_EXPIRY = date(2026, 11, 29)


class FakeSource:
    def __init__(self, rows):
        self.rows = rows

    def fetch_rows(self):
        return self.rows


class FakeGateway:
    def __init__(self, fail_times: int = 0):
        self.fail_times = fail_times
        self.requests: list[TicketRequest] = []

    def submit(self, request):
        if self.fail_times > 0:
            self.fail_times -= 1
            raise TicketSubmissionError("boom")
        self.requests.append(request)
        n = len(self.requests)
        return TicketResult(ritm_number=f"RITM{3900000 + n}", request_number=f"REQ{2100000 + n}")


class RecordingNotifier:
    def __init__(self):
        self.reports = []

    def notify(self, report):
        self.reports.append(report)


@pytest.fixture
def rows():
    rows = [make_row(str(i + 2), f"svc_kana_le{i:02d}", KANA_EXPIRY) for i in range(1, 11)]
    rows += [
        make_row("20", "svc_report_api01", date(2026, 11, 26)),                  # catch-up
        make_row("21", "SQL_SVR_DCSTWSQL01", date(2026, 11, 27), "Morgan Lee"),  # other team / excluded
        make_row("22", "svc_other_team", date(2026, 11, 27), "Morgan Lee"),
        make_row("23", "svc_far_future", date(2027, 1, 30)),
        make_row("24", "svc_disabled", date(2026, 11, 27), status="Disabled"),
        make_row("25", "svc_bad", None),
    ]
    return rows


@pytest.fixture
def store():
    return TicketStore.from_url("sqlite:///:memory:")


def make_service(config, rows, store, gateway, notifier=None):
    return PasswordExpiryService(config, FakeSource(rows), gateway, store, notifier)


def test_end_to_end_run(config, rows, store):
    gateway, notifier = FakeGateway(), RecordingNotifier()
    report = make_service(config, rows, store, gateway, notifier).run_once(AS_OF)

    assert report.ok
    assert [len(t.request.accounts) for t in report.submitted] == [1, 10]
    catch_up, kana = (t.request for t in report.submitted)
    assert catch_up.catch_up and catch_up.short_description.startswith("URGENT")
    assert kana.profile_key == "kana" and kana.expiration_date == KANA_EXPIRY

    reasons = {s.account_name: s.reason for s in report.skipped}
    assert reasons == {
        "SQL_SVR_DCSTWSQL01": SkipReason.EXCLUDED,
        "svc_other_team": SkipReason.NOT_TEAM,
        "svc_far_future": SkipReason.NOT_DUE,
        "svc_disabled": SkipReason.INACTIVE,
        "svc_bad": SkipReason.PARSE_ERROR,
    }
    assert notifier.reports == [report]
    assert store.find_ticket("svc_kana_le05", "CORP", KANA_EXPIRY) == "RITM3900002"


def test_second_run_raises_nothing(config, rows, store):
    gateway = FakeGateway()
    service = make_service(config, rows, store, gateway)
    service.run_once(AS_OF)
    second = service.run_once(date(2026, 11, 25))

    assert second.submitted == []
    assert len(gateway.requests) == 2
    assert sum(s.reason is SkipReason.ALREADY_TICKETED for s in second.skipped) == 11


def test_new_expiry_after_reset_gets_new_ticket(config, store):
    gateway = FakeGateway()
    make_service(config, [make_row("2", "svc_kana_le01", KANA_EXPIRY)], store, gateway).run_once(AS_OF)
    # Password was reset: the list now shows a new expiry 90 days later.
    later = make_row("2", "svc_kana_le01", date(2027, 2, 27))
    report = make_service(config, [later], store, gateway).run_once(date(2027, 2, 22))
    assert len(report.submitted) == 1


def test_dry_run_submits_and_records_nothing(config, rows, store):
    gateway = FakeGateway()
    service = make_service(config, rows, store, gateway)
    report = service.run_once(AS_OF, dry_run=True)

    assert len(report.previews) == 2 and report.submitted == []
    assert gateway.requests == []
    assert store.history() == []


def test_failure_is_recorded_and_retried_next_run(config, rows, store):
    gateway = FakeGateway(fail_times=1)
    service = make_service(config, rows, store, gateway)

    first = service.run_once(AS_OF)
    assert len(first.failed) == 1 and len(first.submitted) == 1
    assert not first.ok
    assert any(e.status == "failed" for e in store.history())

    second = service.run_once(AS_OF)
    assert len(second.submitted) == 1 and second.failed == []
    assert second.submitted[0].request.group_key == first.failed[0].request.group_key
