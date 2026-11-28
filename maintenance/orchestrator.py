"""A példánycsere lépésenkénti, folytatható végrehajtása (procedurális munkafolyamat).

Csereútvonal (Render ingyenes csomag: munkaterületenként egy aktív ingyenes példány):

 1. preflight              – azonosítók, jogosultság, kvóta, engedély, mentési hely
 2. freeze_writes          – írási zár a backendben (megvárja a folyamatban lévő írásokat)
 3. final_backup           – végső mentés a forrásból
 4. verify_local_restore   – próbavisszaállítás elkülönített (helyi) adatbázisba + ellenőrzés
 5. delete_source          – a forrás törlése (külön törlési engedéllyel) + törlés kivárása
 6. create_instance        – új példány (egyeztetéssel bizonytalan létrehozás után)
 7. wait_available         – időkorlátos állapotlekérdezés
 8. restore_new            – visszaállítás + ellenőrzés az új példányon
 9. switch_backend         – DATABASE_URL frissítése, új telepítés, kivárása
10. post_verify            – olvasó végpontok vs. mentés, próbaírás, zár még érvényes
11. record_success         – új aktív példány és siker tartós rögzítése
12. unlock                 – írási zár feloldása

Minden lépés után a futási állapot fájlba kerül, így megszakadás után a ``replace``
parancs ugyanattól a ponttól folytatja.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from backend.config import normalize_database_url
from backend.database import Base
from maintenance import backup as backup_ops
from maintenance.backend_client import BackendClient
from maintenance.config import MaintenanceSettings
from maintenance.decisions import (
    check_approval,
    instance_name,
    reconcile_creation,
    to_utc,
)
from maintenance.render_client import NotFound, ProviderError, RenderClient
from maintenance.state import RunState, StateStore, read_json

logger = logging.getLogger("maintenance.orchestrator")

STEPS = (
    "preflight",
    "freeze_writes",
    "final_backup",
    "verify_local_restore",
    "delete_source",
    "create_instance",
    "wait_available",
    "restore_new",
    "switch_backend",
    "post_verify",
    "record_success",
    "unlock",
)


class ReplacementError(Exception):
    """A csere biztonságosan leállt; a karbantartási mód érvényben marad."""


def with_ssl(url: str) -> str:
    """Külső kapcsolathoz ``sslmode=require`` hozzáadása (ha nincs megadva)."""
    url = normalize_database_url(url)
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    query.setdefault("sslmode", "require")
    return urlunsplit(parts._replace(query=urlencode(query)))


def compare_api_with_backup(doc: dict[str, Any], rooms: list[dict], bookings: list[dict]) -> list[str]:
    """A backend olvasó végpontjai által visszaadott adatok összevetése a mentéssel (tiszta függvény)."""
    problems: list[str] = []
    room_keys = ("id", "name", "building", "capacity", "has_projector")
    expected_rooms = sorted(
        (tuple(r[k] for k in room_keys) for r in doc["tables"].get("rooms", []))
    )
    actual_rooms = sorted(tuple(r[k] for k in room_keys) for r in rooms)
    if expected_rooms != actual_rooms:
        problems.append(f"Termek eltérnek ({len(expected_rooms)} vs {len(actual_rooms)}).")

    def norm(b: dict) -> tuple:
        return (
            b["id"], b["room_id"], b["title"], b["organizer"], b["attendees"],
            to_utc(datetime.fromisoformat(b["start_at"].replace("Z", "+00:00"))),
            to_utc(datetime.fromisoformat(b["end_at"].replace("Z", "+00:00"))),
            b["status"],
        )

    expected_b = sorted(map(norm, doc["tables"].get("bookings", [])))
    actual_b = sorted(map(norm, bookings))
    if expected_b != actual_b:
        problems.append(f"Foglalások eltérnek ({len(expected_b)} vs {len(actual_b)}).")
    return problems


async def wait_for(check: Callable[[], Awaitable[bool]], timeout: float, interval: float,
                   what: str, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
    """Időkorlátos várakozás egy feltétel teljesülésére."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        if await check():
            logger.info("Teljesült: %s", what)
            return
        if loop.time() >= deadline:
            raise ReplacementError(f"Időtúllépés várakozás közben: {what}")
        await sleep(interval)


class ReplacementOrchestrator:
    """Egy cserefutás vezérlése tartós állapottal."""

    def __init__(self, settings: MaintenanceSettings, store: StateStore,
                 render: RenderClient, backend: BackendClient,
                 retry_create: bool = False) -> None:
        self.s = settings
        self.store = store
        self.render = render
        self.backend = backend
        self.retry_create = retry_create

    # --- futás ------------------------------------------------------------------------
    @staticmethod
    def new_run(request_id: str, reason: str, source_id: str) -> RunState:
        run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        return RunState(run_id=run_id, request_id=request_id, reason=reason,
                        source_postgres_id=source_id)

    async def run(self, run: RunState) -> RunState:
        """A még el nem végzett lépések végrehajtása sorrendben."""
        run.status = "running"
        run.error = None
        self._save(run, f"Futás indul/folytatódik: {run.run_id} ({run.reason})")
        try:
            for step in STEPS:
                if run.done(step):
                    continue
                logger.info("== Lépés: %s ==", step)
                await getattr(self, f"step_{step}")(run)
                run.steps[step] = datetime.now(timezone.utc).isoformat()
                self._save(run, f"Lépés kész: {step}")
        except Exception as exc:
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
            self._save(run, f"HIBA – a futás leállt: {run.error}")
            logger.error("A csere leállt (%s). A karbantartási mód érvényben marad; "
                         "javítás után a 'replace' paranccsal folytatható.", run.error)
            raise
        run.status = "completed"
        self._save(run, "A csere sikeresen befejeződött.")
        self.store.archive_run(run)
        return run

    def _save(self, run: RunState, message: str) -> None:
        run.note(message)
        logger.info(message)
        self.store.save_run(run)

    # --- segédek ------------------------------------------------------------------------
    async def _external_engine(self, postgres_id: str) -> Engine:
        info = await self.render.get_connection_info(postgres_id)
        return create_engine(with_ssl(info["externalConnectionString"]), pool_pre_ping=True)

    def _approval(self) -> dict | None:
        return read_json(self.s.approval_file)

    def _require_approval(self, run: RunState) -> None:
        ok, message = check_approval(self._approval(), run.source_postgres_id,
                                     datetime.now(timezone.utc), need_delete=True)
        if not ok:
            raise ReplacementError(f"Nincs érvényes engedély: {message}")

    # --- lépések ------------------------------------------------------------------------
    async def step_preflight(self, run: RunState) -> None:
        missing = [name for name, value in (
            ("RENDER_API_KEY", self.s.render_api_key),
            ("RENDER_OWNER_ID", self.s.owner_id),
            ("RENDER_BACKEND_SERVICE_ID", self.s.backend_service_id),
            ("MAINTENANCE_TOKEN", self.s.maintenance_token),
        ) if not value]
        if missing:
            raise ReplacementError(f"Hiányzó beállítás: {', '.join(missing)}")
        self._require_approval(run)
        owner = await self.render.get_owner(self.s.owner_id)
        logger.info("Munkaterület: %s (%s)", owner.get("name", "?"), self.s.owner_id)
        service = await self.render.get_service(self.s.backend_service_id)
        if service.get("ownerId") not in (None, self.s.owner_id):
            raise ReplacementError("A backend szolgáltatás nem a megadott munkaterülethez tartozik.")
        source = await self.render.get_postgres(run.source_postgres_id)
        if source.status != "available":
            raise ReplacementError(
                f"A forrás nem elérhető (állapot: {source.status}). Normál csere csak elérhető "
                "forrásnál fut; helyreállításhoz külön engedélyezett eljárás kell."
            )
        instances = await self.render.list_postgres(self.s.owner_id)
        if self.s.new_db_plan == "free":
            others = [i.id for i in instances if i.plan == "free" and i.id != run.source_postgres_id]
            if others:
                raise ReplacementError(
                    f"Kvóta: már van másik ingyenes példány ({others}); automatikus csomagváltás nincs."
                )
        self.s.backup_dir.mkdir(parents=True, exist_ok=True)
        probe = self.s.backup_dir / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        run.new_postgres_name = instance_name(self.s.new_db_name_prefix, run.run_id)
        logger.info("Új példány: név=%s csomag=%s régió=%s verzió=%s",
                    run.new_postgres_name, self.s.new_db_plan, self.s.new_db_region,
                    self.s.new_db_version)

    async def step_freeze_writes(self, run: RunState) -> None:
        state = await self.backend.set_maintenance(True, f"Adatbázis-csere ({run.run_id})")
        if not state.get("maintenance"):
            raise ReplacementError("Az írási zár bekapcsolása nem sikerült.")

    async def step_final_backup(self, run: RunState) -> None:
        engine = await self._external_engine(run.source_postgres_id)
        try:
            path = await asyncio.to_thread(
                backup_ops.create_backup, engine, run.source_postgres_id, self.s.backup_dir
            )
        finally:
            engine.dispose()
        run.backup_path = str(path)

    def _load_backup(self, run: RunState) -> dict:
        if not run.backup_path:
            raise backup_ops.BackupError("A futáshoz nincs rögzített mentés.")
        return backup_ops.load_backup(Path(run.backup_path))

    async def step_verify_local_restore(self, run: RunState) -> None:
        doc = self._load_backup(run)
        engine = create_engine(self.s.verify_database_url)
        try:
            def restore_and_verify() -> backup_ops.VerificationReport:
                Base.metadata.drop_all(engine)  # a vezérlő saját, elkülönített próbaadatbázisa
                backup_ops.restore_backup(doc, engine)
                return backup_ops.verify_restore(doc, engine)

            report = await asyncio.to_thread(restore_and_verify)
        finally:
            engine.dispose()
        logger.info("Próbavisszaállítás: %s sorok=%s", "OK" if report.ok else "HIBA", report.row_counts)
        if not report.ok:
            raise ReplacementError("Próbavisszaállítás hibás: " + "; ".join(report.problems))

    async def step_delete_source(self, run: RunState) -> None:
        self._require_approval(run)
        try:
            await self.render.delete_postgres(run.source_postgres_id)
            logger.warning("Forráspéldány törlése elindítva: %s", run.source_postgres_id)
        except NotFound:
            logger.info("A forrás már törölve volt")

        async def gone() -> bool:
            try:
                await self.render.get_postgres(run.source_postgres_id)
                return False
            except NotFound:
                return True

        await wait_for(gone, self.s.wait_timeout_seconds, self.s.poll_interval_seconds,
                       "forrás törlése")

    async def step_create_instance(self, run: RunState) -> None:
        name = run.new_postgres_name or instance_name(self.s.new_db_name_prefix, run.run_id)
        run.new_postgres_name = name
        listed = await self.render.list_postgres(self.s.owner_id)
        result = reconcile_creation(run.new_postgres_id, run.create_attempted, name, listed,
                                    self.retry_create)
        logger.info("Létrehozás egyeztetése: %s – %s", result.action, result.message)
        if result.action == "abort":
            raise ReplacementError(result.message)
        if result.action == "adopt":
            run.new_postgres_id = result.instance_id
            return
        run.create_attempted = True
        self._save(run, f"Létrehozási kísérlet: {name}")
        try:
            created = await self.render.create_postgres(
                name=name, owner_id=self.s.owner_id, plan=self.s.new_db_plan,
                region=self.s.new_db_region, version=self.s.new_db_version,
                ip_allow_cidr=self.s.ip_allow_cidr,
            )
            run.new_postgres_id = created.id
        except ProviderError as exc:
            if exc.status_code in (400, 401, 402, 403, 409, 422):
                raise
            # bizonytalan kimenet: egyeztetés a szolgáltatói listával
            listed = await self.render.list_postgres(self.s.owner_id)
            result = reconcile_creation(None, True, name, listed, False)
            if result.action != "adopt":
                raise ReplacementError(f"Bizonytalan létrehozás: {result.message}") from exc
            run.new_postgres_id = result.instance_id
        logger.info("Új példány azonosítója: %s", run.new_postgres_id)

    async def step_wait_available(self, run: RunState) -> None:
        assert run.new_postgres_id

        async def available() -> bool:
            status = (await self.render.get_postgres(run.new_postgres_id)).status
            logger.info("Új példány állapota: %s", status)
            return status == "available"

        await wait_for(available, self.s.wait_timeout_seconds, self.s.poll_interval_seconds,
                       "új példány elérhető")

    async def step_restore_new(self, run: RunState) -> None:
        assert run.new_postgres_id
        doc = self._load_backup(run)
        engine = await self._external_engine(run.new_postgres_id)
        try:
            def restore_and_verify() -> tuple[str, backup_ops.VerificationReport]:
                # allow_reset: csak a futás saját, nyilvántartott célját érintheti
                outcome = backup_ops.restore_backup(doc, engine, allow_reset=True)
                return outcome, backup_ops.verify_restore(doc, engine)

            outcome, report = await asyncio.to_thread(restore_and_verify)
        finally:
            engine.dispose()
        logger.info("Visszaállítás az új példányra: %s, ellenőrzés=%s, sorok=%s",
                    outcome, "OK" if report.ok else "HIBA", report.row_counts)
        if not report.ok:
            raise ReplacementError("Az új példány ellenőrzése hibás: " + "; ".join(report.problems))

    async def step_switch_backend(self, run: RunState) -> None:
        assert run.new_postgres_id
        if not run.deploy_id:
            info = await self.render.get_connection_info(run.new_postgres_id)
            await self.render.update_env_var(
                self.s.backend_service_id, "DATABASE_URL", info["internalConnectionString"]
            )
            logger.info("Backend DATABASE_URL frissítve (érték nem naplózva)")
            run.deploy_id = await self.render.trigger_deploy(self.s.backend_service_id)
            self._save(run, f"Telepítés elindítva: {run.deploy_id}")

        async def live() -> bool:
            status = await self.render.get_deploy(self.s.backend_service_id, run.deploy_id)
            logger.info("Telepítés állapota: %s", status)
            if status in ("build_failed", "update_failed", "canceled", "deactivated", "pre_deploy_failed"):
                raise ReplacementError(f"A telepítés sikertelen: {status}")
            return status == "live"

        await wait_for(live, self.s.wait_timeout_seconds, self.s.poll_interval_seconds,
                       "backend telepítés él")

    async def step_post_verify(self, run: RunState) -> None:
        doc = self._load_backup(run)
        await wait_for(self.backend.health, 300, self.s.poll_interval_seconds, "backend válaszol")
        problems = compare_api_with_backup(doc, await self.backend.rooms(),
                                           await self.backend.all_bookings())
        if problems:
            raise ReplacementError("Utóellenőrzés: " + " ".join(problems))
        logger.info("Az olvasó végpontok a visszaállított tartalmat adják vissza")
        state = await self.backend.get_maintenance()
        if not state.get("maintenance"):
            raise ReplacementError("Az írási zárnak a próbaírásig érvényben kell maradnia.")
        probe = await self.backend.probe(run.run_id)
        logger.info("Próbaírás sikeres az új adatbázisban: id=%s", probe.get("id"))

    async def step_record_success(self, run: RunState) -> None:
        assert run.new_postgres_id
        self.store.set_active(run.new_postgres_id, run.run_id)
        logger.info("Új aktív példány rögzítve: %s", run.new_postgres_id)

    async def step_unlock(self, run: RunState) -> None:
        state = await self.backend.set_maintenance(False, "")
        if state.get("maintenance"):
            raise ReplacementError("Az írási zár feloldása nem sikerült.")
