"""Wiring: builds the job from config + settings. The host project can pass its own adapters."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from .adapters import FileDirectorySource, TableApiGateway
from .config import AppConfig, load_config
from .job import PasswordExpiryJob
from .notifications import MockMailer
from .ports import DirectorySource, Mailer, TicketGateway
from .settings import Settings
from .store import Store


def today_in(timezone: str) -> date:
    return datetime.now(ZoneInfo(timezone)).date()


def resolve_run_date(config: AppConfig, override: date | None = None) -> date:
    """CLI override > config run.run_date (simulated) > today."""
    return override or config.run.run_date or today_in(config.run.timezone)


def build_job(
    settings: Settings | None = None,
    *,
    config: AppConfig | None = None,
    source: DirectorySource | None = None,
    gateway: TicketGateway | None = None,
    store: Store | None = None,
    mailer: Mailer | None = None,
) -> PasswordExpiryJob:
    settings = settings or Settings()
    config = config or load_config(settings.config_path)
    if settings.accounts_file:
        config = config.model_copy(update={"source": config.source.model_copy(update={"path": settings.accounts_file})})
    return PasswordExpiryJob(
        config=config,
        source=source or FileDirectorySource(config.source.path),
        gateway=gateway or TableApiGateway(
            config.ticketing,
            base_url=settings.itsm_base_url,
            username=settings.itsm_username,
            password=settings.itsm_password.get_secret_value() if settings.itsm_password else None,
            max_age_days=config.policy.max_password_age_days,
        ),
        store=store or Store.from_url(settings.database_url),
        mailer=mailer or MockMailer(config.notifications),
    )
