"""Self-contained harness: the real job wired to an in-process mock ticketing system.

No server or network needed; used by the tests and scripts/run_scenarios.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi.testclient import TestClient

from mock_servicenow.app import MockStore, create_app
from password_expiry.adapters import FileDirectorySource, TableApiGateway
from password_expiry.config import AppConfig, load_config
from password_expiry.job import PasswordExpiryJob
from password_expiry.notifications import MockMailer
from password_expiry.store import Store

from . import write_existing_tickets

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "password_expiry.yaml"


@dataclass
class Harness:
    job: PasswordExpiryJob
    mock: MockStore
    client: TestClient
    workdir: Path
    accounts: Path


def build_harness(workdir: Path, accounts: Path, *, config: AppConfig | None = None,
                  config_path: Path = DEFAULT_CONFIG) -> Harness:
    workdir = Path(workdir)
    config = config or load_config(config_path)
    config = config.model_copy(deep=True)
    config.source.path = Path(accounts)
    config.notifications.mailbox_dir = workdir / "mailbox"
    config.notifications.smtp_host = None
    config.output.reports_dir = workdir / "reports"

    seed = write_existing_tickets(workdir / "mock_existing_tickets.json")
    t = config.ticketing
    app = create_app(workdir / "mock_servicenow.json", t.username, t.password.get_secret_value(), seed)
    client = TestClient(app, base_url="http://mock-itsm")
    client.auth = (t.username, t.password.get_secret_value())
    client.headers.update({"Accept": "application/json"})

    job = PasswordExpiryJob(
        config=config,
        source=FileDirectorySource(accounts),
        gateway=TableApiGateway(t, client=client, max_age_days=config.policy.max_password_age_days),
        store=Store.from_url(f"sqlite:///{(workdir / 'history.db').as_posix()}"),
        mailer=MockMailer(config.notifications),
    )
    return Harness(job=job, mock=app.state.store, client=client, workdir=workdir, accounts=Path(accounts))
