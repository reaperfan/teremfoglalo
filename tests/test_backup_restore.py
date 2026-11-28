"""Mentés → visszaállítás → ellenőrzés üres céladatbázisba (ugyanaz a művelet, mint a cserében)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select, update

from backend.models import Booking
from backend.rules import BookingPolicy
from backend.seed import load_seed
from backend.services import BookingService
from maintenance.backup import create_backup, load_backup, restore_backup, verify_restore


def test_backup_restore_roundtrip(engine, target_engine, session_factory, tmp_path: Path):
    with session_factory() as session:
        load_seed(session, today=date(2026, 12, 1))
        service = BookingService(session, BookingPolicy())
        # a kezdeti betöltés UTÁN felvett és módosított rekordok is kerüljenek a mentésbe
        added = service.create_booking(
            1, "Utólag felvett", "Teszt", 5,
            datetime(2026, 12, 2, 15, tzinfo=timezone.utc),
            datetime(2026, 12, 2, 16, tzinfo=timezone.utc),
            reference_time=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        service.cancel_booking(2)

    path = create_backup(engine, "dpg-test", tmp_path, now=datetime(2026, 12, 1, 8, tzinfo=timezone.utc))
    assert "dpg-test" in path.name and "20261201T080000Z" in path.name
    doc = load_backup(path)

    assert restore_backup(doc, target_engine) == "restored"
    report = verify_restore(doc, target_engine)
    assert report.ok, report.problems
    assert report.row_counts["bookings"] == 9

    # újrafuttatás nem duplikál
    assert restore_backup(doc, target_engine) == "already_restored"

    # új rekord nem okoz azonosító-ütközést
    from sqlalchemy.orm import sessionmaker
    with sessionmaker(bind=target_engine)() as target:
        restored_ids = target.scalars(select(Booking.id)).all()
        target.add(Booking(room_id=1, title="Új", organizer="T", attendees=1,
                           start_at=datetime(2026, 12, 5, 8, tzinfo=timezone.utc),
                           end_at=datetime(2026, 12, 5, 9, tzinfo=timezone.utc)))
        target.commit()
        new_id = max(target.scalars(select(Booking.id)).all())
        assert new_id == max(restored_ids) + 1 and added.id in restored_ids
        cancelled = target.get(Booking, 2)
        assert cancelled is not None and cancelled.status == "cancelled"

        # eltérő tartalom → az ellenőrzés jelez
        target.execute(update(Booking).where(Booking.id == 1).values(title="Átírt"))
        target.commit()
    assert not verify_restore(doc, target_engine).ok
