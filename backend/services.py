"""Szolgáltatásréteg (objektumorientált szemlélet).

A ``BookingService`` fogja össze az adatbázis-műveleteket és a tiszta szabályfüggvényeket
(``backend.rules``): ORM-objektumokból változtathatatlan ``Slot``/``RoomInfo`` értékeket
képez, meghívja a szabályt, majd tranzakcióban menti az eredményt.
A ``MaintenanceService`` kezeli az írási zárat és a karbantartási próbaírást.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend import rules
from backend.models import AppState, Booking, MaintenanceProbe, Room

logger = logging.getLogger("backend.services")

STATE_KEY = "global"


class ServiceError(Exception):
    """A szolgáltatásréteg hibáinak közös őse."""


class NotFoundError(ServiceError):
    """A kért erőforrás nem létezik."""


class DuplicateError(ServiceError):
    """Egyedi mező ütközése (pl. azonos teremnév)."""


class MaintenanceActiveError(ServiceError):
    """Karbantartás alatt az alkalmazási írás tiltott."""


class RuleViolationError(ServiceError):
    """A foglalási szabály elutasította a kérést."""

    def __init__(self, evaluation: rules.Evaluation) -> None:
        super().__init__("; ".join(evaluation.reasons))
        self.evaluation = evaluation


def to_slot(booking: Booking) -> rules.Slot:
    """ORM-foglalás → szabálybemenet."""
    return rules.Slot(
        room_id=booking.room_id,
        start=rules.ensure_utc(booking.start_at),
        end=rules.ensure_utc(booking.end_at),
        attendees=booking.attendees,
        booking_id=booking.id,
        status=booking.status,
    )


def to_room_info(room: Room) -> rules.RoomInfo:
    """ORM-terem → szabálybemenet."""
    return rules.RoomInfo(id=room.id, name=room.name, capacity=room.capacity)


def assert_writable(session: Session) -> None:
    """Írási engedély ellenőrzése a karbantartási zár alapján.

    PostgreSQL-en megosztott sorzárat (``FOR SHARE``) vesz az állapotsoron, amely a
    tranzakció végéig él. A karbantartási mód bekapcsolása kizárólagos zárat kér
    ugyanerre a sorra, így megvárja a folyamatban lévő írások befejeződését.
    """
    state = session.execute(
        select(AppState).where(AppState.key == STATE_KEY).with_for_update(read=True)
    ).scalar_one_or_none()
    if state is not None and state.maintenance:
        raise MaintenanceActiveError(state.reason or "Karbantartás folyamatban.")


class BookingService:
    """Termek és foglalások kezelése a foglalási szabály alkalmazásával."""

    def __init__(self, session: Session, policy: rules.BookingPolicy) -> None:
        self.session = session
        self.policy = policy

    # --- olvasás -------------------------------------------------------------
    def list_rooms(self, min_capacity: int = 0) -> list[Room]:
        """Termek listája, opcionális minimális kapacitással."""
        stmt = select(Room).where(Room.capacity >= min_capacity).order_by(Room.id)
        return list(self.session.scalars(stmt))

    def get_room(self, room_id: int) -> Room:
        """Egy terem vagy ``NotFoundError``."""
        room = self.session.get(Room, room_id)
        if room is None:
            raise NotFoundError(f"Nincs {room_id} azonosítójú terem.")
        return room

    def list_bookings(
        self,
        room_id: int | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        include_cancelled: bool = False,
    ) -> list[Booking]:
        """Foglalások szűrése teremre és időablakra."""
        stmt = select(Booking).order_by(Booking.start_at, Booking.id)
        if room_id is not None:
            stmt = stmt.where(Booking.room_id == room_id)
        if date_from is not None:
            stmt = stmt.where(Booking.end_at > rules.ensure_utc(date_from))
        if date_to is not None:
            stmt = stmt.where(Booking.start_at < rules.ensure_utc(date_to))
        if not include_cancelled:
            stmt = stmt.where(Booking.status == "active")
        return list(self.session.scalars(stmt))

    def get_booking(self, booking_id: int) -> Booking:
        """Egy foglalás vagy ``NotFoundError``."""
        booking = self.session.get(Booking, booking_id)
        if booking is None:
            raise NotFoundError(f"Nincs {booking_id} azonosítójú foglalás.")
        return booking

    def evaluate(
        self,
        room_id: int,
        start_at: datetime,
        end_at: datetime,
        attendees: int,
        reference_time: datetime | None = None,
    ) -> rules.Evaluation:
        """A szabály lefuttatása mentés nélkül (előzetes ellenőrzés)."""
        room = self.get_room(room_id)
        request = rules.Slot(
            room_id=room_id,
            start=rules.ensure_utc(start_at),
            end=rules.ensure_utc(end_at),
            attendees=attendees,
        )
        existing = tuple(map(to_slot, self.list_bookings()))
        all_rooms = tuple(map(to_room_info, self.list_rooms()))
        return rules.evaluate_booking(
            request,
            to_room_info(room),
            all_rooms,
            existing,
            self.policy,
            reference_time or datetime.now(timezone.utc),
        )

    def utilization(
        self, window_start: datetime, window_end: datetime
    ) -> tuple[rules.RoomUtilization, ...]:
        """Termenkénti kihasználtság."""
        bookings = self.list_bookings(date_from=window_start, date_to=window_end)
        return rules.utilization(
            tuple(map(to_room_info, self.list_rooms())),
            tuple(map(to_slot, bookings)),
            window_start,
            window_end,
        )

    # --- írás ----------------------------------------------------------------
    def create_room(self, name: str, building: str, capacity: int, has_projector: bool) -> Room:
        """Új terem mentése."""
        assert_writable(self.session)
        room = Room(name=name, building=building, capacity=capacity, has_projector=has_projector)
        self.session.add(room)
        self._commit(f"terem létrehozása ({name})")
        logger.info("Terem létrehozva: id=%s név=%s", room.id, name)
        return room

    def create_booking(
        self,
        room_id: int,
        title: str,
        organizer: str,
        attendees: int,
        start_at: datetime,
        end_at: datetime,
        reference_time: datetime | None = None,
    ) -> Booking:
        """Foglalás elbírálása és mentése egy tranzakcióban.

        A terem sorát zároljuk (PostgreSQL: ``FOR UPDATE``), így két egyidejű kérés
        ugyanarra a teremre nem tud egyszerre átjutni az ütközésvizsgálaton.
        """
        assert_writable(self.session)
        locked = self.session.execute(
            select(Room).where(Room.id == room_id).with_for_update()
        ).scalar_one_or_none()
        if locked is None:
            self.session.rollback()
            raise NotFoundError(f"Nincs {room_id} azonosítójú terem.")
        evaluation = self.evaluate(room_id, start_at, end_at, attendees, reference_time)
        if not evaluation.accepted:
            self.session.rollback()
            logger.info("Foglalás elutasítva (terem=%s): %s", room_id, evaluation.reasons)
            raise RuleViolationError(evaluation)
        booking = Booking(
            room_id=room_id,
            title=title,
            organizer=organizer,
            attendees=attendees,
            start_at=rules.ensure_utc(start_at),
            end_at=rules.ensure_utc(end_at),
            status="active",
        )
        self.session.add(booking)
        self._commit(f"foglalás létrehozása (terem={room_id})")
        logger.info("Foglalás létrehozva: id=%s terem=%s", booking.id, room_id)
        return booking

    def cancel_booking(self, booking_id: int) -> Booking:
        """Foglalás lemondása (logikai törlés – a történet megmarad)."""
        assert_writable(self.session)
        booking = self.get_booking(booking_id)
        booking.status = "cancelled"
        self._commit(f"foglalás lemondása (id={booking_id})")
        logger.info("Foglalás lemondva: id=%s", booking_id)
        return booking

    def _commit(self, action: str) -> None:
        """Véglegesítés; hiba esetén visszagörgetés és értelmezhető kivétel."""
        try:
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            logger.warning("Integritási hiba (%s): %s", action, exc.orig)
            raise DuplicateError("Az adat ütközik egy meglévő rekorddal.") from exc
        except SQLAlchemyError:
            self.session.rollback()
            logger.exception("Adatbázishiba (%s)", action)
            raise


class MaintenanceService:
    """Írási zár (karbantartási mód) és próbaírás kezelése."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _state(self, lock: bool) -> AppState:
        stmt = select(AppState).where(AppState.key == STATE_KEY)
        if lock:
            stmt = stmt.with_for_update()
        state = self.session.execute(stmt).scalar_one_or_none()
        if state is None:
            state = AppState(key=STATE_KEY, maintenance=False, reason="")
            self.session.add(state)
            self.session.flush()
        return state

    def get(self) -> AppState:
        """Aktuális állapot."""
        state = self._state(lock=False)
        self.session.commit()
        return state

    def set(self, enabled: bool, reason: str) -> AppState:
        """Mód beállítása; a kizárólagos zár megvárja a folyamatban lévő írásokat."""
        state = self._state(lock=True)
        state.maintenance = enabled
        state.reason = reason
        state.updated_at = datetime.now(timezone.utc)
        self.session.commit()
        logger.warning("Karbantartási mód: %s (%s)", enabled, reason)
        return state

    def probe(self, run_id: str) -> MaintenanceProbe:
        """Ellenőrzött próbaírás – a normál írási tilalom alatt is engedélyezett."""
        probe = MaintenanceProbe(run_id=run_id)
        self.session.add(probe)
        self.session.commit()
        logger.info("Karbantartási próbaírás: id=%s run=%s", probe.id, run_id)
        return probe
