"""API-integrációs teszt: HTTP-kérés → szolgáltatás + szabály → tesztadatbázis → válasz.

A valódi FastAPI-alkalmazás és SQLAlchemy-kód fut; csak az adatbázis-kapcsolatot adó
``get_db`` függőséget irányítjuk az elkülönített, tesztenként újra létrehozott adatbázisra.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.database import get_db
from backend.main import app
from backend.models import Booking


def test_booking_flow_through_api(session_factory):
    def override_db() -> Iterator:
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            room = client.post("/rooms", json={"name": "T-1", "building": "Teszt",
                                               "capacity": 10, "has_projector": True})
            assert room.status_code == 201
            room_id = room.json()["id"]

            day = (datetime.now(timezone.utc) + timedelta(days=3)).replace(
                hour=9, minute=0, second=0, microsecond=0)
            payload = {"room_id": room_id, "title": "Megbeszélés", "organizer": "Teszt",
                       "attendees": 8, "start_at": day.isoformat(),
                       "end_at": (day + timedelta(hours=1)).isoformat()}
            created = client.post("/bookings", json=payload)
            assert created.status_code == 201
            booking_id = created.json()["id"]

            # visszaolvasás az API-n és közvetlenül az adatbázisból
            fetched = client.get(f"/bookings/{booking_id}")
            assert fetched.status_code == 200 and fetched.json()["title"] == "Megbeszélés"
            with session_factory() as s:
                rows = s.scalars(select(Booking)).all()
                assert [(b.id, b.room_id, b.status) for b in rows] == [(booking_id, room_id, "active")]

            # ütköző kérés → 409 + szabályeredmény, adatbázis változatlan
            clash = client.post("/bookings", json={**payload, "start_at": (day + timedelta(minutes=30)).isoformat(),
                                                   "end_at": (day + timedelta(minutes=90)).isoformat()})
            assert clash.status_code == 409
            assert clash.json()["detail"]["evaluation"]["conflicts"][0]["booking_id"] == booking_id
            # kapacitás túllépése → 422
            assert client.post("/bookings", json={**payload, "attendees": 11,
                               "start_at": (day + timedelta(hours=2)).isoformat(),
                               "end_at": (day + timedelta(hours=3)).isoformat()}).status_code == 422
            # hibás bemenet és nem létező erőforrás
            assert client.post("/bookings", json={**payload, "end_at": payload["start_at"]}).status_code == 422
            assert client.get("/bookings/9999").status_code == 404
            with session_factory() as s:
                assert len(s.scalars(select(Booking)).all()) == 1

            # statisztika a felvett foglalásból
            stats = client.get("/stats/utilization", params={
                "date_from": day.replace(hour=0).isoformat(),
                "date_to": (day.replace(hour=0) + timedelta(days=1)).isoformat()})
            assert stats.status_code == 200
            assert stats.json()[0]["booked_hours"] == 1.0

            # karbantartási mód: hitelesítés nélkül tiltott, bekapcsolva az írás 503
            assert client.put("/admin/maintenance", json={"maintenance": True}).status_code == 401
            headers = {"X-Maintenance-Token": "test-token"}
            assert client.put("/admin/maintenance", json={"maintenance": True, "reason": "teszt"},
                              headers=headers).json()["maintenance"] is True
            blocked = client.post("/rooms", json={"name": "T-2", "building": "X", "capacity": 5})
            assert blocked.status_code == 503
            assert client.post("/admin/probe", json={"run_id": "t"}, headers=headers).status_code == 201
            client.put("/admin/maintenance", json={"maintenance": False}, headers=headers)
            assert client.delete(f"/bookings/{booking_id}").json()["status"] == "cancelled"
    finally:
        app.dependency_overrides.clear()
