"""A karbantartó vezérlő belépési pontja.

Parancsok::

    python -m maintenance check            # egyszeri aszinkron állapotellenőrzés
    python -m maintenance run              # időzített ellenőrzés (APScheduler)
    python -m maintenance run --auto-replace   # ... és engedély esetén csere
    python -m maintenance replace          # kézi csere / félbeszakadt futás folytatása
    python -m maintenance replace --retry-create   # bizonytalan létrehozás után, kézi ellenőrzéssel
    python -m maintenance status           # futási állapot kiírása
    python -m maintenance backup --database-url URL --source-id ID
    python -m maintenance restore-test --backup FILE --target-url URL
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from backend.database import make_engine

from maintenance import backup as backup_ops
from maintenance.backend_client import BackendClient
from maintenance.config import MaintenanceSettings, load_settings
from maintenance.decisions import Decision, check_approval, decide_replacement
from maintenance.orchestrator import ReplacementOrchestrator
from maintenance.render_client import ProviderError, RenderClient
from maintenance.state import ProcessLock, StateStore, read_json

logger = logging.getLogger("maintenance")


def setup_logging(settings: MaintenanceSettings) -> None:
    """Konzol- és fájlnapló; a httpx kérésnaplója csak figyelmeztetéstől."""
    log_dir = settings.data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    if hasattr(sys.stdout, "reconfigure"):  # Windows-konzol: ékezetek és nyilak UTF-8-ban
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    fmt = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in (logging.StreamHandler(sys.stdout),
                    logging.FileHandler(log_dir / "maintenance.log", encoding="utf-8")):
        handler.setFormatter(fmt)
        root.addHandler(handler)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)


def make_render(settings: MaintenanceSettings) -> RenderClient:
    return RenderClient(settings.render_api_key, settings.render_api_base,
                        settings.http_timeout, settings.max_retries)


def make_backend(settings: MaintenanceSettings) -> BackendClient:
    return BackendClient(settings.backend_url, settings.maintenance_token, settings.http_timeout)


async def check_once(settings: MaintenanceSettings, store: StateStore) -> Decision:
    """Egy aszinkron állapotellenőrzés a Render API-n keresztül."""
    active_id = store.active_postgres_id(settings.source_postgres_id)
    if not active_id or not settings.render_api_key:
        logger.warning("Ellenőrzés kihagyva: hiányzó RENDER_POSTGRES_ID vagy RENDER_API_KEY")
        return Decision(False, "Hiányzó beállítás.")
    instance, error = None, None
    async with make_render(settings) as render:
        try:
            instance = await render.get_postgres(active_id)
        except ProviderError as exc:
            error = str(exc)
    decision = decide_replacement(
        instance, error, datetime.now(timezone.utc), settings.expiry_threshold_days,
        settings.planned_maintenance_at, store.completed_requests(),
    )
    logger.info(
        "Ellenőrzés: példány=%s állapot=%s lejárat=%s → csere=%s (%s)",
        active_id,
        instance.status if instance else "?",
        instance.expires_at.isoformat() if instance and instance.expires_at else "-",
        decision.replace, decision.reason,
    )
    return decision


async def replace(settings: MaintenanceSettings, store: StateStore,
                  request_id: str, reason: str, retry_create: bool = False) -> None:
    """Csere indítása vagy a félbeszakadt futás folytatása (egyszerre csak egy)."""
    with ProcessLock(settings.state_dir / "replace.lock"):
        run = store.load_run()
        if run is not None:
            logger.warning("Félbeszakadt futás folytatása: %s (állapot: %s, kész lépések: %s)",
                           run.run_id, run.status, list(run.steps))
        else:
            source = store.active_postgres_id(settings.source_postgres_id)
            ok, message = check_approval(read_json(settings.approval_file), source,
                                         datetime.now(timezone.utc), need_delete=True)
            if not ok:
                raise SystemExit(f"Csere nem indítható: {message}")
            run = ReplacementOrchestrator.new_run(request_id, reason, source)
        async with make_render(settings) as render, make_backend(settings) as backend:
            orchestrator = ReplacementOrchestrator(settings, store, render, backend, retry_create)
            await orchestrator.run(run)


async def scheduled_job(settings: MaintenanceSettings, store: StateStore, auto_replace: bool) -> None:
    """Az ütemezett feladat: ellenőrzés, majd engedély esetén csere."""
    try:
        if store.load_run() is not None:
            logger.warning("Félbeszakadt csere van nyilvántartva – kézi 'replace' folytatás szükséges.")
            return
        decision = await check_once(settings, store)
        if decision.replace and decision.request_id:
            if not auto_replace:
                logger.warning("Csere indokolt, de az automatikus csere ki van kapcsolva "
                               "(--auto-replace). Kézi indítás: python -m maintenance replace")
                return
            await replace(settings, store, decision.request_id, decision.reason)
    except SystemExit as exc:
        logger.warning("%s", exc)
    except Exception:
        logger.exception("Az ütemezett karbantartási feladat hibával leállt")


async def run_scheduler(settings: MaintenanceSettings, store: StateStore, auto_replace: bool) -> None:
    """Időzített ellenőrzés futtatása; egyszerre csak egy ütemező lehet aktív."""
    with ProcessLock(settings.state_dir / "scheduler.lock"):
        scheduler = AsyncIOScheduler(timezone="UTC")
        scheduler.add_job(
            scheduled_job, "interval", seconds=settings.check_interval_seconds,
            args=(settings, store, auto_replace), max_instances=1, coalesce=True,
            next_run_time=datetime.now(timezone.utc), id="db-health-check",
        )
        scheduler.start()
        logger.info("Ütemező elindult: %d másodpercenként, automatikus csere=%s",
                    settings.check_interval_seconds, auto_replace)
        try:
            await asyncio.Event().wait()
        finally:
            scheduler.shutdown(wait=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m maintenance", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    p_run = sub.add_parser("run")
    p_run.add_argument("--auto-replace", action="store_true")
    p_rep = sub.add_parser("replace")
    p_rep.add_argument("--reason", default="Kézi karbantartási parancs")
    p_rep.add_argument("--retry-create", action="store_true")
    sub.add_parser("status")
    p_bak = sub.add_parser("backup")
    p_bak.add_argument("--database-url", required=True)
    p_bak.add_argument("--source-id", required=True)
    p_rt = sub.add_parser("restore-test")
    p_rt.add_argument("--backup", required=True, type=Path)
    p_rt.add_argument("--target-url", required=True)
    args = parser.parse_args(argv)

    settings = load_settings()
    setup_logging(settings)
    store = StateStore(settings.state_dir)

    try:
        if args.command == "check":
            asyncio.run(check_once(settings, store))
        elif args.command == "run":
            asyncio.run(run_scheduler(settings, store, args.auto_replace))
        elif args.command == "replace":
            request_id = f"manual:{datetime.now(timezone.utc).isoformat()}"
            asyncio.run(replace(settings, store, request_id, args.reason, args.retry_create))
        elif args.command == "status":
            print(json.dumps({
                "active": read_json(store.active_file),
                "current_run": read_json(store.run_file),
                "completed_requests": sorted(store.completed_requests()),
            }, ensure_ascii=False, indent=2))
        elif args.command == "backup":
            engine = make_engine(args.database_url)
            path = backup_ops.create_backup(engine, args.source_id, settings.backup_dir)
            print(path)
        elif args.command == "restore-test":
            doc = backup_ops.load_backup(args.backup)
            engine = make_engine(args.target_url)
            outcome = backup_ops.restore_backup(doc, engine)
            report = backup_ops.verify_restore(doc, engine)
            print(json.dumps({"outcome": outcome, "ok": report.ok, "problems": report.problems,
                              "row_counts": report.row_counts}, ensure_ascii=False, indent=2))
            return 0 if report.ok else 1
    except KeyboardInterrupt:
        logger.info("Leállítva (Ctrl+C)")
    except RuntimeError as exc:
        logger.error("%s", exc)
        return 1
    except Exception as exc:  # a részletek a naplóban
        logger.error("Hiba: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
