"""Környezetfüggő beállítások betöltése (.env vagy a szolgáltató környezeti változói)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


def normalize_database_url(url: str) -> str:
    """A régi ``postgres://`` sémát SQLAlchemy-kompatibilis alakra hozza."""
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url


@dataclass(frozen=True)
class Settings:
    """A backend futási beállításai."""

    database_url: str
    maintenance_token: str
    log_level: str
    max_booking_hours: int
    min_booking_minutes: int


@lru_cache
def get_settings() -> Settings:
    """Beállítások egyszeri beolvasása a környezetből."""
    return Settings(
        database_url=normalize_database_url(
            os.getenv("DATABASE_URL", "sqlite:///./local.db")
        ),
        maintenance_token=os.getenv("MAINTENANCE_TOKEN", ""),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        max_booking_hours=int(os.getenv("MAX_BOOKING_HOURS", "8")),
        min_booking_minutes=int(os.getenv("MIN_BOOKING_MINUTES", "15")),
    )
