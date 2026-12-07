from fastapi.testclient import TestClient

from mock_servicenow.app import create_app
from password_expiry.cli import main
from synthetic_data import scenario_rows, write_csv, write_existing_tickets

AUTH = ("poc_automation", "poc-dummy-password")


def make_client(tmp_path):
    seed = write_existing_tickets(tmp_path / "seed.json")
    app = create_app(tmp_path / "mock.json", *AUTH, seed)
    return TestClient(app), app.state.store


def test_mock_is_seeded_and_numbers_continue(tmp_path):
    client, store = make_client(tmp_path)
    numbers = {t["number"]: t["active"] for t in store.tickets}
    assert numbers == {"IAM0001001": True, "IAM0000950": False}
    created = client.post("/api/now/table/incident", json={"short_description": "x"}, auth=AUTH).json()["result"]
    assert created["number"] == "IAM0001002"


def test_mock_query_open_by_correlation_id(tmp_path):
    client, _ = make_client(tmp_path)
    q = "correlation_idINsvc_hr_interface_2026-12-13,svc_backup_agent_2026-09-16^active=true"
    rows = client.get("/api/now/table/incident", params={"sysparm_query": q}, auth=AUTH).json()["result"]
    assert [r["number"] for r in rows] == ["IAM0001001"]


def test_mock_requires_credentials(tmp_path):
    client, _ = make_client(tmp_path)
    assert client.get("/api/now/table/incident").status_code == 401
    assert client.get("/api/now/table/incident", auth=("poc_automation", "nope")).status_code == 401


def test_mock_reset_restores_seed(tmp_path):
    client, store = make_client(tmp_path)
    client.post("/api/now/table/incident", json={"short_description": "x"}, auth=AUTH)
    client.post("/_mock/reset")
    assert len(store.tickets) == 2


def test_cli_dry_run(tmp_path, monkeypatch, capsys):
    accounts = write_csv(tmp_path / "accounts.csv", scenario_rows())
    monkeypatch.setenv("PWEXP_DATABASE_URL", f"sqlite:///{(tmp_path / 'db.sqlite').as_posix()}")
    # dry run still checks the ticketing system for duplicates; point it at a closed port -> soft failure
    monkeypatch.setenv("PWEXP_ITSM_BASE_URL", "http://127.0.0.1:9")
    code = main(["run", "--dry-run", "--accounts", str(accounts), "--run-date", "2026-12-07"])
    out = capsys.readouterr().out
    assert "Run 2026-12-07" in out and "svc_ftp_transfer" in out
    assert code == 1  # ticketing unreachable is reported, not crashed
