# Felhős cserepróba – napló és eredmény

> KITÖLTENDŐ a tényleges futás után. Titkokat (kapcsolati cím, jelszó, API-kulcs, token) ne másolj ide!

## Előkészítés

- Munkaterület: `tea-…`, backend: `srv-…`, forrás: `dpg-…`
- Engedély: `maintenance_data/approval.json` (forrás: `dpg-…`, érvényes: …)
- Beállítás: `MAINT_PLANNED_AT=<pár perccel a futás utáni UTC időpont>`, `MAINT_CHECK_INTERVAL_SECONDS=60`
- Indítás: `python -m maintenance run --auto-replace`
- Próba előtt felvett új rekord (a mentés frissességének igazolására): foglalás #…, terem …

## Napló (`maintenance_data/logs/maintenance.log`, megtisztítva)

```
<ide a futás naplója: időzített ellenőrzés → döntés → 12 lépés → siker>
```

## Eredmény

| Ellenőrzés | Eredmény |
|---|---|
| Időzített aszinkron ellenőrzés indította | |
| Mentés fájlneve, sorok | |
| Próbavisszaállítás (helyi) | |
| Régi példány törölve | |
| Új példány azonosítója | |
| Visszaállítás + ellenőrzés az új példányon | |
| DATABASE_URL frissítve, telepítés `live` | |
| `/bookings` tartalma = mentés | |
| Próbaírás | |
| Írási zár feloldva | |
| A felületen az új rekord látszik, új foglalás felvehető | |
