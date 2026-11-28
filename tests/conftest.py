"""Közös tesztkörnyezet: elkülönített, minden tesztnél újra létrehozott adatbázis.

Alapértelmezés: ideiglenes SQLite-fájl. A CI-ben a ``TEST_DATABASE_URL`` egy
PostgreSQL-szolgáltatásra mutat. A telepített rendszer adatbázisát soha nem használjuk.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

# A backend modulok importja előtt: a tesztek soha ne érjék el a valódi adatbázist.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["MAINTENANCE_TOKEN"] = "test-token"

import pytest  # noqa: E402
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.database import Base, make_engine
from backend import models  # noqa: F401


def _make_test_engine(tmp_path: Path, name: str) -> Engine:
    url = os.getenv("TEST_DATABASE_URL")
    if url and name == "main":
        return make_engine(url)
    return make_engine(f"sqlite:///{(tmp_path / f'{name}.db').as_posix()}")


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = _make_test_engine(tmp_path, "main")
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def target_engine(tmp_path: Path) -> Iterator[Engine]:
    """Üres visszaállítási cél (mindig külön SQLite-fájl)."""
    eng = _make_test_engine(tmp_path, "target")
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
