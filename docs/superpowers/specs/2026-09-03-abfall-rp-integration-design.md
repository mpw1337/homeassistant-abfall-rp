# Design: Home-Assistant-Integration `abfall_rp`

Datum: 2026-09-03
Status: Entwurf zur Freigabe

## 1. Ziel & Umfang

Eine Home-Assistant-Custom-Integration `abfall_rp`, die das Backend der
„Abfall-App Rhein-Pfalz-Kreis" (Framework SCRAPP von DevLabor) anbindet und
zwei Dinge liefert:

1. **Störungs-/Push-Meldungen** des Entsorgers (EBA Rhein-Pfalz-Kreis) als
   HA-Event und Sensor — empfangen über einen headless FCM-Client, weil diese
   Meldungen serverseitig nicht abrufbar sind (`UserNotification` liegt nur
   lokal am Gerät).
2. **Abfuhrtermine** als eine Kalender-Entität plus je Abfallart einen Sensor
   „nächste Leerung".

Gewählter Ansatz (vom Nutzer bestätigt): Headless-FCM **direkt in der
Integration** (kein Sidecar-Dienst, kein Notification-Listener auf Altgerät).
Push-Registrierung per POST ist bestätigt gewünscht; Kalender-Layout: ein
Kalender + Sensor je Kategorie.

Nicht im Umfang (bewusst YAGNI): allgemeine `posts`, FAQ/Glossar,
Recyclinghof-Karte, weitere DevLabor-Kommunen (Struktur bleibt aber
erweiterbar), Poll/Contact-Modelle.

## 2. Backend-Fakten (verifiziert)

Aus der APK v2.1.55 extrahiert und live per GET bestätigt am 2026-09-03. Alle
Werte sind app-eingebettete Konstanten, die die App an jedes Gerät ausliefert —
keine Nutzer-Credentials.

- **Base:** `https://rhein-pfalz-kreis.abfall-app.net/api` (Multi-Tenant per
  Subdomain, slug `rhein-pfalz-kreis`).
- **Auth:** Query-Param `tenant_token=QnR5xtLrtoJE2W262LowlNCogHEynISS` an jedem
  Request. Ohne Token → HTTP 403. Laravel-Backend, Antwort-Envelope
  `{ data, links, meta }`, `limit=-1` = alle Datensätze.
- **Firebase/FCM:** project_id `scrapp-app`, messaging_sender_id
  `1051701371513`, app_id `1:1051701371513:android:bbcb1c65829272f119aaa8`,
  api_key `AIzaSyDRc87IWsYN4m0fuR_wsX_Fmuc2kurAPgU`.

### Relevante Endpoints

| Endpoint | Zweck |
|---|---|
| `GET /api/cities?limit=-1` | Städte `{id, name}` |
| `GET /api/districts?limit=-1` | Ortsteile `{id, city_id, postcode, name}` |
| `GET /api/streets?limit=-1` | Straßen `{id, district_id, name}` |
| `GET /api/streets?include=tours` | Straße → zugeordnete Touren |
| `GET /api/tours?include=dates,categories` | Touren mit Terminen + Kategorien |
| `GET /api/tour_categories?limit=-1` | Abfallarten `{id, title, slug, color, text_color, icon_url}` |
| `GET /api/settings?limit=-1` | u. a. `is_maintenance`, `imprint`, `hazardous_name` |
| `POST /api/push_devices` | FCM-Gerät registrieren |

Wichtig: `GET /api/tour_dates` liefert **ohne** passenden Filter die SPA-HTML
statt JSON. Termine daher immer über `tours?include=dates` beziehen.

### Datenmodell Termine

- **TourDate:** `{ id, tour_id, period_id, start_at, end_at, location }` — Zeiten
  ISO-8601 UTC (z. B. `2024-08-24T06:00:00.000000Z`).
- **TourCategory:** `{ id, title, slug, color, text_color, icon_url }` (z. B.
  Restabfall `#717b81`, Altpapier `#007dc0`, Schadstoffmobil `#e30027`).
- Eine Tour hat eine oder mehrere Kategorien und viele Termine.

### Push-Registrierung

`POST /api/push_devices?tenant_token=…` mit Feldern (aus dem Binary isoliert):
`device_token` (FCM-Token), `push_service` (Dienst-Kennung, z. B. `fcm`),
`platform` (`android`), `language`/`locale`, `enabled`.

**Offener Punkt (in der Implementierung zu klären):** Ob und wie ein Gerät an
eine bestimmte Straße/Tour gebunden wird, ließ sich statisch nicht sicher
ablesen. Arbeitshypothese: Störungsmeldungen sind tenant-weite Broadcasts, das
bloße Registrieren des Tokens genügt. Verifikation per kontrolliertem
Test-POST bzw. mitmproxy-Mitschnitt der laufenden App in der Bauphase. Der
Kalender funktioniert unabhängig davon (reines GET).

## 3. Architektur

```
config_flow.py ──► entry.data { city_id, district_id, street_id,
                                 tour_ids[], street_name }
                        │
                        ▼
__init__.py ─► async_setup_entry
                 ├─► ScrappApiClient (api.py)          — aiohttp, tenant_token, Envelope-Handling
                 ├─► AbfallCalendarCoordinator (coordinator.py)
                 │        täglich: tours?include=dates,categories → Termine
                 └─► AbfallPushClient (push.py)
                          FcmPushClient (firebase-messaging)
                          checkin_or_register() → Token
                          POST /api/push_devices  (Registrierung)
                          on_notification → dispatcher_send → Event + Sensor
                          Credentials in HA-Storage (storage.py)
```

### Komponenten & Verantwortlichkeiten

- **`api.py` — `ScrappApiClient`.** Dünner aiohttp-Wrapper. Hängt
  `tenant_token` an, entpackt den `{data,…}`-Envelope, mappt Endpoints auf
  typisierte Dataclasses (`City`, `District`, `Street`, `Tour`, `TourDate`,
  `TourCategory`). Eine `register_push_device(token)`-Methode für den POST.
  Nutzt HA's `aiohttp_client.async_get_clientsession`.
- **`coordinator.py` — `AbfallCalendarCoordinator(DataUpdateCoordinator)`.**
  Update-Intervall täglich (konfigurierbar per Options-Flow, Default 24 h).
  Holt die Touren der gewählten Straße inkl. Termine + Kategorien, normalisiert
  zu einer Liste `CollectionEvent { start, end, category, color, location }`.
- **`push.py` — `AbfallPushClient`.** Kapselt `FcmPushClient`. `async_start`:
  Credentials laden → `checkin_or_register()` → bei neuem/geändertem Token
  `api.register_push_device()` → `start()`. `on_credentials_updated` schreibt in
  den Store. `on_notification` parst die FCM-Payload (Titel/Text/Zeit/Kategorie)
  und ruft `async_dispatcher_send`. Reconnect/Heartbeat übernimmt die Lib;
  `async_unload_entry` stoppt sauber.
- **`storage.py`.** `homeassistant.helpers.storage.Store` für die
  FCM-Credentials (Schlüsselmaterial der MTalk-Registrierung), damit kein
  Neu-Registrieren bei jedem Neustart.
- **`const.py`.** Konstanten: `DOMAIN`, Base-URL, `TENANT_TOKEN`, Firebase-Config,
  Kategorie-Icon-Mapping. Struktur so, dass ein weiterer Tenant nur ein neues
  Dict-Entry bräuchte (aktuell nur `rhein-pfalz-kreis`).

### Entitäten

- **`calendar.py`** — eine Entität `calendar.abfall_rhein_pfalz`. `event`-Property
  = nächster Termin; `async_get_events` liefert Termine im Zeitfenster.
  Titel = Kategorie-Titel, optional Ort. Quelle: CalendarCoordinator.
- **`sensor.py`** — je Kategorie ein Sensor `sensor.abfall_<slug>` mit
  `device_class: timestamp` (State = nächste Leerung), Attribute `location`,
  `category`, `color`. Zusätzlich `sensor.abfall_letzte_meldung` (State = Zeit
  der letzten Push-Meldung, Attribute Titel/Text) gespeist per Dispatcher.
- **`event.py`** — `event.abfall_stoerungsmeldung`, Event-Types z. B.
  `stoerung`/`hinweis`, gefeuert bei jeder eingehenden Push-Meldung. Primärer
  Automations-Trigger.

Alle Entitäten unter einem gemeinsamen `DeviceInfo` (ein Gerät „Abfall
Rhein-Pfalz-Kreis").

## 4. Config-Flow

1. Schritt „Stadt": Dropdown aus `GET /api/cities`.
2. Schritt „Ortsteil": Dropdown aus `districts` gefiltert auf `city_id`.
3. Schritt „Straße": Dropdown aus `streets` gefiltert auf `district_id`.
4. Integration löst `streets/{id}?include=tours` auf → speichert `tour_ids`.
5. `async_create_entry` mit `{ city_id, district_id, street_id, tour_ids,
   street_name }`. `unique_id` = `street_id`, verhindert Doppel-Einrichtung.

Options-Flow: Update-Intervall Kalender; Toggle „Push-Meldungen aktiv".
Kein Login/keine PIN. UI-Strings deutsch (`translations/de.json`,
`strings.json`).

## 5. Fehlerbehandlung

- **API 403 / geänderter tenant_token:** `ConfigEntryAuthFailed` bzw.
  `UpdateFailed` mit klarer Log-Meldung „tenant_token ungültig — App-Update
  könnte den Token geändert haben".
- **`is_maintenance=1` in settings:** Koordinator loggt Wartung, behält letzte
  Daten.
- **FCM-Registrierung schlägt fehl:** Integration lädt trotzdem (Kalender
  funktioniert), Push-Client geht in Retry mit Backoff; Repair-Issue in HA.
- **SPA-HTML statt JSON** (Content-Type ≠ json): als API-Fehler behandeln, nicht
  als leere Liste.
- **Netzwerk/Timeout:** `DataUpdateCoordinator` markiert Entitäten
  `unavailable`, kein Absturz.

## 6. Tests

- **Reine Logik (`test_pure.py`):** Envelope-Parsing, UTC→lokal, Ableitung
  „nächste Leerung", Kategorie-Zuordnung, FCM-Payload-Parsing — mit
  gespeicherten Fixture-JSONs aus den Live-Responses.
- **Config-Flow:** kaskadierende Auswahl mit gemockter API; Doppel-Eintrag
  abgewiesen.
- **Coordinator:** gemockte `tours`-Antwort → korrekte CalendarEvents/Sensoren.
- **Push:** `FcmPushClient` gemockt; `on_notification` → Event + Sensor;
  Credentials-Persistenz; Registrierungs-POST wird ausgelöst.
- Framework: `pytest-homeassistant-custom-component`, `asyncio_mode=auto`,
  `ruff`. Vorbild-Setup aus dem Schwester-Repo `../ha-development`
  (fints_atruvia).

## 7. Projektstruktur (analog fints_atruvia)

```
custom_components/abfall_rp/
  __init__.py  manifest.json  config_flow.py  const.py
  api.py  coordinator.py  push.py  storage.py
  calendar.py  sensor.py  event.py
  strings.json  translations/de.json
config/                      # HA-Runtime für scripts/develop (gitignored)
tests/                       # pytest + Fixtures
scripts/develop  scripts/setup
hacs.json  pyproject.toml  requirements.txt  README.md
```

`manifest.json`: `requirements: ["firebase-messaging>=…"]`, `iot_class:
cloud_push`, `config_flow: true`.

## 8. Abhängigkeiten

- **`firebase-messaging`** (sdb9696) — headless FCM-Empfang, async-nativ;
  dieselbe Lib, die die offizielle HA-Ring-Integration nutzt (daher als
  HA-Requirement unbedenklich).
- HA-Bordmittel: `DataUpdateCoordinator`, `aiohttp_client`, `helpers.storage`,
  `helpers.dispatcher`, `config_entries`.

## 9. Nebenbefund (nicht Teil der Integration)

`GET /api/settings` liefert öffentlich den Key `debug_device_tokens` mit einem
echten FCM-Registration-Token. Aufhänger für eine Mail an DevLabor/EBA — mit
gleichzeitiger Frage nach einem offiziellen Störungs-Feed. Wird in der
Integration nicht verwendet.
