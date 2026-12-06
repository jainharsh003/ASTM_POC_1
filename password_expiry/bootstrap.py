"""Wires the default (local) implementations together. The host project can call
build_service() with its own source/gateway/store/notifier instead."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from .adapters import ExcelAccountSource, ServiceNowCatalogGateway
from .config import load_config
from .models import RunReport
from .notifiers import CompositeNotifier, FileReportNotifier, WebhookNotifier
from .ports import AccountSource, Notifier, TicketGateway
from .service import PasswordExpiryService
from .settings import Settings
from .store import TicketStore


def today_in(timezone: str) -> date:
    return datetime.now(ZoneInfo(timezone)).date()


def build_service(
    settings: Settings | None = None,
    *,
    source: AccountSource | None = None,
    gateway: TicketGateway | None = None,
    store: TicketStore | None = None,
    notifier: Notifier | None = None,
) -> PasswordExpiryService:
    settings = settings or Settings()
    config = load_config(settings.config_path)

    if notifier is None:
        notifiers: list[Notifier] = [FileReportNotifier(settings.output_dir)]
        if settings.notify_webhook_url:
            notifiers.append(WebhookNotifier(settings.notify_webhook_url))
        notifier = CompositeNotifier(*notifiers)

    return PasswordExpiryService(
        config=config,
        source=source or ExcelAccountSource(settings.accounts_file, settings.accounts_sheet, config.columns),
        gateway=gateway
        or ServiceNowCatalogGateway(
            base_url=settings.snow_base_url,
            username=settings.snow_username,
            password=settings.snow_password.get_secret_value(),
            catalog_item_sys_id=settings.snow_catalog_item_sys_id,
            variable_names=config.servicenow_variables,
            timeout=settings.snow_timeout_seconds,
        ),
        store=store or TicketStore.from_url(settings.database_url),
        notifier=notifier,
    )


def run_once(
    as_of: date | None = None,
    *,
    dry_run: bool = False,
    settings: Settings | None = None,
) -> RunReport:
    """Single entry point for the host project's scheduler or API: one full closed-loop cycle."""
    from .engine import AutomationEngine

    settings = settings or Settings()
    engine = AutomationEngine(build_service(settings))
    return engine.cycle(as_of or today_in(settings.timezone), dry_run=dry_run).report
