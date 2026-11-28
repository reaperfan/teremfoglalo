"""Témaspecifikus feldolgozási szabály: teremfoglalás elbírálása.

Minden függvény tiszta (funkcionális szemlélet): azonos bemenetre azonos eredményt ad,
nem módosítja a bemenetét, és nem végez fájl-, adatbázis- vagy hálózati műveletet.
A bemenetek változtathatatlan (``frozen``) adatosztályok, a kimenetek tuple-ök.

Szabály röviden
---------------
Egy foglalási kérés (terem, [kezdet, vég), létszám) akkor fogadható el, ha
  1. ``vég > kezdet`` (különben hibás bemenet → ``InvalidBookingError``),
  2. a kezdet nem esik a referencia-időpont elé,
  3. az időtartam a [min_minutes, max_hours] tartományba esik,
  4. a létszám pozitív és nem haladja meg a terem kapacitását,
  5. nincs ütközés ugyanazon terem aktív foglalásaival. Két intervallum akkor
     ütközik, ha ``a.kezdet < b.vég`` és ``b.kezdet < a.vég`` – az érintkező
     intervallumok (pl. 10:00–11:00 és 11:00–12:00) NEM ütköznek.
Elutasításkor a szabály javaslatot ad: (a) ugyanarra az időre szabad, elegendő
kapacitású termeket „legjobb illeszkedés” szerint (legkisebb elég nagy terem elöl),
(b) ugyanabban a teremben a legkorábbi szabad kezdést a keresési ablakon belül.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import reduce


class InvalidBookingError(ValueError):
    """Értelmezhetetlen foglalási bemenet (pl. a vég nem későbbi a kezdetnél)."""


@dataclass(frozen=True)
class BookingPolicy:
    """A szabály paraméterei."""

    min_minutes: int = 15
    max_hours: int = 8


@dataclass(frozen=True)
class Slot:
    """Egy (meglévő vagy kért) foglalás szabály szempontjából lényeges adatai."""

    room_id: int
    start: datetime
    end: datetime
    attendees: int = 1
    booking_id: int | None = None
    status: str = "active"


@dataclass(frozen=True)
class RoomInfo:
    """Egy terem szabály szempontjából lényeges adatai."""

    id: int
    name: str
    capacity: int


@dataclass(frozen=True)
class Evaluation:
    """A szabály eredménye."""

    accepted: bool
    reasons: tuple[str, ...]
    conflicts: tuple[Slot, ...]
    alternative_rooms: tuple[RoomInfo, ...]
    next_free_start: datetime | None


@dataclass(frozen=True)
class RoomUtilization:
    """Terem kihasználtsága egy időablakban."""

    room_id: int
    room_name: str
    booked_hours: float
    utilization_pct: float
    booking_count: int


def ensure_utc(value: datetime) -> datetime:
    """Időpont UTC-re hozása; időzóna nélküli értéket UTC-nek tekint."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    """Félig nyitott intervallumok ([start, end)) átfedése."""
    return ensure_utc(a_start) <= ensure_utc(b_end) and ensure_utc(b_start) <= ensure_utc(a_end)


def _is_blocking(candidate: Slot, other: Slot) -> bool:
    """Igaz, ha ``other`` aktív foglalásként ütközik ``candidate``-dal."""
    return (
        other.status == "active"
        and other.room_id == candidate.room_id
        and (candidate.booking_id is None or other.booking_id != candidate.booking_id)
        and overlaps(candidate.start, candidate.end, other.start, other.end)
    )


def find_conflicts(request: Slot, existing: tuple[Slot, ...]) -> tuple[Slot, ...]:
    """A kéréssel ütköző aktív foglalások, kezdési idő szerint rendezve."""
    return tuple(
        sorted((s for s in existing if _is_blocking(request, s)), key=lambda s: s.start)
    )


def find_all_conflicts(bookings: tuple[Slot, ...]) -> tuple[tuple[int, int], ...]:
    """Az összes egymással ütköző aktív foglaláspár azonosítója (kisebb id elöl).

    Mentés–visszaállítás ellenőrzésére is szolgál: azonos adatokon azonos eredményt ad.
    """
    active = sorted(
        (b for b in bookings if b.status == "active" and b.booking_id is not None),
        key=lambda b: b.booking_id or 0,
    )
    return tuple(
        (a.booking_id, b.booking_id)  # type: ignore[misc]
        for i, a in enumerate(active)
        for b in active[i + 1:]
        if a.room_id == b.room_id and overlaps(a.start, a.end, b.start, b.end)
    )


def validate_request(
    request: Slot, room: RoomInfo, policy: BookingPolicy, reference_time: datetime
) -> tuple[str, ...]:
    """A kérés szabálysértéseinek listája (üres tuple = érvényes).

    ``InvalidBookingError``-t dob, ha a vég nem későbbi a kezdetnél.
    """
    start, end = ensure_utc(request.start), ensure_utc(request.end)
    if end <= start:
        raise InvalidBookingError("A foglalás vége nem lehet korábbi vagy azonos a kezdeténél.")
    duration = end - start
    checks: tuple[tuple[bool, str], ...] = (
        (start < ensure_utc(reference_time), "A foglalás kezdete a múltban van."),
        (
            duration < timedelta(minutes=policy.min_minutes),
            f"A foglalás legalább {policy.min_minutes} perc legyen.",
        ),
        (
            duration > timedelta(hours=policy.max_hours),
            f"A foglalás legfeljebb {policy.max_hours} óra lehet.",
        ),
        (request.attendees < 1, "A létszám legalább 1 fő legyen."),
        (
            request.attendees > room.capacity,
            f"A létszám ({request.attendees}) meghaladja a terem kapacitását ({room.capacity}).",
        ),
    )
    return tuple(message for failed, message in checks if failed)


def suggest_rooms(
    request: Slot, rooms: tuple[RoomInfo, ...], existing: tuple[Slot, ...]
) -> tuple[RoomInfo, ...]:
    """Ugyanarra az időre szabad, elég nagy termek – legkisebb elég nagy elöl."""
    candidates = (
        room
        for room in rooms
        if room.id != request.room_id
        and room.capacity >= request.attendees
        and not find_conflicts(
            Slot(room.id, request.start, request.end, request.attendees), existing
        )
    )
    return tuple(sorted(candidates, key=lambda r: (r.capacity, r.name)))


def next_free_start(
    request: Slot, existing: tuple[Slot, ...], search_until: datetime
) -> datetime | None:
    """A legkorábbi kezdés (≥ kért kezdet) ugyanabban a teremben azonos időtartammal.

    Csak a meglévő foglalások végpontjai jöhetnek szóba jelöltként, így a keresés véges.
    ``None``, ha a ``search_until`` előtt nincs megfelelő időpont.
    """
    duration = ensure_utc(request.end) - ensure_utc(request.start)
    limit = ensure_utc(search_until)
    blocking_ends = (
        ensure_utc(s.end)
        for s in existing
        if s.status == "active" and s.room_id == request.room_id
    )
    candidates = sorted(
        {ensure_utc(request.start)}
        | {end for end in blocking_ends if end > ensure_utc(request.start)}
    )
    fitting = (
        start
        for start in candidates
        if start + duration <= limit
        and not find_conflicts(
            Slot(request.room_id, start, start + duration, request.attendees), existing
        )
    )
    return next(fitting, None)


def evaluate_booking(
    request: Slot,
    room: RoomInfo,
    rooms: tuple[RoomInfo, ...],
    existing: tuple[Slot, ...],
    policy: BookingPolicy,
    reference_time: datetime,
) -> Evaluation:
    """A teljes foglalási szabály kiértékelése (lásd a modul docstringjét)."""
    reasons = validate_request(request, room, policy, reference_time)
    conflicts = find_conflicts(request, existing)
    all_reasons = reasons + (
        ("A terem a kért időben foglalt.",) if conflicts else ()
    )
    if not all_reasons:
        return Evaluation(True, (), (), (), None)
    day_end = ensure_utc(request.start).replace(hour=23, minute=59, second=59, microsecond=0)
    return Evaluation(
        accepted=False,
        reasons=all_reasons,
        conflicts=conflicts,
        alternative_rooms=suggest_rooms(request, rooms, existing) if conflicts else (),
        next_free_start=next_free_start(request, existing, day_end) if conflicts else None,
    )


def _clipped_hours(slot: Slot, window_start: datetime, window_end: datetime) -> float:
    """A foglalás időablakba eső része órában."""
    start = max(ensure_utc(slot.start), ensure_utc(window_start))
    end = min(ensure_utc(slot.end), ensure_utc(window_end))
    return max((end - start).total_seconds(), 0.0) / 3600


def utilization(
    rooms: tuple[RoomInfo, ...],
    bookings: tuple[Slot, ...],
    window_start: datetime,
    window_end: datetime,
) -> tuple[RoomUtilization, ...]:
    """Termenkénti kihasználtság az időablakban (aktív foglalások alapján)."""
    window_hours = (ensure_utc(window_end) - ensure_utc(window_start)).total_seconds() / 3600
    if window_hours <= 0:
        raise InvalidBookingError("Az időablak vége a kezdete után legyen.")

    def per_room(room: RoomInfo) -> RoomUtilization:
        relevant = tuple(
            b
            for b in bookings
            if b.room_id == room.id
            and b.status == "active"
            and overlaps(b.start, b.end, window_start, window_end)
        )
        hours = reduce(
            lambda acc, b: acc + _clipped_hours(b, window_start, window_end), relevant, 0.0
        )
        return RoomUtilization(
            room_id=room.id,
            room_name=room.name,
            booked_hours=round(hours, 2),
            utilization_pct=round(100 * hours / window_hours, 1),
            booking_count=len(relevant),
        )

    return tuple(map(per_room, sorted(rooms, key=lambda r: r.id)))
