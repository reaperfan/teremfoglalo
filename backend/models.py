"""ORM-adatmodellek: termek, foglalások, alkalmazásállapot és karbantartási próbaírás."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


def utcnow() -> datetime:
    """Aktuális idő UTC-ben, időzónával."""
    return datetime.now(timezone.utc)


class Room(Base):
    """Foglalható terem."""

    __tablename__ = "rooms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    building: Mapped[str] = mapped_column(String(80), nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    has_projector: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    bookings: Mapped[list[Booking]] = relationship(back_populates="room")


class Booking(Base):
    """Egy terem egy időintervallumra szóló foglalása ([start_at, end_at))."""

    __tablename__ = "bookings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    organizer: Mapped[str] = mapped_column(String(80), nullable=False)
    attendees: Mapped[int] = mapped_column(Integer, nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    room: Mapped[Room] = relationship(back_populates="bookings")


class AppState(Base):
    """Egysoros tábla az írási zár (karbantartási mód) tárolására.

    Az adatbázisban van, így a backend újratelepítése után is érvényes marad,
    és a mentéssel együtt az új példányba is átkerül.
    """

    __tablename__ = "app_state"
    __table_args__ = (UniqueConstraint("key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(40), nullable=False)
    maintenance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reason: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class MaintenanceProbe(Base):
    """A csere utáni ellenőrzött próbaírások nyilvántartása."""

    __tablename__ = "maintenance_probes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
