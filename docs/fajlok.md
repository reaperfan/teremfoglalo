# A projekt fájljai – mi mit csinál

## Áttekintés

```
backend/        FastAPI-szerver: végpontok, szabály, adatbázis
frontend/       Streamlit-felület: a backend API-ját hívja
maintenance/    karbantartó vezérlő: időzített ellenőrzés, mentés, adatbáziscsere
tests/          pytest-tesztcsomag
data/           kezdeti mintaadatok
docs/           cserepróba-napló, mentés, ez a leírás
```

Egy foglalás útja: `frontend/app.py` → `frontend/api_client.py` → `backend/main.py` →
`backend/services.py` → `backend/rules.py` (döntés) → `backend/models.py` / `database.py` (mentés)
→ vissza ugyanígy a felületre.

---

## `backend/` – a szerver

### `main.py` – a FastAPI-alkalmazás, a végpontok
- Itt van az összes URL: `/rooms`, `/bookings`, `/bookings/check`, `/stats/utilization`, `/health`, `/admin/*`.
- Minden végpont csak továbbadja a kérést a `BookingService`-nek, és a választ Pydantic-modellbe csomagolja.
- **Hibakezelők:** a szolgáltatásréteg kivételeit HTTP-kódra fordítja: nem található → 404, azonos név → 409, karbantartás alatt → 503, hibás időpont → 422, adatbázishiba → 503.
- `POST /bookings`: ha a szabály elutasít, ütközésnél **409**-et, egyéb szabálysértésnél **422**-t ad, a válaszban az okokkal és a javaslatokkal.
- `require_maintenance_token`: az `/admin/*` végpontok csak helyes `X-Maintenance-Token` fejléccel érhetők el.
- `lifespan`: induláskor létrehozza a hiányzó táblákat.

### `rules.py` – a feldolgozási szabály (funkcionális rész)
A projekt „esze”. Csak tiszta függvények: nincs adatbázis, fájl vagy hálózat, a bemenetet nem módosítják.
- `Slot`, `RoomInfo`, `BookingPolicy`, `Evaluation`: változtathatatlan (`frozen`) adatosztályok, ezekben megy az adat a függvények között.
- `overlaps`: két időintervallum átfedi-e egymást. Félig nyitott `[kezdet, vég)`, ezért a 10–11 és a 11–12 **nem** ütközik.
- `find_conflicts`: egy kérés mely aktív foglalásokkal ütközik ugyanabban a teremben.
- `validate_request`: múltbeli kezdés, túl rövid vagy hosszú foglalás, létszám kontra kapacitás. Ha a vég nem későbbi a kezdetnél: `InvalidBookingError`.
- `suggest_rooms`: ütközésnél szabad, elég nagy termeket ajánl, a legkisebb elég nagy kerül előre.
- `next_free_start`: ugyanabban a teremben a legkorábbi szabad kezdés aznap.
- `evaluate_booking`: a fentieket összerakja egyetlen döntéssé.
- `find_all_conflicts`, `utilization`: összes ütközőpár, illetve termenkénti kihasználtság. A statisztika és a mentés ellenőrzése is ezt használja.

### `services.py` – szolgáltatásréteg (objektumorientált rész)
- `BookingService`: összeköti az adatbázist és a szabályt. Az ORM-rekordokból `Slot`/`RoomInfo` értékeket csinál (`to_slot`, `to_room_info`), meghívja a `rules`-t, majd tranzakcióban ment.
  - `create_booking`: zárolja a terem sorát (`FOR UPDATE`), hogy két egyidejű kérés ne foglalhassa le ugyanazt az időt. Ha a szabály elutasít, visszagörget és `RuleViolationError`-t dob.
  - `cancel_booking`: nem töröl, csak `cancelled`-re állítja az állapotot (logikai törlés).
  - `_commit`: véglegesít; hibánál visszagörget és értelmes kivételt dob.
- `assert_writable`: minden írás előtt ellenőrzi az írási zárat. Ha karbantartás van, `MaintenanceActiveError`, ami 503-at ad.
- `MaintenanceService`: a zár be- és kikapcsolása, valamint a karbantartási próbaírás.
- Saját kivételek: `NotFoundError`, `DuplicateError`, `MaintenanceActiveError`, `RuleViolationError`.

### `models.py` – adatbázistáblák (SQLAlchemy ORM)
- `Room` (`rooms`): név, épület, kapacitás, projektor.
- `Booking` (`bookings`): terem (idegen kulcs), cím, szervező, létszám, kezdet, vég, állapot, létrehozás ideje.
- `AppState` (`app_state`): egyetlen sor, ez az **írási zár** (`maintenance` igaz/hamis). Az adatbázisban van, így újratelepítés után is él, és a mentéssel átkerül az új példányba.
- `MaintenanceProbe` (`maintenance_probes`): a csere utáni próbaírások nyilvántartása.

### `schemas.py` – Pydantic-modellek
A JSON-kérések és -válaszok formája és ellenőrzése, például `BookingCreate`, `BookingOut`, `RoomCreate` és `EvaluationOut`. A `BookingCreate` már itt elutasítja, ha a vég nem későbbi a kezdetnél.

### `database.py` – adatbázis-kapcsolat
- `make_engine`: SQLAlchemy-motor. A PostgreSQL-címet `psycopg2`-es alakra hozza.
- `SessionLocal` és `get_db`: kérésenként egy munkamenet, hibánál visszagörgetéssel, a végén mindig lezárva.
- `init_db`: a hiányzó táblák létrehozása.

### `config.py` – beállítások
Környezeti változókból (`.env`) olvas: `DATABASE_URL`, `MAINTENANCE_TOKEN`, foglalási korlátok. `normalize_database_url`: `postgres://` és `postgresql://` → `postgresql+psycopg2://`.

### `seed.py` – kezdeti adatok
`python -m backend.seed`: létrehozza a táblákat, és **csak üres** adatbázisba betölti a `data/seed.json` mintaadatait. Az időpontokat a betöltés napjához számolja.

---

## `frontend/` – a felület

### `app.py` – Streamlit-oldal
Négy fül:
- **Foglalások:** szűrés teremre és dátumra, táblázat, lemondás.
- **Új foglalás:** űrlap. Elutasításkor kiírja az okokat, az ütközéseket, a javasolt termeket és a legkorábbi szabad időt. A „csak ellenőrzés” opció nem ment.
- **Kihasználtság:** oszlopdiagram és összesítő számok.
- **Termek:** lista és új terem felvétele.

A termek listáját 60 másodpercig gyorsítótárazza (`st.cache_data`), és minden írás után üríti (`invalidate`). A backend címe a `BACKEND_URL`-ből vagy a Streamlit secrets-ből jön.

### `api_client.py` – HTTP-kliens
Az `ApiClient` osztály minden kérést időkorláttal küld. A hálózati hibát, az időtúllépést és a 4xx/5xx válaszokat `ApiError`-rá alakítja, emberi nyelvű üzenettel. A felület **csak ezen keresztül** éri el az adatokat, az adatbázist sosem.

---

## `maintenance/` – karbantartó vezérlő

Külön program: `python -m maintenance …`. Nem a backend része, a saját gépeden fut.

### `__main__.py` – belépési pont és parancsok
- `check`: egy aszinkron állapotlekérdezés.
- `run`: APScheduler-ütemező. `--auto-replace` kapcsolóval indokolt esetben cserél.
- `replace`: kézi csere, vagy egy félbeszakadt futás folytatása.
- `status`, `backup`, `restore-test`: kiírja az állapotot, illetve kézzel próbálja a mentést és a visszaállítást.

Itt állítja be a naplózást is (konzol + `maintenance_data/logs/maintenance.log`).

### `orchestrator.py` – a csere lépései (procedurális rész)
A `ReplacementOrchestrator` 12 lépést hajt végre sorban. Minden lépés után elmenti az állapotot, így megszakadás után onnan folytatja:

`preflight` → `freeze_writes` → `final_backup` → `verify_local_restore` → `delete_source` → `create_instance` → `wait_available` → `restore_new` → `switch_backend` → `post_verify` → `record_success` → `unlock`

- Hiba esetén a karbantartási mód bekapcsolva marad, és a futás `failed` állapotba kerül.
- `compare_api_with_backup`: tiszta függvény; összeveti, amit a backend visszaad, azzal, ami a mentésben van.
- `with_ssl`: külső adatbázis-kapcsolathoz `sslmode=require`-t tesz a címbe.

### `decisions.py` – döntések (funkcionális rész)
Tiszta függvények, ezért egyszerűen tesztelhetők:
- `decide_replacement`: kell-e csere (tervezett időpont vagy közelgő lejárat alapján). Kapcsolódási hiba **nem** ok a cserére, és egy már teljesített kérés sem indít újat.
- `check_approval`: van-e érvényes engedély pont erre a forráspéldányra.
- `reconcile_creation`: ha a létrehozás megszakadt, a futás egyedi neve alapján eldönti, hogy átvegye a már létrejött példányt, újat hozzon létre, vagy leálljon.
- `classify_http_status`, `backoff_delay`: melyik hiba átmeneti (ezt újrapróbálja), és mennyit várjon.
- `validate_backup_document`, `tables_checksum`: ép-e a mentés.

### `backup.py` – mentés és visszaállítás
- `create_backup`: minden táblát JSON-ba ír a sémával, adattípusokkal, SHA-256 ellenőrzőösszeggel és a szabály referenciaeredményével.
- `load_backup`: beolvassa és ellenőrzi a mentést. Hiányzó vagy sérült fájlnál `BackupError`.
- `restore_backup`: üres adatbázisba tölti vissza, majd beállítja az azonosító-számlálókat. Ha a cél már tartalmazza ugyanezt, nem duplikál.
- `verify_restore`: összeveti a sémát, minden sort, az idegen kulcsokat, az azonosító-számlálót és a szabály eredményét.

### `render_client.py` – Render API (aszinkron)
A `RenderClient` `httpx.AsyncClient`-tel hív. Lekéri és létrehozza az adatbázist, törli, lekéri a kapcsolati adatait, beállítja a környezeti változót, és telepítést indít. Átmeneti hibánál (429, 5xx, időtúllépés) korlátozottan újrapróbálkozik; jogosultsági vagy kvótahibánál azonnal leáll.

### `backend_client.py` – a saját backend hívása
A `BackendClient` tokennel hívja a backend `/admin/*` végpontjait (zár, próbaírás), és visszaolvassa a termeket és a foglalásokat az utóellenőrzéshez.

### `state.py` – tartós állapot és zár
- `StateStore`: `run_state.json` (a folyamatban lévő futás), `active.json` (az aktív példány), `history.json` (a teljesített kérések). Mindent atomikusan ír, ezért megszakadáskor sem sérül.
- `ProcessLock`: operációs rendszer szintű fájlzár, hogy egyszerre csak egy ütemező és egy csere fusson.

### `config.py` – a vezérlő beállításai
Az összes `RENDER_*` és `MAINT_*` környezeti változó beolvasása.

---

## `tests/` – tesztek

| Fájl | Mit tesztel |
|---|---|
| `conftest.py` | Közös előkészítés. Minden teszt friss, ideiglenes adatbázist kap; a CI-ben PostgreSQL-t. A valódi adatbázist sosem éri el. |
| `test_rules.py` | A foglalási szabály: normál esetek, határesetek (érintkező időpont, kapacitás, min/max hossz), hibás bemenet, javaslatok, statisztika. |
| `test_maintenance.py` | Karbantartási döntések szimulált Render-válaszokkal: átmeneti hiba, kvótahiba, hibás mentés, félbeszakadt létrehozás, csere vagy nem csere. |
| `test_backup_restore.py` | Mentés → visszaállítás üres adatbázisba → ellenőrzés. Nincs duplikálás, nincs azonosító-ütközés, a módosított rekord is megmarad. |
| `test_api.py` | Integrációs teszt: valódi API-hívások `TestClient`-tel a tesztadatbázison. Ellenőrzi a státuszkódokat, a válaszokat, az adatbázis állapotát és az írási zárat. |

---

## Gyökérkönyvtár

| Fájl | Szerepe |
|---|---|
| `start.py` | A teljes rendszer indítása egy paranccsal: backend, frontend, ellenőrző ütemező. Ctrl+C-re mindent leállít. Ha nem a venv Pythonjával indítod, átvált rá. |
| `requirements.txt` | Minden függőség pontos verzióval rögzítve. |
| `.python-version` | Python-verzió (3.14), a Render és a CI ebből dolgozik. |
| `.env.example` | Minta a beállításokhoz, ártalmatlan értékekkel. A valódi `.env` nincs a Gitben. |
| `.gitignore` | Kizárja a Gitből a `venv/`-et, a `.env`-et, a titkokat, a helyi adatbázisokat és a `maintenance_data/`-t. |
| `render.yaml` | A Render webszolgáltatás leírása (build- és indítóparancs). |
| `maintenance_approval.example.json` | Minta a cseréhez szükséges engedélyfájlhoz. |
| `.streamlit/secrets.toml.example` | Minta a Streamlit Cloud `BACKEND_URL` beállításához. |
| `.github/workflows/tests.yml` | GitHub Actions: minden push és pull request után PostgreSQL 18-cal lefuttatja a teszteket. |
| `data/seed.json` | Fiktív kezdeti adatok: 5 terem, 8 foglalás. |
| `docs/cserepróba.md` | Az éles felhős csere naplója és eredménytáblázata. |
| `docs/cserepróba_mentés.json` | A csere során készült mentés (csak fiktív adat). |
| `README.md` | A fő dokumentáció. |

A `maintenance_data/` mappa csak helyben létezik (nincs a Gitben). Itt vannak a mentések, a napló, a futási állapot és az engedélyfájl.
