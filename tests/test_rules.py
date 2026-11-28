"""Egységtesztek a foglalási szabályhoz (kis, rögzített tesztadatokkal).

Tesztadatok: egy 2026-12-01-i nap (UTC), három terem:
  1: A-101 (30 fő), 2: A-102 (12 fő), 3: B-201 (80 fő)
Meglévő foglalások az 1-es teremben: 10:00–11:00 (id=1) és 13:00–14:00 (id=2),
a 3-as teremben 10:00–12:00 (id=3), valamint egy lemondott 15:00–16:00 (id=4) az 1-esben.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.rules import (
    BookingPolicy,
    InvalidBookingError,
    RoomInfo,
    Slot,
    evaluate_booking,
    find_all_conflicts,
    utilization,
)

UTC = timezone.utc
REF = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)  # rögzített referencia-időpont
POLICY = BookingPolicy(min_minutes=15, max_hours=8)
ROOMS = (RoomInfo(1, "A-101", 30), RoomInfo(2, "A-102", 12), RoomInfo(3, "B-201", 80))
EXISTING = (
    Slot(1, datetime(2026, 12, 1, 10, tzinfo=UTC), datetime(2026, 12, 1, 11, tzinfo=UTC), 20, 1),
    Slot(1, datetime(2026, 12, 1, 13, tzinfo=UTC), datetime(2026, 12, 1, 14, tzinfo=UTC), 20, 2),
    Slot(3, datetime(2026, 12, 1, 10, tzinfo=UTC), datetime(2026, 12, 1, 12, tzinfo=UTC), 60, 3),
    Slot(1, datetime(2026, 12, 1, 15, tzinfo=UTC), datetime(2026, 12, 1, 16, tzinfo=UTC), 5, 4,
         status="cancelled"),
)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 1, hour, minute, tzinfo=UTC)


@pytest.mark.parametrize(
    ("room_id", "start", "end", "attendees", "accepted", "conflict_ids"),
    [
        # normál eset: szabad idősáv
        (1, at(8), at(9), 10, True, ()),
        # normál ütközés: 10:30–11:30 átfedi a 10:00–11:00-t
        (1, at(10, 30), at(11, 30), 10, False, (1,)),
        # határeset: érintkező intervallum (11:00 kezdés a 11:00-s vég után) NEM ütközik
        (1, at(11), at(13), 10, True, ()),
        # határeset: két foglalást is átfed
        (1, at(10, 30), at(13, 30), 10, False, (1, 2)),
        # lemondott foglalás nem blokkol
        (1, at(15), at(16), 10, True, ()),
        # határeset: létszám = kapacitás elfogadott, kapacitás+1 elutasított
        (2, at(9), at(10), 12, True, ()),
        (2, at(9), at(10), 13, False, ()),
        # határeset: pontosan a minimális (15 perc) és a maximális (8 óra) hossz
        (2, at(9), at(9, 15), 5, True, ()),
        (2, at(9), at(17), 5, True, ()),
        (2, at(9), at(17, 1), 5, False, ()),
        (2, at(9), at(9, 14), 5, False, ()),
    ],
)
def test_evaluate_booking_cases(room_id, start, end, attendees, accepted, conflict_ids):
    request = Slot(room_id, start, end, attendees)
    room = next(r for r in ROOMS if r.id == room_id)
    result = evaluate_booking(request, room, ROOMS, EXISTING, POLICY, REF)
    assert result.accepted is accepted
    assert tuple(c.booking_id for c in result.conflicts) == conflict_ids


def test_invalid_input_and_suggestions():
    # hibás bemenet: a vég a kezdet előtt van
    with pytest.raises(InvalidBookingError):
        evaluate_booking(Slot(1, at(11), at(10), 5), ROOMS[0], ROOMS, EXISTING, POLICY, REF)
    # múltbeli kezdés elutasítva
    past = evaluate_booking(Slot(1, datetime(2026, 11, 30, 8, tzinfo=UTC),
                                 datetime(2026, 11, 30, 9, tzinfo=UTC), 5),
                            ROOMS[0], ROOMS, EXISTING, POLICY, REF)
    assert not past.accepted and "múltban" in past.reasons[0]
    # ütközésnél javaslat: 10:30–11:30, 10 fő → A-102 (12 fő) szabad, legkisebb elég nagy;
    # B-201 foglalt 10–12-ig. Az A-101-ben legkorábban 11:00-kor lehet (a 10:00–11:00 vége).
    result = evaluate_booking(Slot(1, at(10, 30), at(11, 30), 10), ROOMS[0], ROOMS,
                              EXISTING, POLICY, REF)
    assert [r.name for r in result.alternative_rooms] == ["A-102"]
    assert result.next_free_start == at(11)
    # a bemenet nem módosult (tiszta függvény)
    assert EXISTING[0].start == at(10)


def test_conflict_pairs_and_utilization():
    overlapping = EXISTING + (Slot(1, at(10, 30), at(10, 45), 2, 5),)
    assert find_all_conflicts(overlapping) == ((1, 5),)
    stats = utilization(ROOMS, EXISTING, at(8), at(18))  # 10 órás ablak
    by_room = {u.room_id: u for u in stats}
    assert by_room[1].booked_hours == 2.0 and by_room[1].utilization_pct == 20.0
    assert by_room[1].booking_count == 2  # a lemondott nem számít
    assert by_room[2].booked_hours == 0.0
    assert by_room[3].utilization_pct == 20.0
    with pytest.raises(InvalidBookingError):
        utilization(ROOMS, EXISTING, at(18), at(8))
