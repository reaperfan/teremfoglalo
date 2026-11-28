"""A karbantartás tiszta döntési függvényei (mellékhatás nélkül, egységtesztelhetők)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

BACKUP_FORMAT = "teremfoglalo-backup/1"

TRANSIENT_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class InstanceStatus:
    """Egy adatbázispéldány szolgáltatói állapota."""

    id: str
    name: str
    status: str
    plan: str
    expires_at: datetime | None


@dataclass(frozen=True)
class Decision:
    """Az időzített ellenőrzés döntése."""

    replace: bool
    reason: str
    request_id: str | None = None


@dataclass(frozen=True)
class ReconcileResult:
    """A bizonytalan létrehozás egyeztetésének eredménye."""

    action: str  # "adopt" | "create" | "abort"
    instance_id: str | None
    message: str


def to_utc(value: datetime) -> datetime:
    """Egységes időzóna (UTC) az összehasonlításokhoz."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def parse_time(value: str | None) -> datetime | None:
    """ISO időpont (a szolgáltató ``Z`` végződését is elfogadja) → UTC datetime."""
    if not value:
        return None
    return to_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def classify_http_status(status_code: int) -> str:
    """HTTP-státusz besorolása: ``ok`` / ``transient`` / ``not_found`` / ``fatal``.

    Jogosultsági (401, 403) és kvóta-/fizetési (402) hiba végleges: nem próbálkozunk
    újra, és semmiképp sem váltunk automatikusan fizetős csomagra.
    """
    if status_code < 400:
        return "ok"
    if status_code in TRANSIENT_STATUS:
        return "transient"
    if status_code == 404:
        return "not_found"
    return "fatal"


def backoff_delay(attempt: int, base: float = 1.0, cap: float = 30.0,
                  retry_after: float | None = None) -> float:
    """Exponenciális várakozás (``Retry-After`` fejléc elsőbbséget élvez)."""
    if retry_after is not None:
        return min(max(retry_after, 0.0), cap)
    return min(base * (2 ** attempt), cap)


def decide_replacement(
    instance: InstanceStatus | None,
    check_error: str | None,
    now: datetime,
    expiry_threshold_days: int,
    planned_at: datetime | None,
    completed_requests: frozenset[str],
) -> Decision:
    """Szükséges-e példánycsere?

    Csak tervezett karbantartás vagy közelgő lejárat indokol cserét. Kapcsolódási
    hiba (``check_error``) vagy ismeretlen állapot NEM ok a cserére, és a már
    teljesített kérés (``completed_requests``) sem indít újabb cserét.
    """
    if check_error is not None or instance is None:
        return Decision(False, f"Állapot nem ismert ({check_error or 'nincs adat'}) – nincs csere.")
    now_utc = to_utc(now)
    if planned_at is not None and now_utc >= to_utc(planned_at):
        request_id = f"planned:{to_utc(planned_at).isoformat()}"
        if request_id not in completed_requests:
            return Decision(True, "Tervezett karbantartás időpontja elérkezett.", request_id)
    if instance.expires_at is not None:
        remaining = to_utc(instance.expires_at) - now_utc
        if remaining <= timedelta(days=expiry_threshold_days):
            request_id = f"expiry:{instance.id}:{to_utc(instance.expires_at).isoformat()}"
            if request_id not in completed_requests:
                return Decision(
                    True, f"A példány lejárata közel ({remaining.days} nap).", request_id
                )
    return Decision(False, f"Példány rendben (állapot: {instance.status}).")


def check_approval(approval: dict[str, Any] | None, source_id: str, now: datetime,
                   need_delete: bool) -> tuple[bool, str]:
    """Az előzetes, konkrét erőforrásra szóló engedély ellenőrzése."""
    if not approval:
        return False, "Nincs engedélyfájl."
    if approval.get("source_postgres_id") != source_id:
        return False, "Az engedély nem erre a forráspéldányra szól."
    if approval.get("allow_replace") is not True:
        return False, "Az engedély nem tartalmaz cserejogot."
    if need_delete and approval.get("allow_delete_source") is not True:
        return False, "A forrás törlésére nincs engedély."
    valid_until = parse_time(approval.get("valid_until"))
    if valid_until is None or to_utc(now) > valid_until:
        return False, "Az engedély lejárt vagy nincs érvényességi ideje."
    return True, "Engedély rendben."


def reconcile_creation(
    recorded_id: str | None,
    create_attempted: bool,
    expected_name: str,
    listed: tuple[InstanceStatus, ...],
    allow_retry_create: bool = False,
) -> ReconcileResult:
    """Félbeszakadt létrehozás utáni egyeztetés a tartós futási állapot alapján.

    * ha az azonosító már rögzítve van → azt használjuk;
    * ha a futás egyedi nevével pontosan egy példány létezik → átvesszük;
    * ha több van → leállás (nem találgatunk);
    * ha nincs, de korábban volt létrehozási kísérlet → leállás, kivéve kifejezett
      ``allow_retry_create`` engedélynél;
    * egyébként létrehozható.
    """
    if recorded_id:
        return ReconcileResult("adopt", recorded_id, "A létrehozott példány azonosítója rögzítve van.")
    matches = tuple(i for i in listed if i.name == expected_name)
    if len(matches) == 1:
        return ReconcileResult("adopt", matches[0].id, "A korábbi kísérlet példánya megtalálva.")
    if len(matches) > 1:
        return ReconcileResult("abort", None, f"{len(matches)} példány viseli a futás nevét – kézi döntés kell.")
    if create_attempted and not allow_retry_create:
        return ReconcileResult(
            "abort", None,
            "Korábbi létrehozási kísérlet eredménye bizonytalan, és nem található példány. "
            "Ellenőrizze a Render felületén, majd futtassa újra --retry-create kapcsolóval.",
        )
    return ReconcileResult("create", None, "Új példány létrehozható.")


def tables_checksum(tables: dict[str, list[dict[str, Any]]]) -> str:
    """A mentett táblák kanonikus JSON-alakjának SHA-256 ellenőrzőösszege."""
    canonical = json.dumps(tables, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_backup_document(doc: Any) -> tuple[str, ...]:
    """Mentésdokumentum szerkezeti és integritási hibái (üres = rendben)."""
    if not isinstance(doc, dict):
        return ("A mentés nem JSON-objektum.",)
    required = ("format", "created_at", "source_id", "schema", "tables", "checksum", "rule_check")
    missing = tuple(f"Hiányzó mező: {key}" for key in required if key not in doc)
    if missing:
        return missing
    errors: list[str] = []
    if doc["format"] != BACKUP_FORMAT:
        errors.append(f"Ismeretlen formátum: {doc['format']}")
    if not isinstance(doc["tables"], dict):
        errors.append("A 'tables' mező nem objektum.")
    elif tables_checksum(doc["tables"]) != doc["checksum"]:
        errors.append("Az ellenőrzőösszeg nem egyezik – a mentés sérült.")
    if not set(doc.get("tables", {})) <= set(doc.get("schema", {})):
        errors.append("A mentett táblák nem szerepelnek a sémában.")
    return tuple(errors)


def instance_name(prefix: str, run_id: str) -> str:
    """Futásonként egyedi, visszakereshető példánynév."""
    return f"{prefix}-{run_id}"
