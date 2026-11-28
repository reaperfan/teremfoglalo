# Teremfoglaló rendszer – Python-beadandó

Multi paradigmás programozási nyelvek gyakorlat, 2026/2027. I. félév.

| Elérés | Cím |
|---|---|
| GitHub-tároló | https://github.com/reaperfan/teremfoglalo |
| Streamlit-felület | https://teremfoglalo-svprreqgknusfnbimkicew.streamlit.app/ |
| Render-backend (API-dokumentáció: `/docs`) | https://teremfoglalo.onrender.com (dokumentáció: https://teremfoglalo.onrender.com/docs) |

> Ingyenes Render-csomag: inaktivitás után a backend leáll, az első kérés ~1 percig tarthat.

---

## 1. Az alkalmazás

**Cél:** egyetemi termek foglalásának kezelése úgy, hogy a rendszer kiszűrje az ütköző és
szabálytalan foglalásokat, és elutasításkor használható alternatívát ajánljon.

**Fő funkciók**
- termek listázása, felvétele;
- foglalások szűrése teremre és időablakra, új foglalás, lemondás (logikai törlés);
- előzetes ellenőrzés mentés nélkül (`POST /bookings/check`);
- kihasználtsági statisztika termenként, oszlopdiagrammal;
- karbantartási mód (írási zár) és automatizált adatbázis-példánycsere.

### 1.1. Feldolgozási szabály – foglalás elbírálása (`backend/rules.py`)

| | |
|---|---|
| **Bemenet** | kért foglalás (terem, `[kezdet, vég)`, létszám), a terem kapacitása, a meglévő foglalások, az összes terem, szabályparaméterek (`BookingPolicy`), referencia-időpont |
| **Feltételek** | 1) `vég > kezdet`, különben hibás bemenet (`InvalidBookingError` → HTTP 422); 2) a kezdet nem a referencia-időpont előtti; 3) időtartam `MIN_BOOKING_MINUTES` (15 perc) és `MAX_BOOKING_HOURS` (8 óra) között, **zárt** határokkal; 4) `1 ≤ létszám ≤ kapacitás`; 5) nincs átfedés ugyanazon terem **aktív** foglalásával: `a.kezdet < b.vég és b.kezdet < a.vég` |
| **Eredmény** | `Evaluation`: elfogadva/elutasítva, okok, ütköző foglalások; ütközésnél **javaslat**: (a) ugyanarra az időre szabad, elég nagy termek „legjobb illeszkedés” szerint (legkisebb elég nagy elöl), (b) ugyanabban a teremben a legkorábbi szabad kezdés aznap |
| **Korlátok** | minden időpont UTC; az érintkező intervallumok (10–11 és 11–12) nem ütköznek; a lemondott foglalás nem blokkol; nyitvatartást, ismétlődő foglalást, jogosultságot nem kezel; a „legkorábbi szabad kezdés” csak a meglévő foglalások végpontjait vizsgálja jelöltként (ez elég, mert szabad sáv csak foglalás végén nyílhat) |

**Miért így?** A félig nyitott intervallum a természetes modell egymást követő órákra (az egyik
óra vége a következő kezdete). A legjobb illeszkedés a nagy termeket a nagy csoportoknak tartja meg.

**Várt eredmények a saját tesztadatokon** (`tests/test_rules.py`, 2026-12-01, A-101 foglalt 10–11 és 13–14):

| Kérés | Várt | Indok |
|---|---|---|
| A-101 08–09, 10 fő | elfogad | szabad |
| A-101 10:30–11:30 | elutasít, ütközik: #1, javaslat: A-102, legkorábban 11:00 | átfedés; A-102 (12 fő) a legkisebb elég nagy szabad terem |
| A-101 11–13 | elfogad | érintkező határ |
| A-102 (12 fő) 12 / 13 fő | elfogad / elutasít | kapacitáshatár |
| 15 perc / 14 perc; 8 óra / 8 óra 1 perc | elfogad / elutasít | hosszhatárok |
| vég < kezdet | `InvalidBookingError` | hibás bemenet |

A szabály a rendszer része: a `POST /bookings` és `POST /bookings/check` hívja, és a
karbantartó a visszaállítás ellenőrzésekor ugyanazon szabály eredményét hasonlítja össze.

### 1.2. Komponensek és adatút

```
Streamlit (frontend/app.py) ──HTTP, időkorlát──▶ FastAPI (backend/main.py)
   api_client.ApiClient                              │ Pydantic-validáció (schemas.py)
                                                     ▼
                                       BookingService (services.py)  ──▶ rules.py (tiszta függvények)
                                                     │ SQLAlchemy Session, commit/rollback
                                                     ▼
                                         PostgreSQL (Render) / SQLite (helyben)

Karbantartó (python -m maintenance) ──async httpx──▶ Render API + backend /admin/*
                                    └─ mentés/visszaállítás közvetlenül SQLAlchemy-vel
```

**Követhető adatút (új foglalás):** „Új foglalás” űrlap → `ApiClient.create_booking` →
`POST /bookings` → `BookingService.create_booking` (zár a terem sorára, `rules.evaluate_booking`)
→ `INSERT` + `commit` → `BookingOut` JSON → a felület sikerüzenetet, vagy 409-nél az ütközéseket és
javaslatokat jeleníti meg. A frontend sosem éri el közvetlenül az adatbázist.

**Fájlonkénti leírás:** [`docs/fajlok.md`](docs/fajlok.md) – melyik fájl mit csinál.

**Adatforrás:** saját adatfelvitel a felületen/API-n; a kezdőadatok fiktívek (`data/seed.json`,
a betöltés napjához relatív időpontokkal). Valós személyes adat nincs.

### 1.3. Paradigmák a kódban

| Paradigma | Hol | Miért ott |
|---|---|---|
| **Funkcionális** | `backend/rules.py`: `overlaps`, `find_conflicts`, `find_all_conflicts`, `validate_request`, `suggest_rooms`, `next_free_start`, `evaluate_booking`, `utilization`; `maintenance/decisions.py`: `decide_replacement`, `reconcile_creation`, `classify_http_status`, `check_approval`, `validate_backup_document`; `orchestrator.compare_api_with_backup` | változtathatatlan (`frozen`) bemenetek, tuple kimenetek, nincs I/O → determinisztikus, adatbázis nélkül tesztelhető; ugyanaz a függvény ad eredményt az API-nak és a visszaállítás-ellenőrzésnek |
| **Objektumorientált** | `BookingService`, `MaintenanceService` (`backend/services.py`), `ReplacementOrchestrator`, `RenderClient`, `BackendClient`, `StateStore`, `ProcessLock`, `ApiClient` | állapotot (munkamenet, HTTP-kliens, beállítás) zárnak egységbe, a felelősségek elkülönülnek, tesztben helyettesíthetők (pl. `FakeRender`) |
| **Procedurális** | `ReplacementOrchestrator.run` + `step_*` metódusok (12 lépés fix sorrendben), `backup.create_backup` / `restore_backup` / `verify_restore`, `backend/seed.py` | a csere egy szigorúan sorrendi munkafolyamat, ahol minden lépés után állapotmentés kell |

---

## 2. Használat

### 2.1. Követelmények, telepítés

- Python **3.14** (`.python-version`; a függőségek `requirements.txt`-ben rögzítve).
- Helyben SQLite (külön telepítés nem kell). A felhőben PostgreSQL 18 (Render), illesztő: `psycopg2-binary` (pip telepíti).
- Külső mentési eszköz nem kell: a mentés Pythonból, SQLAlchemy-vel készül.
- Támogatott környezet: Windows 11 / PowerShell (a CI Ubuntu alatt fut).

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env     # majd szerkeszd
python -m backend.seed          # séma + kezdőadatok (csak üres adatbázisba tölt)
```

### 2.2. Indítás és leállítás

Teljes rendszer egy paranccsal (backend + frontend + időzített állapotellenőrzés):

```powershell
python start.py
```

Leállítás: **Ctrl+C** a terminálban – mindhárom folyamat leáll. A `start.py` a karbantartót
csak ellenőrző módban indítja; cserét/törlést nem engedélyez.

Külön-külön (külön terminálokban):

```powershell
uvicorn backend.main:app --reload
streamlit run frontend/app.py
python -m maintenance run
```

### 2.3. Beállítások

Minden környezetfüggő érték környezeti változó (`.env.example` mintával). A `.env`,
a `.streamlit/secrets.toml` és a `venv/` nincs a Gitben. Titok nem kerül naplóba: a
kapcsolati címeket és kulcsokat a kód sosem naplózza.

### 2.4. API-végpontok

| Metódus | Útvonal | Leírás |
|---|---|---|
| GET | `/rooms` | termek (`min_capacity` szűrő) |
| GET | `/rooms/{id}` | egy terem (404, ha nincs) |
| POST | `/rooms` | új terem (409 azonos névnél) |
| GET | `/bookings` | foglalások (`room_id`, `date_from`, `date_to`, `include_cancelled`) |
| GET | `/bookings/{id}` | egy foglalás |
| POST | `/bookings` | új foglalás – 201 / 409 ütközés + javaslat / 422 szabálysértés |
| POST | `/bookings/check` | a szabály futtatása mentés nélkül |
| DELETE | `/bookings/{id}` | lemondás (logikai törlés) |
| GET | `/stats/utilization` | termenkénti kihasználtság időablakra |
| GET | `/health` | életjel (infrastruktúra) |
| GET/PUT | `/admin/maintenance` | írási zár – `X-Maintenance-Token` szükséges |
| POST | `/admin/probe` | ellenőrzött próbaírás – token szükséges |

Karbantartás alatt minden alkalmazási írás **503**-at ad (a felületen hibaüzenet jelenik meg).

### 2.5. Felhős telepítés

1. **Render PostgreSQL** (első példány kézzel): Free, Frankfurt, PostgreSQL 18. Az azonosító (`dpg-…`) a `RENDER_POSTGRES_ID`.
2. **Render Web Service** a tárolóból (`render.yaml` Blueprint vagy kézzel):
   build: `pip install -r requirements.txt`, start: `python -m backend.seed && uvicorn backend.main:app --host 0.0.0.0 --port $PORT`;
   környezeti változók: `DATABASE_URL` = az adatbázis **Internal** címe, `MAINTENANCE_TOKEN` = hosszú véletlen érték.
3. **Streamlit Community Cloud:** main file `frontend/app.py`, Python 3.14 (vagy a legújabb elérhető), Secrets: `BACKEND_URL = "https://….onrender.com"`.

**Adatmegőrzés:** az adatok a különálló PostgreSQL-példányban vannak, a backend újraindítása/újratelepítése nem érinti őket; a `seed` csak üres adatbázisba tölt.
**Korlátok:** a Render ingyenes webszolgáltatás fájlrendszere nem tartós és inaktivitáskor leáll; az ingyenes PostgreSQL 30 nap után lejár, munkaterületenként egy aktív ingyenes példány lehet – ezt kezeli a karbantartó.

---

## 3. Karbantartás (`maintenance/`)

### 3.1. Működés

| Parancs | Hatás |
|---|---|
| `python -m maintenance check` | egyszeri **aszinkron** állapotlekérdezés (`httpx.AsyncClient` → `GET /v1/postgres/{id}`), lejárat kiírása |
| `python -m maintenance run` | időzített ellenőrzés (**APScheduler** `AsyncIOScheduler`, `MAINT_CHECK_INTERVAL_SECONDS`); indokolt cserénél csak figyelmeztet |
| `python -m maintenance run --auto-replace` | … indokolt csere + érvényes engedély esetén automatikusan cserél |
| `python -m maintenance replace` | kézi csere, illetve **félbeszakadt futás folytatása** |
| `python -m maintenance replace --retry-create` | bizonytalan létrehozás utáni folytatás, miután a Render felületén ellenőrizted, hogy nincs példány |
| `python -m maintenance status` | aktív példány, folyamatban lévő futás, teljesített kérések |
| `python -m maintenance backup` / `restore-test` | ugyanazok a mentő/visszaállító műveletek kézi próbához |

A `start.py` is indít egy (csak ellenőrző) ütemezőt. Mivel egyszerre csak egy ütemező futhat (`scheduler.lock`), a `run --auto-replace` előtt a `start.py`-t le kell állítani. Csere után az aktív példány azonosítója a `maintenance_data/state/active.json`-ba kerül, ez felülírja a `.env` `RENDER_POSTGRES_ID` értékét.

**Csere oka** (`decisions.decide_replacement`): elérkezett tervezett időpont (`MAINT_PLANNED_AT`) vagy
`MAINT_EXPIRY_THRESHOLD_DAYS`-on belüli lejárat (`expiresAt`), UTC-ben összehasonlítva. Kapcsolódási hiba
vagy üres tábla **nem** ok. A teljesített kérés azonosítója a `history.json`-ba kerül, így nem indít újabb cserét.

**Engedélyezés:** `maintenance_data/approval.json` (minta: `maintenance_approval.example.json`) –
konkrét forrás-azonosítóra, csere- és törlési joggal, lejárati idővel. Enélkül a csere nem indul,
és a forrás törlése előtt újra ellenőrződik.

### 3.2. Cserefolyamat (Render Free: egy aktív példány → „mentés, próbavisszaállítás, törlés, létrehozás” útvonal)

1. `preflight` – munkaterület, backend szolgáltatás, forrás állapota, engedély, kvóta (nincs más ingyenes példány), mentési hely írhatósága; csomag/régió/verzió kifejezetten megadva.
2. `freeze_writes` – `PUT /admin/maintenance` → az `app_state` sor kizárólagos zárolása **megvárja a folyamatban lévő írásokat** (azok `FOR SHARE` zárat tartanak). A zár az adatbázisban van, ezért újratelepítés alatt is érvényes, és a mentéssel az új példányba is átkerül.
3. `final_backup` – mentés a forrásból (külső cím, SSL).
4. `verify_local_restore` – visszaállítás elkülönített (helyi) adatbázisba + teljes ellenőrzés.
5. `delete_source` – csak sikeres ellenőrzés és a konkrét forrásra adott törlési engedély után; a törlés befejezését kivárja.
6. `create_instance` – `POST /v1/postgres`, futásonként egyedi névvel; az azonosító rögzítése.
7. `wait_available` – időkorlátos állapotlekérdezés.
8. `restore_new` – visszaállítás + ellenőrzés az új példányon.
9. `switch_backend` – `PUT /v1/services/{id}/env-vars/DATABASE_URL` (csak ez a kulcs változik), új telepítés, `live` állapot kivárása.
10. `post_verify` – `GET /rooms`, `GET /bookings?include_cancelled=true` tartalma = mentés; a zár még él; `POST /admin/probe` próbaírás.
11. `record_success` – új aktív példány a `state/active.json`-ba.
12. `unlock` – írási zár feloldása.

### 3.3. Mentés

- **Formátum:** JSON (`teremfoglalo-backup/1`): séma oszlopnevekkel és **típusokkal**, minden tábla minden sora (UTC ISO időpontok), SHA-256 ellenőrzőösszeg, forrásazonosító, készítési idő, a szabály referenciaeredménye (ütközőpárok + kihasználtság rögzített 90 napos ablakra).
- **Hely:** `maintenance_data/backups/backup_<UTC idő>_<forrás-id>.json` – helyi gépen, a forrástól és a backendtől függetlenül.
- **Visszaállítás ellenőrzése** (`backup.verify_restore`): séma/típusok, soronkénti tartalom, idegen kulcsok, azonosító-szekvencia ≥ max id (nincs id-ütközés új rekordnál), a foglalási szabály azonos eredménye. A rekordszám egyezése önmagában nem elég.

### 3.4. Hibák és folytatás

- **Független végrehajtás:** a futási állapot (`maintenance_data/state/run_state.json`) minden lépés után atomikusan mentődik; az OS-szintű fájlzár (`replace.lock`, `scheduler.lock`) miatt egyszerre egy csere és egy ütemező futhat.
- **Újrapróbálkozás:** 408/425/429/5xx és hálózati hiba → legfeljebb `MAINT_MAX_RETRIES`, exponenciális várakozással (`Retry-After` figyelembevételével). 401/402/403 → azonnali leállás, nincs csomagváltás.
- **Bizonytalan létrehozás:** a létrehozás előtt `create_attempted` rögzül; időtúllépésnél a futás egyedi nevével keres; pontosan egy találat → átveszi, több → leáll, nulla → leáll (`--retry-create` csak kézi ellenőrzés után).
- **Sikertelen átállás:** a karbantartási mód érvényben marad, a mentés és az állapot megmarad; a hiba okának javítása után `python -m maintenance replace` a megszakadt lépéstől folytat. Újrafuttatás nem duplikál (`restore_backup` → `already_restored`), tisztítás csak a futás saját, nyilvántartott célpéldányán.
- **Erőforrásvédelem:** csak a kijelölt forrás és a futásban létrehozott példány kerül kezelésre; az `/admin/*` végpontok tokennel védettek.
- Ha a forrás már elérhetetlen, a normál csere nem indul (`preflight` leáll).

### 3.5. A felhős cserepróba eredménye

Sikeres felhős cserepróba 2026-11-28-án: `dpg-dc5ik0h7lnhs73c49vsg-a` → `dpg-dc5j00gu01pc738u9ee0-a`, az időzített ellenőrzés indította, kb. 2,5 perc alatt lefutott. Napló és ellenőrzési táblázat: [`docs/cserepróba.md`](docs/cserepróba.md), a mentés: [`docs/cserepróba_mentés.json`](docs/cserepróba_mentés.json).

**Korlát:** a próba idején a forrásban csak a kezdeti mintaadatok voltak. A kezdeti betöltés után felvett és módosított rekordok mentését a `tests/test_backup_restore.py` igazolja.

---

## 4. Ellenőrzések

```powershell
python -m pytest
```

| Teszt | Mit ellenőriz |
|---|---|
| `tests/test_rules.py::test_evaluate_booking_cases` (paraméterezett) | szabály: normál, határesetek (érintkező intervallum, kapacitás, min/max hossz) |
| `tests/test_rules.py::test_invalid_input_and_suggestions` | hibás bemenet, múltbeli kezdés, javaslatok, bemenet változatlansága |
| `tests/test_rules.py::test_conflict_pairs_and_utilization` | ütközőpárok, kihasználtság, hibás időablak |
| `tests/test_maintenance.py::test_provider_errors_are_retried_only_when_transient` (param.) | átmeneti szolgáltatói hiba, 429, kvóta/jogosultság (helyettesített API-válaszok) |
| `tests/test_maintenance.py::test_missing_or_corrupt_backup_is_rejected` | hiányzó, sérült, módosított, hiányos mentés |
| `tests/test_maintenance.py::test_reconcile_interrupted_creation` (param.) + `test_rerun_after_interrupted_creation_does_not_duplicate` | félbeszakadt létrehozás utáni újrafuttatás |
| `tests/test_maintenance.py::test_replacement_decision` (param.) | kapcsolódási hiba nem ok, lejárat, tervezett időpont, már teljesített kérés |
| `tests/test_backup_restore.py` | mentés → visszaállítás üres DB-be → ellenőrzés, nincs duplikálás, nincs id-ütközés |
| `tests/test_api.py` (integrációs) | `TestClient` → valódi API + SQLAlchemy → tesztadatbázis; státuszkódok, válasz, DB-állapot, 409/422/404, írási zár |

A tesztek nem használnak élő külső szolgáltatást és a telepített adatbázist: helyben ideiglenes
SQLite, a CI-ben `postgres:18` szolgáltatás (`TEST_DATABASE_URL`).

**CI:** `.github/workflows/tests.yml` – push és pull_request esetén telepíti a rögzített függőségeket, és `python -m pytest`-et futtat.

### 4.1. Hibafeltárási eset (CI piros → zöld)

A próba a `ci-hibaproba` ágon futott. A Render csak a `main` ágat telepíti, így a hibás változat nem került a felhőbe.

| | |
|---|---|
| Hibás futás | [run 46181590687](https://github.com/reaperfan/teremfoglalo/actions/runs/46181590687) (commit `e891174`) – 2 failed, 31 passed |
| Javított futás | [run 46181697277](https://github.com/reaperfan/teremfoglalo/actions/runs/46181697277) (commit `4aeb367`) – 33 passed |
| Tünet | `test_evaluate_booking_cases[1-start2-end2-10-True-conflict_ids2]` (A-101, 11:00–13:00) elbukott: `assert False is True` – a 10:00–11:00 foglalással érintkező kérést ütközőnek jelölte. `test_invalid_input_and_suggestions` is elbukott: a legkorábbi szabad kezdés `None` lett 11:00 helyett. |
| Ok | szándékosan `<=` került `<` helyett a `rules.overlaps`-ba, ezzel az intervallum zárt lett, így a közös végpont is átfedésnek számított |
| Javítás | visszaállítás félig nyitott intervallumra (`<`) |
| Ellenőrzés | ugyanaz a tesztcsomag zölden fut, a teszt nincs kihagyva |

---

## 5. Tervezési döntések

1. **Írási zár az adatbázisban, sorzárral.** *Probléma:* a mentés előtt meg kell állítani az írásokat, és a tiltásnak újratelepítés alatt is élnie kell. *Alternatíva:* környezeti változó (`MAINTENANCE_MODE`) – ehhez újratelepítés kell, és a futó írásokat nem várja meg; vagy a gomb elrejtése a felületen – nem védelem. *Választás:* `app_state` sor; minden írás `FOR SHARE` zárat vesz rá, a bekapcsolás `FOR UPDATE`-tel vár. *Indok:* a zár a mentéssel átkerül az új példányba, így az átállás alatt is érvényes; a próbaírás külön, hitelesített végponton megy. *Korlát:* SQLite-on nincs sorzár (csak helyi fejlesztés).
2. **Logikai törlés (lemondás) fizikai törlés helyett.** *Alternatíva:* `DELETE` sor. *Választás:* `status = "cancelled"`. *Indok:* megmarad a foglalási történet és az azonosítók, a statisztika és a visszaállítás-ellenőrzés reprodukálható; a szabály a lemondottat figyelmen kívül hagyja. *Korlát:* a tábla nő, archiválás nincs.
3. **JSON-mentés SQLAlchemy-vel `pg_dump` helyett.** *Alternatíva:* `pg_dump`/`pg_restore` – pontosabb, de verziófüggő külső eszköz, és a helyi próbavisszaállításhoz is PostgreSQL kell. *Választás:* saját JSON-formátum sémával, típusokkal, ellenőrzőösszeggel és szabály-referenciaeredménnyel. *Indok:* nincs külső függőség, ugyanaz a művelet működik helyi SQLite és felhős PostgreSQL célra, és tartalmilag ellenőrizhető. *Korlát:* nagy adatmennyiségre lassú; nézeteket, triggereket nem ment (nincs ilyen).

---

## 6. Források és AI-használat

- **AI-eszköz:** Claude (Anthropic), a Claude Code asztali alkalmazásban.
- **Mire használtam:**
  - a feladatleírás feldolgozása és a téma, a feldolgozási szabály, valamint a csereútvonal megtervezése;
  - a kód nagy részének megírása (backend, felület, karbantartó vezérlő), a tesztek és a dokumentáció vázlata;
  - hibakeresés: az első CI-futás azért bukott el, mert az SQLAlchemy 2.1 a `postgresql://` címhez a nem telepített `psycopg` (v3) illesztőt választotta. A javítás: a címek `postgresql+psycopg2://` alakra normalizálása (`backend/config.py`). Ugyanez a hiba a Render-telepítést is elrontotta volna;
  - a `start.py` javítása: Windows alatt a `python3` parancs nem a venv Pythonját indította, ezért a szkript most átvált a projekt `venv`-jére;
  - a CI piros–zöld próba lebonyolítása (4.1);
  - a `.env` összeállítása és a felhős cserepróba futtatása, figyelése és dokumentálása (3.5). Ennek során derült ki, hogy a Render PostgreSQL 18-at ad, ezért az új példány verziója és a CI is 18-ra állt át.
- **Hogyan ellenőriztem:**
  - a teljes tesztcsomag lefutott helyben (SQLite) és a CI-ben (PostgreSQL 18);
  - a backend végpontjait kézzel kipróbáltam, ütköző foglalásra 409 és javaslat jön;
  - a Streamlit-felület helyben és a felhőben is működik: foglalások listája, kihasználtsági diagram;
  - a mentés–visszaállítás parancssoros próbája SQLite-on lefutott;
  - a telepített backend `/health`, `/rooms` és `/stats/utilization` végpontja is válaszol;
  - a cserepróba után a backend az új példányból adja vissza az 5 termet és 8 foglalást, és új foglalás is felvehető (azonosító-ütközés nélkül).
- **Titkok:** a PDF szerint titok AI-eszközbe sem kerülhet. Ezt nem tartottam be teljesen: az első adatbázis kapcsolati címe (jelszóval), a Render API-kulcs és a karbantartási token bekerült a beszélgetésbe a `.env` összeállításakor. Következmények: az az adatbázispéldány a cserepróbával törlődött, az API-kulcsot és a tokent pedig visszavonom és újakra cserélem. A Gitbe, a naplóba és a felületre titok nem került.
- **Átvett kód:** nincs; a Render API hívásai a hivatalos dokumentáció (https://api-docs.render.com) alapján.
- **Adatok:** fiktív, saját készítésű mintaadatok (`data/seed.json`).
- **Választott bővítések:** nincs.
