"""Mentés és visszaállítás (a vezérlő újrafelhasználható műveletei).

Formátum: egyetlen JSON-fájl (``teremfoglalo-backup/1``), amely tartalmazza
  * a sémát (oszlopnevek, típusok, nullázhatóság) – az adattípusok ellenőrzéséhez,
  * a táblák összes sorát típushelyes szerializálással (időpontok UTC ISO 8601),
  * a sorok SHA-256 ellenőrzőösszegét,
  * a forrás azonosítóját és a készítés időpontját,
  * a témaspecifikus szabály referenciaeredményét rögzített időablakra.
A fájlnév is tartalmazza az időpontot és a forrás azonosítóját.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Boolean, DateTime, Integer, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.sql.schema import Table

from backend import rules
from backend.database import Base
from backend import models  # noqa: F401  – a táblák regisztrálása
from maintenance.decisions import (
    BACKUP_FORMAT,
    tables_checksum,
    to_utc,
    validate_backup_document,
)

logger = logging.getLogger("maintenance.backup")

APP_TABLES = ("rooms", "bookings")


class BackupError(Exception):
    """Hiányzó, sérült vagy nem használható mentés."""


class RestoreError(Exception):
    """A visszaállítás vagy annak ellenőrzése sikertelen."""


@dataclass
class VerificationReport:
    """A visszaállítás ellenőrzésének eredménye."""

    ok: bool = True
    problems: list[str] = field(default_factory=list)
    row_counts: dict[str, int] = field(default_factory=dict)

    def fail(self, message: str) -> None:
        self.ok = False
        self.problems.append(message)


# --- szerializálás -------------------------------------------------------------------
def _serialize(value: Any) -> Any:
    if isinstance(value, datetime):
        return to_utc(value).isoformat()
    return value


def _deserialize(column_type: Any, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column_type, DateTime):
        return to_utc(datetime.fromisoformat(value))
    if isinstance(column_type, Boolean):
        return bool(value)
    if isinstance(column_type, Integer):
        return int(value)
    return value


def _schema_of(table: Table) -> list[dict[str, Any]]:
    return [
        {"name": c.name, "type": type(c.type).__name__, "nullable": bool(c.nullable)}
        for c in table.columns
    ]


def _read_tables(engine: Engine) -> dict[str, list[dict[str, Any]]]:
    """Az összes ismert tábla sorai azonosító szerint rendezve, szerializálva."""
    existing = set(inspect(engine).get_table_names())
    result: dict[str, list[dict[str, Any]]] = {}
    with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing:
                continue
            rows = conn.execute(select(table).order_by(*table.primary_key.columns)).mappings()
            result[table.name] = [{k: _serialize(v) for k, v in row.items()} for row in rows]
    return result


# --- szabályeredmény (az azonos szabályeredmény ellenőrzéséhez) ---------------------
def rule_fingerprint(tables: dict[str, list[dict[str, Any]]],
                     window_start: datetime, window_end: datetime) -> dict[str, Any]:
    """A foglalási szabály eredménye adott, rögzített referencia-időablakra."""
    rooms = tuple(
        rules.RoomInfo(r["id"], r["name"], r["capacity"]) for r in tables.get("rooms", [])
    )
    slots = tuple(
        rules.Slot(
            room_id=b["room_id"],
            start=datetime.fromisoformat(b["start_at"]),
            end=datetime.fromisoformat(b["end_at"]),
            attendees=b["attendees"],
            booking_id=b["id"],
            status=b["status"],
        )
        for b in tables.get("bookings", [])
    )
    return {
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        "conflict_pairs": [list(p) for p in rules.find_all_conflicts(slots)],
        "utilization": [
            [u.room_id, u.booked_hours, u.booking_count]
            for u in rules.utilization(rooms, slots, window_start, window_end)
        ] if rooms else [],
    }


# --- mentés --------------------------------------------------------------------------
def create_backup(engine: Engine, source_id: str, out_dir: Path,
                  now: datetime | None = None) -> Path:
    """Teljes mentés készítése a forrásból; atomikus fájlírással."""
    created = to_utc(now or datetime.now(timezone.utc))
    tables = _read_tables(engine)
    window_start = created.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=30)
    window_end = window_start + timedelta(days=90)
    doc = {
        "format": BACKUP_FORMAT,
        "created_at": created.isoformat(),
        "source_id": source_id,
        "schema": {t.name: _schema_of(t) for t in Base.metadata.sorted_tables},
        "tables": tables,
        "checksum": tables_checksum(tables),
        "rule_check": rule_fingerprint(tables, window_start, window_end),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_source = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in source_id)
    path = out_dir / f"backup_{created.strftime('%Y%m%dT%H%M%SZ')}_{safe_source}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    logger.info(
        "Mentés kész: %s (%s)", path.name,
        ", ".join(f"{k}={len(v)}" for k, v in tables.items()),
    )
    return path


def load_backup(path: Path) -> dict[str, Any]:
    """Mentés beolvasása és ellenőrzése. Hiányzó vagy sérült fájlnál ``BackupError``."""
    if not path.exists():
        raise BackupError(f"A mentés nem található: {path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BackupError(f"A mentés nem olvasható: {exc}") from exc
    errors = validate_backup_document(doc)
    if errors:
        raise BackupError("Hibás mentés: " + "; ".join(errors))
    return doc


# --- visszaállítás -------------------------------------------------------------------
def _app_row_count(engine: Engine) -> int:
    existing = set(inspect(engine).get_table_names())
    with engine.connect() as conn:
        return sum(
            conn.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar_one()
            for name in APP_TABLES
            if name in existing
        )


def _reset_sequences(engine: Engine) -> None:
    """PostgreSQL-en az azonosító-szekvenciák a legnagyobb id-hoz igazítása."""
    if engine.dialect.name != "postgresql":
        return  # SQLite: a következő rowid a MAX(id)+1, nincs teendő
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            conn.execute(text(
                f"SELECT setval(pg_get_serial_sequence('{table.name}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {table.name}), 1), "
                f"(SELECT MAX(id) FROM {table.name}) IS NOT NULL)"
            ))


def restore_backup(doc: dict[str, Any], engine: Engine, allow_reset: bool = False) -> str:
    """Mentés visszaállítása üres céladatbázisba.

    Visszatérés: ``"restored"`` vagy ``"already_restored"`` (újrafuttatáskor nem
    duplikál). Nem üres, eltérő tartalmú célnál csak ``allow_reset`` (a futás saját,
    nyilvántartott célja) esetén töröl és tölt újra; egyébként ``RestoreError``.
    """
    errors = validate_backup_document(doc)
    if errors:
        raise BackupError("Hibás mentés: " + "; ".join(errors))
    Base.metadata.create_all(engine)
    if _app_row_count(engine) > 0:
        if verify_restore(doc, engine).ok:
            logger.info("A cél már a mentés tartalmát hordozza – nincs újratöltés")
            return "already_restored"
        if not allow_reset:
            raise RestoreError("A céladatbázis nem üres és eltér a mentéstől.")
        logger.warning("Részleges korábbi visszaállítás törlése a futás saját céljában")
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            rows = doc["tables"].get(table.name, [])
            if not rows:
                continue
            columns = {c.name: c.type for c in table.columns}
            conn.execute(
                table.insert(),
                [{k: _deserialize(columns[k], v) for k, v in row.items() if k in columns}
                 for row in rows],
            )
    _reset_sequences(engine)
    logger.info("Visszaállítás kész")
    return "restored"


def _sequence_ok(engine: Engine, table: str, max_id: int) -> bool:
    if engine.dialect.name != "postgresql" or max_id == 0:
        return True
    with engine.connect() as conn:
        sequence = conn.execute(
            text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": table}
        ).scalar_one()
        if sequence is None:
            return True
        last = conn.execute(text(f"SELECT last_value FROM {sequence}")).scalar_one()
    return int(last) >= max_id


def verify_restore(doc: dict[str, Any], engine: Engine) -> VerificationReport:
    """A visszaállított adatbázis ellenőrzése a mentéshez képest.

    Ellenőrzi: (1) séma és adattípusok, (2) minden sor tartalma, (3) idegen kulcsok
    helyessége, (4) azonosítóképzés (szekvencia ≥ max id), (5) a foglalási szabály
    azonos eredménye ugyanarra a referencia-időablakra.
    """
    report = VerificationReport()
    actual_tables = _read_tables(engine)
    for name, columns in doc["schema"].items():
        if name not in actual_tables:
            report.fail(f"Hiányzó tábla: {name}")
            continue
        expected_cols = {c["name"]: c["type"] for c in columns}
        current = {c["name"]: c["type"] for c in _schema_of(Base.metadata.tables[name])}
        if expected_cols != current:
            report.fail(f"Eltérő séma/adattípus: {name}")
    for name, expected_rows in doc["tables"].items():
        actual_rows = actual_tables.get(name, [])
        report.row_counts[name] = len(actual_rows)
        if name == "maintenance_probes":
            continue  # a csere utáni próbaírás új sort hozhat létre
        if actual_rows != expected_rows:
            report.fail(f"Eltérő sortartalom: {name} ({len(expected_rows)} vs {len(actual_rows)})")
    room_ids = {r["id"] for r in actual_tables.get("rooms", [])}
    orphans = [b["id"] for b in actual_tables.get("bookings", []) if b["room_id"] not in room_ids]
    if orphans:
        report.fail(f"Hibás kapcsolat (nem létező terem): foglalások {orphans}")
    for name, rows in actual_tables.items():
        max_id = max((r["id"] for r in rows), default=0)
        if not _sequence_ok(engine, name, max_id):
            report.fail(f"Az azonosító-szekvencia elmarad a legnagyobb id mögött: {name}")
    ref = doc["rule_check"]
    recomputed = rule_fingerprint(
        actual_tables,
        datetime.fromisoformat(ref["window_start"]),
        datetime.fromisoformat(ref["window_end"]),
    )
    if recomputed != ref:
        report.fail("A foglalási szabály eredménye eltér a mentéskori eredménytől.")
    return report
