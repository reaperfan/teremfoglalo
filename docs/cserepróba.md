# Felhős cserepróba – napló és eredmény

**Időpont:** 2026-11-28 19:47–19:51 UTC · **Futás:** `20261128194817` · **Eredmény:** sikeres

## Előkészítés

- Munkaterület: `tea-dai09967bikc73e149dg`, backend: `srv-dc5im8uc6qcc7397dnrg` (https://teremfoglalo.onrender.com)
- Forrás: `dpg-dc5ik0h7lnhs73c49vsg-a` (Free, Frankfurt, PostgreSQL 18, lejárat: 2026-12-28)
- Engedély: `maintenance_data/approval.json` erre a forrásra, csere- és törlési joggal (a futás után törölve)
- Beállítás: `MAINT_PLANNED_AT=2026-11-28T19:48:02+00:00`, `MAINT_CHECK_INTERVAL_SECONDS=60`
- Indítás: `python -m maintenance run --auto-replace`
- Megjegyzés: az első indítási kísérletet a vezérlő elutasította (`Már fut egy másik példány (zár: scheduler.lock)`), mert a `start.py` már futtatott egy ütemezőt. Ez a „ne induljon észrevétlenül második ütemező” követelmény működése; a `start.py` leállítása után indult a próba.

## Napló (`maintenance_data/logs/maintenance.log`, változtatás nélkül)

A napló időbélyegei helyi idő szerintiek (UTC+1); a vezérlő az összehasonlításokat UTC-ben végzi. A vezérlő kapcsolati címet, jelszót, API-kulcsot és tokent nem naplóz. A kivonatot ezekre a mintákra rákeresve ellenőriztük, egyik sem szerepel benne.

```
2026-11-28 20:47:17,059 INFO [maintenance] Ütemező elindult: 60 másodpercenként, automatikus csere=True
2026-11-28 20:47:17,628 INFO [maintenance] Ellenőrzés: példány=dpg-dc5ik0h7lnhs73c49vsg-a állapot=available lejárat=2026-12-28T19:22:42.539068+00:00 → csere=False (Példány rendben (állapot: available).)
2026-11-28 20:48:17,522 INFO [maintenance] Ellenőrzés: példány=dpg-dc5ik0h7lnhs73c49vsg-a állapot=available lejárat=2026-12-28T19:22:42.539068+00:00 → csere=True (Tervezett karbantartás időpontja elérkezett.)
2026-11-28 20:48:17,532 INFO [maintenance.orchestrator] Futás indul/folytatódik: 20261128194817 (Tervezett karbantartás időpontja elérkezett.)
2026-11-28 20:48:17,536 INFO [maintenance.orchestrator] == Lépés: preflight ==
2026-11-28 20:48:17,768 INFO [maintenance.orchestrator] Munkaterület: My Workspace (tea-dai09967bikc73e149dg)
2026-11-28 20:48:18,803 INFO [maintenance.orchestrator] Új példány: név=teremfoglalo-db-20261128194817 csomag=free régió=frankfurt verzió=18
2026-11-28 20:48:18,803 INFO [maintenance.orchestrator] Lépés kész: preflight
2026-11-28 20:48:18,808 INFO [maintenance.orchestrator] == Lépés: freeze_writes ==
2026-11-28 20:48:18,901 INFO [maintenance.orchestrator] Lépés kész: freeze_writes
2026-11-28 20:48:18,903 INFO [maintenance.orchestrator] == Lépés: final_backup ==
2026-11-28 20:48:20,306 INFO [maintenance.backup] Mentés kész: backup_20261128T194819Z_dpg-dc5ik0h7lnhs73c49vsg-a.json (app_state=1, maintenance_probes=0, rooms=5, bookings=8)
2026-11-28 20:48:20,307 INFO [maintenance.orchestrator] Lépés kész: final_backup
2026-11-28 20:48:20,308 INFO [maintenance.orchestrator] == Lépés: verify_local_restore ==
2026-11-28 20:48:20,339 INFO [maintenance.backup] Visszaállítás kész
2026-11-28 20:48:20,341 INFO [maintenance.orchestrator] Próbavisszaállítás: OK sorok={'app_state': 1, 'maintenance_probes': 0, 'rooms': 5, 'bookings': 8}
2026-11-28 20:48:20,341 INFO [maintenance.orchestrator] Lépés kész: verify_local_restore
2026-11-28 20:48:20,342 INFO [maintenance.orchestrator] == Lépés: delete_source ==
2026-11-28 20:48:21,132 WARNING [maintenance.orchestrator] Forráspéldány törlése elindítva: dpg-dc5ik0h7lnhs73c49vsg-a
2026-11-28 20:48:21,342 INFO [maintenance.orchestrator] Teljesült: forrás törlése
2026-11-28 20:48:21,342 INFO [maintenance.orchestrator] Lépés kész: delete_source
2026-11-28 20:48:21,343 INFO [maintenance.orchestrator] == Lépés: create_instance ==
2026-11-28 20:48:21,913 INFO [maintenance.orchestrator] Létrehozás egyeztetése: create – Új példány létrehozható.
2026-11-28 20:48:21,913 INFO [maintenance.orchestrator] Létrehozási kísérlet: teremfoglalo-db-20261128194817
2026-11-28 20:48:25,409 INFO [maintenance.orchestrator] Új példány azonosítója: dpg-dc5j00gu01pc738u9ee0-a
2026-11-28 20:48:25,409 INFO [maintenance.orchestrator] Lépés kész: create_instance
2026-11-28 20:48:25,411 INFO [maintenance.orchestrator] == Lépés: wait_available ==
2026-11-28 20:48:25,798 INFO [maintenance.orchestrator] Új példány állapota: creating
2026-11-28 20:48:36,277 INFO [maintenance.orchestrator] Új példány állapota: creating
2026-11-28 20:48:46,672 INFO [maintenance.orchestrator] Új példány állapota: creating
2026-11-28 20:48:57,074 INFO [maintenance.orchestrator] Új példány állapota: creating
2026-11-28 20:49:07,489 INFO [maintenance.orchestrator] Új példány állapota: available
2026-11-28 20:49:07,489 INFO [maintenance.orchestrator] Teljesült: új példány elérhető
2026-11-28 20:49:07,490 INFO [maintenance.orchestrator] Lépés kész: wait_available
2026-11-28 20:49:07,491 INFO [maintenance.orchestrator] == Lépés: restore_new ==
2026-11-28 20:49:09,454 INFO [maintenance.backup] Visszaállítás kész
2026-11-28 20:49:10,213 INFO [maintenance.orchestrator] Visszaállítás az új példányra: restored, ellenőrzés=OK, sorok={'app_state': 1, 'maintenance_probes': 0, 'rooms': 5, 'bookings': 8}
2026-11-28 20:49:10,213 INFO [maintenance.orchestrator] Lépés kész: restore_new
2026-11-28 20:49:10,214 INFO [maintenance.orchestrator] == Lépés: switch_backend ==
2026-11-28 20:49:10,832 INFO [maintenance.orchestrator] Backend DATABASE_URL frissítve (érték nem naplózva)
2026-11-28 20:49:11,413 INFO [maintenance.orchestrator] Telepítés elindítva: dep-dc5j0c95efls73fnhbk0
2026-11-28 20:49:11,680 INFO [maintenance.orchestrator] Telepítés állapota: build_in_progress
2026-11-28 20:49:17,071 WARNING [apscheduler.scheduler] Execution of job "scheduled_job (trigger: interval[0:01:00], next run at: 2026-11-28 19:49:17 UTC)" skipped: maximum number of running instances reached (1)
2026-11-28 20:49:21,988 INFO [maintenance.orchestrator] Telepítés állapota: build_in_progress
2026-11-28 20:49:32,275 INFO [maintenance.orchestrator] Telepítés állapota: build_in_progress
2026-11-28 20:49:42,558 INFO [maintenance.orchestrator] Telepítés állapota: build_in_progress
2026-11-28 20:49:52,866 INFO [maintenance.orchestrator] Telepítés állapota: update_in_progress
2026-11-28 20:50:03,209 INFO [maintenance.orchestrator] Telepítés állapota: update_in_progress
2026-11-28 20:50:13,592 INFO [maintenance.orchestrator] Telepítés állapota: update_in_progress
2026-11-28 20:50:17,061 WARNING [apscheduler.scheduler] Execution of job "scheduled_job (trigger: interval[0:01:00], next run at: 2026-11-28 19:50:17 UTC)" skipped: maximum number of running instances reached (1)
2026-11-28 20:50:24,025 INFO [maintenance.orchestrator] Telepítés állapota: update_in_progress
2026-11-28 20:50:34,324 INFO [maintenance.orchestrator] Telepítés állapota: update_in_progress
2026-11-28 20:50:44,634 INFO [maintenance.orchestrator] Telepítés állapota: live
2026-11-28 20:50:44,634 INFO [maintenance.orchestrator] Teljesült: backend telepítés él
2026-11-28 20:50:44,634 INFO [maintenance.orchestrator] Lépés kész: switch_backend
2026-11-28 20:50:44,635 INFO [maintenance.orchestrator] == Lépés: post_verify ==
2026-11-28 20:50:44,744 INFO [maintenance.orchestrator] Teljesült: backend válaszol
2026-11-28 20:50:44,924 INFO [maintenance.orchestrator] Az olvasó végpontok a visszaállított tartalmat adják vissza
2026-11-28 20:50:45,034 INFO [maintenance.orchestrator] Próbaírás sikeres az új adatbázisban: id=1
2026-11-28 20:50:45,034 INFO [maintenance.orchestrator] Lépés kész: post_verify
2026-11-28 20:50:45,036 INFO [maintenance.orchestrator] == Lépés: record_success ==
2026-11-28 20:50:45,036 INFO [maintenance.orchestrator] Új aktív példány rögzítve: dpg-dc5j00gu01pc738u9ee0-a
2026-11-28 20:50:45,036 INFO [maintenance.orchestrator] Lépés kész: record_success
2026-11-28 20:50:45,037 INFO [maintenance.orchestrator] == Lépés: unlock ==
2026-11-28 20:50:45,109 INFO [maintenance.orchestrator] Lépés kész: unlock
2026-11-28 20:50:45,111 INFO [maintenance.orchestrator] A csere sikeresen befejeződött.
2026-11-28 20:51:17,498 INFO [maintenance] Ellenőrzés: példány=dpg-dc5j00gu01pc738u9ee0-a állapot=available lejárat=2026-12-28T19:48:18.690247+00:00 → csere=False (Példány rendben (állapot: available).)
```

## Eredmény

| Ellenőrzés | Eredmény |
|---|---|
| Időzített aszinkron ellenőrzés indította | 19:48:17-kor `csere=True (Tervezett karbantartás időpontja elérkezett.)`; az előző, 19:47:17-es ellenőrzés még `False` |
| Előfeltételek | munkaterület, backend, forrás `available`, kvóta (nincs más ingyenes példány), engedély, mentési hely – rendben |
| Írási zár | `PUT /admin/maintenance` → bekapcsolva a mentés előtt, csak a végén oldva fel |
| Mentés | [`cserepróba_mentés.json`](cserepróba_mentés.json) – 5 terem, 8 foglalás, `app_state` (zár = igaz); forrás-id és időpont a fájlnévben |
| Próbavisszaállítás (helyi, elkülönített SQLite) | OK – tartalom, kapcsolatok, azonosítók, szabályeredmény egyezik |
| Régi példány törlése | `dpg-dc5ik0h7lnhs73c49vsg-a` törölve, csak a sikeres próbavisszaállítás után |
| Új példány | `dpg-dc5j00gu01pc738u9ee0-a` (`teremfoglalo-db-20261128194817`), ~40 s alatt `available` |
| Visszaállítás + ellenőrzés az új példányon | `restored`, ellenőrzés OK |
| Backend átállítása | `DATABASE_URL` frissítve (csak ez a kulcs), telepítés `dep-dc5j0c95efls73fnhbk0` → `live` |
| Utóellenőrzés | `/rooms`, `/bookings?include_cancelled=true` tartalma = mentés; zár még érvényes; próbaírás `id=1` |
| Siker rögzítése | `state/active.json` → új példány; `history.json` → `planned:2026-11-28T19:48:02+00:00` teljesítve |
| Ismételt csere elkerülése | a 19:51:17-es időzített ellenőrzés már az új példányt nézte: `csere=False` |
| Ütemező futás közben | két ellenőrzés kihagyva (`maximum number of running instances reached (1)`) – nincs párhuzamos csere |
| Kézi utóteszt az API-n | 5 terem, 8 foglalás visszaolvasva; új foglalás felvehető (`id=9`, nincs azonosító-ütközés) |

**Korlát:** ennél a próbánál a forrásban csak a kezdeti mintaadatok voltak, a próba előtt nem vettünk fel új rekordot. A kezdeti betöltés után felvett és módosított rekordok mentését és visszaállítását a `tests/test_backup_restore.py` ellenőrzi: egy új foglalás és egy lemondás is megmarad.
