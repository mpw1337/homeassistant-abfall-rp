# Abfall Rhein-Pfalz-Kreis für Home Assistant

Custom-Integration `abfall_rp` für das Backend der „Abfall-App Rhein-Pfalz-Kreis"
(SCRAPP/DevLabor). Sie liefert

- einen Kalender `calendar.abfall_rhein_pfalz_kreis_abfuhrtermine` mit allen Abfuhrterminen der gewählten Adresse,
- je Abfallart einen Sensor „nächste Leerung" (z. B. `sensor.abfall_rhein_pfalz_kreis_restabfall`),
- Störungs-/Hinweismeldungen des Entsorgers als `event.abfall_rhein_pfalz_kreis_storungsmeldung`,
  Bus-Event `abfall_rp_disruption` und Sensor „Letzte Meldung" — empfangen headless per FCM.

## Installation

HACS → Benutzerdefinierte Repositories → dieses Repo als „Integration" hinzufügen → installieren →
Home Assistant neu starten → Einstellungen → Geräte & Dienste → Integration hinzufügen →
„Abfall Rhein-Pfalz-Kreis". Stadt und Ortsteil wählen; nur in Schifferstadt wird zusätzlich
die Straße abgefragt.

## Entwicklung

`scripts/setup`, dann `scripts/develop` (HA unter http://localhost:8123). Tests:
`PYTHONPATH=$PWD .venv/bin/pytest`. Design: `docs/superpowers/specs/2026-09-03-abfall-rp-integration-design.md`.

## Verifiziert am 2026-09-03

Live-Test gegen einen echten Home-Assistant-Prozess (Version 2026.9.0, Python 3.14.4,
`firebase-messaging` 0.4.5), gestartet per `scripts/develop`. Beide Config-Entries wurden
über die REST-API des Config Flow angelegt (keine manuelle UI-Bedienung).

### Getestete Adressen

**Bobenheim-Roxheim** (Ortsteil ohne Straßen, Entities ohne Suffix): Kalender und
Sensoren lieferten am Prüftag konsistent

| Kategorie | nächster Termin |
|---|---|
| Restabfall / Altpapier / Gelber Sack / Altglas | 2026-09-07 |
| Bioabfall | 2026-09-14 |
| Hecken- und Baumschnitt | 2026-09-10 |
| Schadstoffmobil | 2026-11-21 07:00 UTC, „Parkplatz Rathaus, Roxheimer Straße" |

**Schifferstadt, Adelheid-Braun-Straße** (Entities mit Suffix `_2`, Straße gesetzt):

| Kategorie | nächster Termin |
|---|---|
| Restabfall / Altpapier / Gelber Sack / Altglas | 2026-09-03 |
| Bioabfall | 2026-09-10 |
| Hecken- und Baumschnitt | 2026-09-14 |
| Schadstoffmobil | 2026-09-12 06:00 UTC, „Parkplatz Wilfried-Dietrich-Halle, Am Sportzentrum" |

Im Kalender (`GET /api/calendars/...`) erscheinen die wöchentlichen Abfuhrtermine
erwartungsgemäß als ganztägige Events (`{"date": "2026-09-03"}` → `{"date": "2026-09-04"}`),
während das Schadstoffmobil als Termin mit Uhrzeit übertragen wird
(`{"dateTime": "2026-09-12T08:00:00+02:00"}` → `...T12:00:00+02:00`, inkl. `location`).

### Push-Registrierung

Der ursprünglich geplante 6-Feld-Payload aus dem Design-Dokument wurde vom Backend
abgelehnt:

```
push_devices: Undefined array key "time_hour" (HTTP 400)
```

Das Backend liest `time_hour` und `time_minute` ungeprüft und benötigt zusätzlich die
Adresse des Geräts sowie eine (hier bewusst leere) Kategorienliste. Der akzeptierte
Payload von `POST /push_devices`:

| Feld | Beispielwert |
|---|---|
| `device_token` | `"ebvmBpmz…"` (gekürzt) |
| `push_service` | `"fcm"` |
| `platform` | `"android"` |
| `language` / `locale` | `"de"` |
| `enabled` | `true` |
| `time_hour` / `time_minute` | `18` / `0` (Pflichtfeld, aber wirkungslos, siehe unten) |
| `city_id` / `city_str` | `84` / `"Schifferstadt"` |
| `district_id` / `district_str` | `759` / `"Schifferstadt"` |
| `street_id` / `street_str` | `3696` / `"Adelheid-Braun-Straße"` (bzw. `0` / `""` ohne Straße) |
| `tour_categories` | `[]` |

Der HTTP-Status der erfolgreichen Anfrage wird von der Bibliothek nicht separat
geloggt; das Gelingen ergibt sich aus der Log-Zeile „FCM-Token beim Abfall-Backend
registriert" direkt nach dem POST, ohne folgende Fehlermeldung.

Damit ist auch die im Design offene Frage beantwortet: Die Registrierung ist an eine
Adresse gebunden, keine Tenant-weite Broadcast-Anmeldung, und jeder POST legt einen
neuen Datensatz an — der Client registriert deshalb nur ein geändertes Token neu
(`tour_categories` bleibt leer, weil sie nur die Abfuhr-Erinnerungen steuert; die
liefert bereits der Kalender, hier soll ausschließlich die Störungsmeldung des
Entsorgers ankommen).

Log-Auszug (Token gekürzt), Ablauf Token-Beschaffung → Registrierung → Client-Start:

```
FCM-Token beim Abfall-Backend registriert
FCM-Push-Client gestartet
[firebase_messaging.fcmpushclient] Connected to MCS endpoint (mtalk.google.com,5228)
[firebase_messaging.fcmpushclient] Sent login request
[firebase_messaging.fcmpushclient] Successfully logged in to MCS endpoint
```

Beide Entries haben sich so nacheinander erfolgreich registriert und angemeldet.
Noch kein Push empfangen (keine Störungsmeldung im Testzeitraum aufgetreten). Zum
Fortsetzen: `scripts/develop` starten — `custom_components.abfall_rp` und
`firebase_messaging` stehen bereits auf Debug-Level, das entschlüsselte Rohpayload
wird geloggt und lässt sich mit `parse_fcm_payload`/`classify_message` aus `push.py`
abgleichen.

Die FCM-Anmeldedaten (Installation-ID, Token, Kryptoschlüssel) liegen je Entry in
`config/.storage/abfall_rp.fcm_<entry_id>`, nicht im Config Entry selbst.
