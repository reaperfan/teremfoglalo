"""SQLAlchemy motor, munkamenet-gyár és a FastAPI-függőség."""

from __future__ import annotations

import logging
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import get_settings, normalize_database_url

logger = logging.getLogger("backend.database")


class Base(DeclarativeBase):
    """Az ORM-modellek közös őse."""


def make_engine(url: str) -> Engine:
    """Motor létrehozása; SQLite esetén több szálból is használható kapcsolattal."""
    url = normalize_database_url(url)
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True)


engine = make_engine(get_settings().database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """Kérésenkénti munkamenet: hiba esetén visszagörget, végül mindig lezár."""
    session = SessionLocal()
    try:
        yield session
    except SQLAlchemyError:
        session.rollback()
        logger.exception("Adatbázis-munkamenet visszagörgetve adatbázishiba miatt")
        raise
    except Exception:
        session.rollback()  # üzleti hiba (pl. 404/409): nincs mit naplózni itt
        raise
    finally:
        session.close()


def init_db(bind: Engine | None = None) -> None:
    """Hiányzó táblák létrehozása (idempotens)."""
    from backend import models  # noqa: F401  – a modellek regisztrálása

    Base.metadata.create_all(bind=bind or engine)
