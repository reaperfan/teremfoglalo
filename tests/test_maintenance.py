"""Egységtesztek a karbantartási döntésekhez (helyettesített szolgáltatói API-válaszokkal).

Lefedett esetek: átmeneti szolgáltatói hiba, hiányzó vagy hibás mentés, félbeszakadt
létrehozás utáni újrafuttatás, valamint a cseredöntés (kapcsolódási hiba nem ok a cserére).
Valódi felhős erőforrást egyik teszt sem érint: minden hívás ``httpx.MockTransport``-ra
vagy hamis kliensre megy.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from maintenance.backup import BackupError, load_backup
from maintenance.config import load_settings
from maintenance.decisions import (
    BACKUP_FORMAT,
    InstanceStatus,
    decide_replacement,
    reconcile_creation,
    tables_checksum,
)
from maintenance.orchestrator import ReplacementError, ReplacementOrchestrator
from maintenance.render_client import (
    ProviderError,
    RenderClient,
    TransientProviderError,
)
from maintenance.state import RunState, StateStore

UTC = timezone.utc
NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
PG = {"id": "dpg-src", "name": "db", "status": "available", "plan": "free",
      "expiresAt": "2026-12-20T00:00:00Z"}


async def _no_sleep(_: float) -> None:
    return None


def _run_client(responses: list[httpx.Response]) -> tuple[object, int]:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        response = responses[min(calls["n"], len(responses) - 1)]
        calls["n"] += 1
        return response

    async def go() -> object:
        async with RenderClient("test-key", "https://render.test/v1", max_retries=4,
                                transport=httpx.MockTransport(handler), sleep=_no_sleep) as c:
            try:
                return await c.get_postgres("dpg-src")
            except ProviderError as exc:
                return exc

    return asyncio.run(go()), calls["n"]


@pytest.mark.parametrize(
    ("responses", "expected", "calls"),
    [
        # átmeneti hiba, majd siker → újrapróbálás után eredmény
        ([httpx.Response(503), httpx.Response(200, json=PG)], "ok", 2),
        # híváskorlát (429 + Retry-After) → újrapróbálás
        ([httpx.Response(429, headers={"Retry-After": "1"}), httpx.Response(200, json=PG)], "ok", 2),
        # tartós átmeneti hiba → korlátozott számú (1 + 4) kísérlet után leáll
        ([httpx.Response(502)], TransientProviderError, 5),
        # jogosultsági hiba → nincs újrapróbálás
        ([httpx.Response(401, json={"message": "unauthorized"})], ProviderError, 1),
        # kvóta-/fizetési hiba → nincs újrapróbálás, nincs csomagváltás
        ([httpx.Response(402, json={"message": "payment required"})], ProviderError, 1),
    ],
)
def test_provider_errors_are_retried_only_when_transient(responses, expected, calls):
    result, n = _run_client(responses)
    assert n == calls
    if expected == "ok":
        assert isinstance(result, InstanceStatus) and result.status == "available"
    else:
        assert type(result) is expected


def _write_backup(path: Path, mutate=None) -> Path:
    tables = {"rooms": [{"id": 1, "name": "A", "building": "X", "capacity": 3,
                         "has_projector": False}]}
    doc = {"format": BACKUP_FORMAT, "created_at": NOW.isoformat(), "source_id": "dpg-src",
           "schema": {"rooms": []}, "tables": tables, "checksum": tables_checksum(tables),
           "rule_check": {}}
    if mutate:
        mutate(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_missing_or_corrupt_backup_is_rejected(tmp_path: Path):
    assert load_backup(_write_backup(tmp_path / "ok.json"))["source_id"] == "dpg-src"
    with pytest.raises(BackupError, match="nem található"):
        load_backup(tmp_path / "nincs.json")
    (tmp_path / "broken.json").write_text("{nem json", encoding="utf-8")
    with pytest.raises(BackupError, match="nem olvasható"):
        load_backup(tmp_path / "broken.json")
    tampered = _write_backup(tmp_path / "t.json",
                             lambda d: d["tables"]["rooms"][0].update(capacity=999))
    with pytest.raises(BackupError, match="ellenőrzőösszeg"):
        load_backup(tampered)
    incomplete = _write_backup(tmp_path / "i.json", lambda d: d.pop("tables"))
    with pytest.raises(BackupError, match="Hiányzó mező: tables"):
        load_backup(incomplete)


def _inst(id_: str, name: str) -> InstanceStatus:
    return InstanceStatus(id_, name, "available", "free", None)


@pytest.mark.parametrize(
    ("recorded", "attempted", "listed", "allow_retry", "action", "instance"),
    [
        ("dpg-new", True, (), False, "adopt", "dpg-new"),
        (None, True, (_inst("dpg-x", "db-run1"),), False, "adopt", "dpg-x"),
        (None, True, (), False, "abort", None),
        (None, True, (), True, "create", None),
        (None, True, (_inst("a", "db-run1"), _inst("b", "db-run1")), False, "abort", None),
        (None, False, (_inst("dpg-other", "db-masik"),), False, "create", None),
    ],
)
def test_reconcile_interrupted_creation(recorded, attempted, listed, allow_retry, action, instance):
    result = reconcile_creation(recorded, attempted, "db-run1", listed, allow_retry)
    assert (result.action, result.instance_id) == (action, instance)


class FakeRender:
    """Hamis Render-kliens: a létrehozás időtúllépéssel „elvész”, de a példány létrejön."""

    def __init__(self) -> None:
        self.instances: list[InstanceStatus] = []
        self.create_calls = 0

    async def list_postgres(self, owner_id: str):
        return tuple(self.instances)

    async def create_postgres(self, *, name: str, **_: object):
        self.create_calls += 1
        self.instances.append(_inst(f"dpg-{self.create_calls}", name))
        raise TransientProviderError("timeout")


def test_rerun_after_interrupted_creation_does_not_duplicate(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("MAINT_DATA_DIR", str(tmp_path))
    settings = load_settings()
    store = StateStore(settings.state_dir)
    render = FakeRender()
    orch = ReplacementOrchestrator(settings, store, render, backend=None)  # type: ignore[arg-type]
    run = RunState(run_id="run1", request_id="r", reason="teszt", source_postgres_id="dpg-src")
    run.new_postgres_name = "teremfoglalo-db-run1"

    # 1. futás: a létrehozás válasza elveszik, de az egyeztetés megtalálja a példányt
    asyncio.run(orch.step_create_instance(run))
    assert run.new_postgres_id == "dpg-1" and render.create_calls == 1
    # a létrehozási kísérlet tartósan rögzítve
    assert store.load_run().create_attempted is True

    # 2. futás (újraindítás után, a rögzített azonosítóval): nincs újabb létrehozás
    asyncio.run(orch.step_create_instance(run))
    assert render.create_calls == 1

    # 3. eset: kísérlet volt, de a példány nem található → leállás, nincs találgatás
    lost = RunState(run_id="run2", request_id="r", reason="t", source_postgres_id="dpg-src",
                    create_attempted=True, new_postgres_name="teremfoglalo-db-run2")
    with pytest.raises(ReplacementError, match="bizonytalan"):
        asyncio.run(orch.step_create_instance(lost))
    assert render.create_calls == 1


@pytest.mark.parametrize(
    ("instance", "error", "planned", "completed", "replace"),
    [
        (None, "ConnectError", None, frozenset(), False),  # kapcsolódási hiba nem ok
        (InstanceStatus("dpg", "db", "available", "free", NOW + timedelta(days=20)),
         None, None, frozenset(), False),
        (InstanceStatus("dpg", "db", "available", "free", NOW + timedelta(days=2)),
         None, None, frozenset(), True),  # közelgő lejárat
        (InstanceStatus("dpg", "db", "available", "free", None),
         None, NOW - timedelta(minutes=1), frozenset(), True),  # tervezett időpont elmúlt
        (InstanceStatus("dpg", "db", "available", "free", None),
         None, NOW - timedelta(minutes=1),
         frozenset({f"planned:{(NOW - timedelta(minutes=1)).isoformat()}"}), False),  # már teljesült
    ],
)
def test_replacement_decision(instance, error, planned, completed, replace):
    decision = decide_replacement(instance, error, NOW, 5, planned, completed)
    assert decision.replace is replace
