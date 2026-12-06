"""Persistence: ticket log (idempotency + lifecycle), run history, activity events, notifications.

All tables are prefixed 'pwexp_' and use their own metadata so they can be added to the host
project's database (e.g. via an Alembic migration) without clashing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Engine,
    Integer,
    String,
    Text,
    create_engine,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from .models import TicketRequest, TicketResult

STATUS_SUBMITTED = "submitted"
STATUS_FAILED = "failed"


def _now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class TicketLogEntry(Base):
    """One row per account per ticket attempt."""

    __tablename__ = "pwexp_ticket_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_key: Mapped[str] = mapped_column(String(300), index=True)
    account_name: Mapped[str] = mapped_column(String(256))
    domain: Mapped[str] = mapped_column(String(128), default="")
    expiration_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(16))
    ritm_number: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    ritm_sys_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    group_key: Mapped[str] = mapped_column(String(128))
    short_description: Mapped[str] = mapped_column(String(256))
    requested_for: Mapped[str] = mapped_column(String(128), default="")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    raised_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    closed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    close_state: Mapped[str | None] = mapped_column(String(64), nullable=True)
    close_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class RunLog(Base):
    __tablename__ = "pwexp_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    as_of: Mapped[date] = mapped_column(Date)
    trigger: Mapped[str] = mapped_column(String(32))
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    raised: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    closed: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    summary: Mapped[str] = mapped_column(Text, default="")


class EventLog(Base):
    __tablename__ = "pwexp_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    as_of: Mapped[date] = mapped_column(Date)
    level: Mapped[str] = mapped_column(String(16))  # info | success | warning | error
    kind: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
    ritm_number: Mapped[str | None] = mapped_column(String(32), nullable=True)


class NotificationLog(Base):
    __tablename__ = "pwexp_notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    as_of: Mapped[date] = mapped_column(Date)
    recipients: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(String(32), default="email")


@dataclass
class TicketSummary:
    """One ServiceNow request as the automation sees it (aggregated over its accounts)."""

    ritm_number: str
    ritm_sys_id: str | None
    request_number: str | None
    short_description: str
    requested_for: str
    expiration_date: date
    due_date: date | None
    raised_on: date | None
    closed_on: date | None
    close_state: str | None
    close_notes: str | None
    accounts: list[tuple[str, str]] = field(default_factory=list)  # (account_name, domain)

    @property
    def is_open(self) -> bool:
        return self.closed_on is None


def _account_key(account_name: str, domain: str) -> str:
    return f"{domain}\\{account_name}".casefold()


def create_store_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    if url.get_backend_name() == "sqlite":
        if url.database in (None, "", ":memory:"):
            return create_engine(
                database_url,
                connect_args={"check_same_thread": False},
                poolclass=StaticPool,
            )
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        return create_engine(database_url, connect_args={"check_same_thread": False})
    return create_engine(database_url)


class TicketStore:
    def __init__(self, engine: Engine, *, create_schema: bool = True) -> None:
        self.engine = engine
        self._sessions = sessionmaker(engine, expire_on_commit=False)
        if create_schema:
            Base.metadata.create_all(engine)
            self._add_missing_columns()

    def _add_missing_columns(self) -> None:
        """Lightweight upgrade for databases created by an earlier version (new columns are nullable).
        In the host project, use an Alembic migration instead."""
        inspector = inspect(self.engine)
        with self.engine.begin() as conn:
            for table in Base.metadata.sorted_tables:
                existing = {c["name"] for c in inspector.get_columns(table.name)}
                for column in table.columns:
                    if column.name not in existing:
                        col_type = column.type.compile(dialect=self.engine.dialect)
                        conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{column.name}" {col_type}'))

    @classmethod
    def from_url(cls, database_url: str) -> TicketStore:
        return cls(create_store_engine(database_url))

    def reset_all(self) -> None:
        """Delete all automation data (demo reset)."""
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)

    # ----- ticket log -------------------------------------------------------------------------

    def find_ticket(self, account_name: str, domain: str, expiration_date: date) -> str | None:
        """RITM already raised for this account's current expiry, if any."""
        stmt = (
            select(TicketLogEntry.ritm_number)
            .where(
                TicketLogEntry.account_key == _account_key(account_name, domain),
                TicketLogEntry.expiration_date == expiration_date,
                TicketLogEntry.status == STATUS_SUBMITTED,
            )
            .order_by(TicketLogEntry.id.desc())
            .limit(1)
        )
        with self._sessions() as session:
            return session.scalar(stmt)

    def _entries(
        self,
        request: TicketRequest,
        status: str,
        result: TicketResult | None,
        error: str | None,
        raised_on: date | None,
    ) -> list[TicketLogEntry]:
        return [
            TicketLogEntry(
                account_key=_account_key(a.account_name, a.domain),
                account_name=a.account_name,
                domain=a.domain,
                expiration_date=request.expiration_date,
                status=status,
                ritm_number=result.ritm_number if result else None,
                ritm_sys_id=result.sys_id if result else None,
                request_number=result.request_number if result else None,
                group_key=request.group_key,
                short_description=request.short_description[:256],
                requested_for=request.requested_for,
                due_date=request.due_date,
                raised_on=raised_on,
                error=error,
            )
            for a in request.accounts
        ]

    def record_success(self, request: TicketRequest, result: TicketResult, raised_on: date | None = None) -> None:
        with self._sessions.begin() as session:
            session.add_all(self._entries(request, STATUS_SUBMITTED, result, None, raised_on))

    def record_failure(self, request: TicketRequest, error: str, raised_on: date | None = None) -> None:
        with self._sessions.begin() as session:
            session.add_all(self._entries(request, STATUS_FAILED, None, error, raised_on))

    def mark_closed(self, ritm_number: str, closed_on: date, state: str, notes: str | None) -> None:
        with self._sessions.begin() as session:
            session.execute(
                update(TicketLogEntry)
                .where(TicketLogEntry.ritm_number == ritm_number, TicketLogEntry.status == STATUS_SUBMITTED)
                .values(closed_on=closed_on, close_state=state, close_notes=notes)
            )

    def tickets(self, *, open_only: bool = False, limit: int = 200) -> list[TicketSummary]:
        stmt = (
            select(TicketLogEntry)
            .where(TicketLogEntry.status == STATUS_SUBMITTED)
            .order_by(TicketLogEntry.id.desc())
        )
        if open_only:
            stmt = stmt.where(TicketLogEntry.closed_on.is_(None))
        summaries: dict[str, TicketSummary] = {}
        with self._sessions() as session:
            for e in session.scalars(stmt):
                if e.ritm_number is None:
                    continue
                s = summaries.get(e.ritm_number)
                if s is None:
                    if len(summaries) >= limit:
                        continue
                    s = summaries[e.ritm_number] = TicketSummary(
                        ritm_number=e.ritm_number,
                        ritm_sys_id=e.ritm_sys_id,
                        request_number=e.request_number,
                        short_description=e.short_description,
                        requested_for=e.requested_for,
                        expiration_date=e.expiration_date,
                        due_date=e.due_date,
                        raised_on=e.raised_on,
                        closed_on=e.closed_on,
                        close_state=e.close_state,
                        close_notes=e.close_notes,
                    )
                s.accounts.append((e.account_name, e.domain))
        for s in summaries.values():
            s.accounts.sort(key=lambda a: a[0].casefold())
        return list(summaries.values())

    def history(self, limit: int = 50) -> list[TicketLogEntry]:
        stmt = select(TicketLogEntry).order_by(TicketLogEntry.id.desc()).limit(limit)
        with self._sessions() as session:
            return list(session.scalars(stmt))

    # ----- runs, events, notifications --------------------------------------------------------

    def add_run(self, **values) -> None:
        with self._sessions.begin() as session:
            session.add(RunLog(**values))

    def runs(self, limit: int = 30) -> list[RunLog]:
        with self._sessions() as session:
            return list(session.scalars(select(RunLog).order_by(RunLog.id.desc()).limit(limit)))

    def add_event(self, as_of: date, level: str, kind: str, message: str, ritm_number: str | None = None) -> None:
        with self._sessions.begin() as session:
            session.add(EventLog(as_of=as_of, level=level, kind=kind, message=message, ritm_number=ritm_number))

    def events(self, limit: int = 100) -> list[EventLog]:
        with self._sessions() as session:
            return list(session.scalars(select(EventLog).order_by(EventLog.id.desc()).limit(limit)))

    def add_notification(self, as_of: date, recipients: list[str], subject: str, body: str, channel: str = "email") -> None:
        with self._sessions.begin() as session:
            session.add(
                NotificationLog(
                    as_of=as_of, recipients=", ".join(recipients), subject=subject[:300], body=body, channel=channel
                )
            )

    def notifications(self, limit: int = 50) -> list[NotificationLog]:
        with self._sessions() as session:
            return list(session.scalars(select(NotificationLog).order_by(NotificationLog.id.desc()).limit(limit)))
