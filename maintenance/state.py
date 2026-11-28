"""Tartós futási állapot és egyfolyamatos zár (a cserélendő adatbázistól független)."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, IO

logger = logging.getLogger("maintenance.state")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_write_json(path: Path, data: Any) -> None:
    """JSON írása ideiglenes fájlon keresztül (megszakításkor sem sérül)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    """JSON beolvasása; hiányzó fájlnál ``None``."""
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass
class RunState:
    """Egy cserefutás nyilvántartása. Minden lépés után tartósan mentjük."""

    run_id: str
    request_id: str
    reason: str
    source_postgres_id: str
    started_at: str = field(default_factory=_now)
    status: str = "running"  # running | failed | completed
    steps: dict[str, str] = field(default_factory=dict)  # lépés → befejezés ideje
    backup_path: str | None = None
    new_postgres_name: str | None = None
    new_postgres_id: str | None = None
    create_attempted: bool = False
    deploy_id: str | None = None
    error: str | None = None
    log: list[str] = field(default_factory=list)

    def done(self, step: str) -> bool:
        return step in self.steps

    def note(self, message: str) -> None:
        self.log.append(f"{_now()} {message}")


class StateStore:
    """A futási állapot, az aktív példány és a teljesített kérések tárolója."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.run_file = state_dir / "run_state.json"
        self.active_file = state_dir / "active.json"
        self.history_file = state_dir / "history.json"

    def load_run(self) -> RunState | None:
        data = read_json(self.run_file)
        return RunState(**data) if data else None

    def save_run(self, run: RunState) -> None:
        atomic_write_json(self.run_file, asdict(run))

    def archive_run(self, run: RunState) -> None:
        """Befejezett futás áthelyezése a történetbe."""
        history = read_json(self.history_file) or {"completed_requests": [], "runs": []}
        if run.status == "completed" and run.request_id not in history["completed_requests"]:
            history["completed_requests"].append(run.request_id)
        history["runs"].append(asdict(run))
        atomic_write_json(self.history_file, history)
        self.run_file.unlink(missing_ok=True)

    def completed_requests(self) -> frozenset[str]:
        history = read_json(self.history_file) or {}
        return frozenset(history.get("completed_requests", []))

    def active_postgres_id(self, default: str) -> str:
        data = read_json(self.active_file)
        return data["postgres_id"] if data else default

    def set_active(self, postgres_id: str, run_id: str) -> None:
        atomic_write_json(
            self.active_file, {"postgres_id": postgres_id, "since": _now(), "run_id": run_id}
        )


class ProcessLock:
    """Operációs rendszer szintű, nem blokkoló fájlzár.

    A zárat a rendszer a folyamat kilépésekor (összeomláskor is) feloldja, így nincs
    „beragadt” zár, de két példány egyszerre nem futhat.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle: IO[str] | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+", encoding="utf-8")
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise RuntimeError(f"Már fut egy másik példány (zár: {self.path.name}).") from exc
        self._handle = handle
        logger.debug("Zár megszerezve: %s", self.path)

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> ProcessLock:
        self.acquire()
        return self

    def __exit__(self, *_: object) -> None:
        self.release()
