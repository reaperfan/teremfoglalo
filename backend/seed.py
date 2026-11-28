"""Adatbázis-inicializálás és kezdeti mintaadatok betöltése.

Használat: ``python -m backend.seed`` – csak üres adatbázisba tölt adatot.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.database import SessionLocal, init_db
from backend.models import Booking, Room

logger = logging.getLogger("backend.seed")
SEED_FILE = Path(__file__).resolve().parent.parent / "data" / "seed.json"


def _at(day: date, hhmm: str) -> datetime:
    hour, minute = map(int, hhmm.split(":"))
    return datetime.combine(day, time(hour, minute), tzinfo=timezone.utc)


def load_seed(session: Session, seed_file: Path = SEED_FILE, today: date | None = None) -> int:
    """Mintaadatok betöltése üres adatbázisba. Visszaadja a felvett foglalások számát."""
    if session.scalar(select(func.count()).select_from(Room)):
        logger.info("Az adatbázis nem üres, a mintaadatok betöltése kimarad")
        return 0
    data = json.loads(seed_file.read_text(encoding="utf-8"))
    base = today or datetime.now(timezone.utc).date()
    rooms = {r["name"]: Room(**r) for r in data["rooms"]}
    session.add_all(rooms.values())
    session.flush()
    bookings = [
        Booking(
            room_id=rooms[b["room"]].id,
            title=b["title"],
            organizer=b["organizer"],
            attendees=b["attendees"],
            start_at=_at(base + timedelta(days=b["day_offset"]), b["start"]),
            end_at=_at(base + timedelta(days=b["day_offset"]), b["end"]),
            status="active",
        )
        for b in data["bookings"]
    ]
    session.add_all(bookings)
    session.commit()
    logger.info("Mintaadatok betöltve: %d terem, %d foglalás", len(rooms), len(bookings))
    return len(bookings)


def main() -> None:
    """Séma létrehozása és mintaadatok betöltése."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    init_db()
    with SessionLocal() as session:
        load_seed(session)


if __name__ == "__main__":
    main()
