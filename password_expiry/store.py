"""Local history: tickets created, runs, activity events and notifications.

The ticketing system stays the source of truth for duplicates (correlation ID lookup);
this store is the automation's own audit trail. Tables are prefixed 'pwexp_' so they can be
added to the host project's database via a migration.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import Boolean, Date, DateTime, Engine, String, Text, create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from .models import Notification, RunReport


def _now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TicketEntry(Base):
    __tablename__ = "pwexp_tickets"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    run_date: Mapped[date] = mapped_column(Date, index=True)
    account_name: Mapped[str] = mapped_column(String(256), index=True)
    correlation_id: Mapped[str] = mapped_column(String(300), index=True)
    status: Mapped[str] = mapped_column(String(16))          # created | failed
    number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    sys_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    priority: Mapped[str | None] = mapped_column(String(8), nullable=True)
    assignment_group: Mapped[str | None] = mapped_column(String(128), nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    days_left: Mapped[int | None] = mapped_column(nullable=True)
    flags: Mapped[str] = mapped_column(String(128), default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class RunEntry(Base):
    __tablename__ = "pwexp_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    run_date: Mapped[date] = mapped_column(Date)
    trigger: Mapped[str] = mapped_column(String(32))
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    counts: Mapped[str] = mapped_column(Text, default="{}")   # outcome -> count (JSON)
    warnings: Mapped[int] = mapped_column(default=0)
    report_csv: Mapped[str | None] = mapped_column(Text, nullable=True)
    report_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    @property
    def count_map(self) -> dict[str, int]:
        return json.loads(self.counts or "{}")


class EventEntry(Base):
    __tablename__ = "pwexp_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    run_date: Mapped[date] = mapped_column(Date)
    level: Mapped[str] = mapped_column(String(16))   # info | success | warning | error
    kind: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)


class NotificationEntry(Base):
    __tablename__ = "pwexp_notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    run_date: Mapped[date] = mapped_column(Date)
    recipient: Mapped[str] = mapped_column(String(256))
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    account_name: Mapped[str] = mapped_column(String(256))
    ticket_number: Mapped[str] = mapped_column(String(32))
    delivered_to: Mapped[str] = mapped_column(Text, default="")


@dataclass
class TicketView:
    number: str
    sys_id: str | None
    account_name: str
    correlation_id: str
    priority: str | None
    assignment_group: str | None
    expiry_date: date | None
    days_left: int | None
    run_date: date
    flags: list[str]


def create_store_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite":
        if url.database in (None, "", ":memory:"):
            return create_engine(database_url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        return create_engine(database_url, connect_args={"check_same_thread": False})
    return create_engine(database_url)


class Store:
    def __init__(self, engine: Engine, *, create_schema: bool = True) -> None:
        self.engine = engine
        self._sessions = sessionmaker(engine, expire_on_commit=False)
        if create_schema:
            Base.metadata.create_all(engine)
            self._add_missing_columns()

    @classmethod
    def from_url(cls, database_url: str) -> Store:
        return cls(create_store_engine(database_url))

    def _add_missing_columns(self) -> None:
        """Lightweight upgrade for databases from an earlier version (use Alembic in the host project)."""
        inspector = inspect(self.engine)
        with self.engine.begin() as conn:
            for table in Base.metadata.sorted_tables:
                existing = {c["name"] for c in inspector.get_columns(table.name)}
                for column in table.columns:
                    if column.name not in existing:
                        col_type = column.type.compile(dialect=self.engine.dialect)
                        conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{column.name}" {col_type}'))

    def reset_all(self) -> None:
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)

    # ---- writes ------------------------------------------------------------------------------

    def record_run(self, report: RunReport) -> None:
        with self._sessions.begin() as s:
            for r in report.results:
                if r.outcome.value in ("ticket_created", "ticket_failed"):
                    s.add(TicketEntry(
                        run_date=report.run_date, account_name=r.account_name,
                        correlation_id=r.correlation_id or "", status="created" if r.ticket_number else "failed",
                        number=r.ticket_number, sys_id=r.sys_id, priority=r.priority,
                        assignment_group=r.assignment_group, expiry_date=r.expiry_date, days_left=r.days_left,
                        flags=",".join(f.value for f in r.flags), error=None if r.ticket_number else r.note,
                    ))
            for n in report.notifications:
                s.add(NotificationEntry(
                    run_date=report.run_date, recipient=n.to, subject=n.subject[:300], body=n.body,
                    account_name=n.account_name, ticket_number=n.ticket_number, delivered_to=n.delivered_to,
                ))
            s.add(RunEntry(
                run_date=report.run_date, trigger=report.trigger, dry_run=report.dry_run, ok=report.ok,
                counts=json.dumps(dict(report.counts)), warnings=len(report.warnings),
                report_csv=report.report_csv, report_html=report.report_html, error=report.error,
            ))

    def add_event(self, run_date: date, level: str, kind: str, message: str) -> None:
        with self._sessions.begin() as s:
            s.add(EventEntry(run_date=run_date, level=level, kind=kind, message=message))

    # ---- reads -------------------------------------------------------------------------------

    def tickets(self, limit: int = 500) -> list[TicketView]:
        stmt = (select(TicketEntry).where(TicketEntry.status == "created")
                .order_by(TicketEntry.id.desc()).limit(limit))
        with self._sessions() as s:
            return [
                TicketView(e.number or "", e.sys_id, e.account_name, e.correlation_id, e.priority,
                           e.assignment_group, e.expiry_date, e.days_left, e.run_date,
                           [f for f in e.flags.split(",") if f])
                for e in s.scalars(stmt)
            ]

    def failures(self, limit: int = 50) -> list[TicketEntry]:
        stmt = select(TicketEntry).where(TicketEntry.status == "failed").order_by(TicketEntry.id.desc()).limit(limit)
        with self._sessions() as s:
            return list(s.scalars(stmt))

    def runs(self, limit: int = 30) -> list[RunEntry]:
        with self._sessions() as s:
            return list(s.scalars(select(RunEntry).order_by(RunEntry.id.desc()).limit(limit)))

    def events(self, limit: int = 100) -> list[EventEntry]:
        with self._sessions() as s:
            return list(s.scalars(select(EventEntry).order_by(EventEntry.id.desc()).limit(limit)))

    def notifications(self, limit: int = 50) -> list[NotificationEntry]:
        with self._sessions() as s:
            return list(s.scalars(select(NotificationEntry).order_by(NotificationEntry.id.desc()).limit(limit)))


def notification_from_entry(e: NotificationEntry) -> Notification:
    return Notification(e.recipient, e.subject, e.body, e.account_name, e.ticket_number, e.delivered_to)
