"""FastAPI-alkalmazás: REST-végpontok, hibakezelés, karbantartási vezérlés."""

from __future__ import annotations

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from backend import rules
from backend.config import get_settings
from backend.database import get_db, init_db
from backend.schemas import (
    AlternativeRoomOut,
    BookingCreate,
    BookingOut,
    ConflictOut,
    EvaluationOut,
    MaintenanceState,
    ProbeOut,
    ProbeRequest,
    RoomCreate,
    RoomOut,
    UtilizationOut,
)
from backend.services import (
    BookingService,
    DuplicateError,
    MaintenanceActiveError,
    MaintenanceService,
    NotFoundError,
    RuleViolationError,
)

settings = get_settings()
logging.basicConfig(
    level=settings.log_level,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("backend.api")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Induláskor a hiányzó táblák létrehozása."""
    try:
        init_db()
        logger.info("Adatbázis-séma ellenőrizve")
    except OperationalError:
        logger.exception("Az adatbázis nem érhető el induláskor")
    yield


app = FastAPI(title="Teremfoglaló API", version="1.0.0", lifespan=lifespan)

DbSession = Annotated[Session, Depends(get_db)]


def get_service(db: DbSession) -> BookingService:
    """Szolgáltatásobjektum kérésenként."""
    policy = rules.BookingPolicy(
        min_minutes=settings.min_booking_minutes, max_hours=settings.max_booking_hours
    )
    return BookingService(db, policy)


Service = Annotated[BookingService, Depends(get_service)]


def require_maintenance_token(
    x_maintenance_token: Annotated[str | None, Header()] = None,
) -> None:
    """A karbantartási végpontok hitelesítése (``X-Maintenance-Token`` fejléc)."""
    expected = get_settings().maintenance_token
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Karbantartási API kikapcsolva.")
    if not x_maintenance_token or not secrets.compare_digest(x_maintenance_token, expected):
        logger.warning("Sikertelen karbantartási hitelesítés")
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Érvénytelen karbantartási token.")


# --- hibakezelők ---------------------------------------------------------------
@app.exception_handler(NotFoundError)
async def _not_found(_: Request, exc: NotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exc)})


@app.exception_handler(DuplicateError)
async def _duplicate(_: Request, exc: DuplicateError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(MaintenanceActiveError)
async def _maintenance(_: Request, exc: MaintenanceActiveError) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": f"Karbantartás: az írás átmenetileg tiltott. {exc}"},
        headers={"Retry-After": "600"},
    )


@app.exception_handler(rules.InvalidBookingError)
async def _invalid(_: Request, exc: rules.InvalidBookingError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exc)})


@app.exception_handler(SQLAlchemyError)
async def _db_error(_: Request, exc: SQLAlchemyError) -> JSONResponse:
    logger.error("Adatbázishiba: %s", type(exc).__name__)
    return JSONResponse(status_code=503, content={"detail": "Az adatbázis átmenetileg nem érhető el."})


def evaluation_out(evaluation: rules.Evaluation) -> EvaluationOut:
    """Szabályeredmény → válaszmodell."""
    return EvaluationOut(
        accepted=evaluation.accepted,
        reasons=list(evaluation.reasons),
        conflicts=[
            ConflictOut(booking_id=c.booking_id, start_at=c.start, end_at=c.end)
            for c in evaluation.conflicts
        ],
        alternative_rooms=[
            AlternativeRoomOut(id=r.id, name=r.name, capacity=r.capacity)
            for r in evaluation.alternative_rooms
        ],
        next_free_start=evaluation.next_free_start,
    )


# --- állapot ---------------------------------------------------------------------
@app.get("/health", tags=["infra"])
def health() -> dict[str, str]:
    """Egyszerű életjel (nem alkalmazási végpont)."""
    return {"status": "ok"}


# --- termek ----------------------------------------------------------------------
@app.get("/rooms", response_model=list[RoomOut], tags=["rooms"])
def list_rooms(service: Service, min_capacity: Annotated[int, Query(ge=0)] = 0) -> list:
    """Termek listája."""
    return service.list_rooms(min_capacity)


@app.get("/rooms/{room_id}", response_model=RoomOut, tags=["rooms"])
def get_room(room_id: int, service: Service):
    """Egy terem adatai."""
    return service.get_room(room_id)


@app.post("/rooms", response_model=RoomOut, status_code=201, tags=["rooms"])
def create_room(payload: RoomCreate, service: Service):
    """Új terem felvétele."""
    return service.create_room(**payload.model_dump())


# --- foglalások ------------------------------------------------------------------
@app.get("/bookings", response_model=list[BookingOut], tags=["bookings"])
def list_bookings(
    service: Service,
    room_id: int | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    include_cancelled: bool = False,
) -> list:
    """Foglalások szűrése teremre és időablakra."""
    return service.list_bookings(room_id, date_from, date_to, include_cancelled)


@app.get("/bookings/{booking_id}", response_model=BookingOut, tags=["bookings"])
def get_booking(booking_id: int, service: Service):
    """Egy foglalás részletei."""
    return service.get_booking(booking_id)


@app.post("/bookings/check", response_model=EvaluationOut, tags=["bookings"])
def check_booking(payload: BookingCreate, service: Service) -> EvaluationOut:
    """A foglalási szabály előzetes futtatása mentés nélkül."""
    evaluation = service.evaluate(
        payload.room_id, payload.start_at, payload.end_at, payload.attendees
    )
    return evaluation_out(evaluation)


@app.post("/bookings", response_model=BookingOut, status_code=201, tags=["bookings"])
def create_booking(payload: BookingCreate, service: Service):
    """Foglalás létrehozása. Ütközésnél 409, egyéb szabálysértésnél 422."""
    try:
        return service.create_booking(**payload.model_dump())
    except RuleViolationError as exc:
        code = 409 if exc.evaluation.conflicts else 422
        raise HTTPException(
            status_code=code,
            detail={
                "message": "A foglalás nem teljesíthető.",
                "evaluation": evaluation_out(exc.evaluation).model_dump(mode="json"),
            },
        ) from exc


@app.delete("/bookings/{booking_id}", response_model=BookingOut, tags=["bookings"])
def cancel_booking(booking_id: int, service: Service):
    """Foglalás lemondása (logikai törlés)."""
    return service.cancel_booking(booking_id)


# --- statisztika -----------------------------------------------------------------
@app.get("/stats/utilization", response_model=list[UtilizationOut], tags=["stats"])
def utilization(
    service: Service,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
) -> list[UtilizationOut]:
    """Termenkénti kihasználtság (alapértelmezés: a következő 7 nap)."""
    start = rules.ensure_utc(date_from) if date_from else datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    end = rules.ensure_utc(date_to) if date_to else start + timedelta(days=7)
    return [UtilizationOut(**vars(u)) for u in service.utilization(start, end)]


# --- karbantartás (hitelesített) -------------------------------------------------
@app.get(
    "/admin/maintenance",
    response_model=MaintenanceState,
    dependencies=[Depends(require_maintenance_token)],
    tags=["admin"],
)
def get_maintenance(db: DbSession) -> MaintenanceState:
    """Írási zár állapota."""
    state = MaintenanceService(db).get()
    return MaintenanceState(maintenance=state.maintenance, reason=state.reason)


@app.put(
    "/admin/maintenance",
    response_model=MaintenanceState,
    dependencies=[Depends(require_maintenance_token)],
    tags=["admin"],
)
def set_maintenance(payload: MaintenanceState, db: DbSession) -> MaintenanceState:
    """Írási zár be- vagy kikapcsolása (megvárja a folyamatban lévő írásokat)."""
    state = MaintenanceService(db).set(payload.maintenance, payload.reason)
    return MaintenanceState(maintenance=state.maintenance, reason=state.reason)


@app.post(
    "/admin/probe",
    response_model=ProbeOut,
    status_code=201,
    dependencies=[Depends(require_maintenance_token)],
    tags=["admin"],
)
def maintenance_probe(payload: ProbeRequest, db: DbSession):
    """Ellenőrzött próbaírás az új adatbázisba."""
    return MaintenanceService(db).probe(payload.run_id)
