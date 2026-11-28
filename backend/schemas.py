"""Pydantic-modellek a JSON-kéréstörzsekhez és -válaszokhoz."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RoomCreate(BaseModel):
    """Új terem felvétele."""

    name: str = Field(min_length=1, max_length=80)
    building: str = Field(min_length=1, max_length=80)
    capacity: int = Field(gt=0, le=1000)
    has_projector: bool = False


class RoomOut(RoomCreate):
    """Terem a válaszban."""

    model_config = ConfigDict(from_attributes=True)
    id: int


class BookingCreate(BaseModel):
    """Foglalási kérés. Az időpontok ISO 8601 formátumúak; időzóna nélkül UTC."""

    room_id: int = Field(gt=0)
    title: str = Field(min_length=1, max_length=120)
    organizer: str = Field(min_length=1, max_length=80)
    attendees: int = Field(gt=0, le=1000)
    start_at: datetime
    end_at: datetime

    @model_validator(mode="after")
    def _end_after_start(self) -> BookingCreate:
        if self.end_at <= self.start_at:
            raise ValueError("end_at legyen később, mint start_at")
        return self


class BookingOut(BaseModel):
    """Foglalás a válaszban."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    room_id: int
    title: str
    organizer: str
    attendees: int
    start_at: datetime
    end_at: datetime
    status: str
    created_at: datetime


class ConflictOut(BaseModel):
    """Ütköző foglalás rövid leírása."""

    booking_id: int | None
    start_at: datetime
    end_at: datetime


class AlternativeRoomOut(BaseModel):
    """Javasolt alternatív terem."""

    id: int
    name: str
    capacity: int


class EvaluationOut(BaseModel):
    """A foglalási szabály eredménye."""

    accepted: bool
    reasons: list[str]
    conflicts: list[ConflictOut]
    alternative_rooms: list[AlternativeRoomOut]
    next_free_start: datetime | None


class UtilizationOut(BaseModel):
    """Terem kihasználtsága."""

    room_id: int
    room_name: str
    booked_hours: float
    utilization_pct: float
    booking_count: int


class MaintenanceState(BaseModel):
    """Karbantartási mód (írási zár) állapota."""

    maintenance: bool
    reason: str = ""


class ProbeRequest(BaseModel):
    """Karbantartási próbaírás kérése."""

    run_id: str = Field(min_length=1, max_length=64)


class ProbeOut(BaseModel):
    """Próbaírás eredménye."""

    id: int
    run_id: str
    created_at: datetime
