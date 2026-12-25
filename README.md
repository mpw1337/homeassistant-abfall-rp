# Abfall Rhein-Pfalz-Kreis für Home Assistant

Custom-Integration `abfall_rp` für das Backend der „Abfall-App Rhein-Pfalz-Kreis"
(SCRAPP/DevLabor). Sie liefert

- einen Kalender `calendar.abfall_rhein_pfalz_kreis_abfuhrtermine` mit allen Abfuhrterminen der gewählten Adresse,
- je Abfallart einen Sensor „nächste Leerung" (z. B. `sensor.abfall_rhein_pfalz_kreis_restabfall`),
- Meldungen des Entsorgers als `event.abfall_rhein_pfalz_kreis_storungsmeldung`, Bus-Event
  `abfall_rp_disruption` und Sensor „Letzte Meldung" — empfangen headless per FCM und
  zusätzlich aus der Rubrik „Aktuelles" (Abfrage alle 30 Minuten).

## Meldungen

| `event_type` (Bus-Event: `type`) | Bedeutung |
|---|---|
| `stoerung` | Text deutet auf Ausfall, Verschiebung oder Verspätung hin (Stichwortsuche) |
| `hinweis` | alle übrigen Meldungen |
| `erinnerung` | Abfuhr-Erinnerung, um 18:00 Uhr am Vortag einer Abfuhr |

Das Attribut `source` nennt die Quelle: `push` oder `aktuelles`. Beide Wege sind nötig: Nicht
jeder Beitrag unter „Aktuelles" wird als Push verschickt, und Pushes kommen teils erst Wochen
nach dem Beitrag. Dieselbe Meldung kann deshalb zweimal eintreffen, einmal je Quelle.

Automationen, die auf jedes Ereignis der Entity oder auf `abfall_rp_disruption` reagieren,
sollten `erinnerung` ausfiltern. Der Sensor „Letzte Meldung" lässt Erinnerungen von sich aus weg.
Beim allerersten Abruf werden vorhandene Beiträge nur gemerkt, nicht gemeldet.

## Installation

HACS → Benutzerdefinierte Repositories → dieses Repo als „Integration" hinzufügen → installieren →
Home Assistant neu starten → Einstellungen → Geräte & Dienste → Integration hinzufügen →
„Abfall Rhein-Pfalz-Kreis". Stadt und Ortsteil wählen; nur in Schifferstadt wird zusätzlich
die Straße abgefragt.

## Entwicklung

`scripts/setup`, dann `scripts/develop` (HA unter http://localhost:8123). Tests:
`PYTHONPATH=$PWD .venv/bin/pytest`. Design: `docs/superpowers/specs/2026-09-03-abfall-rp-integration-design.md`.

## Optionen und bekannte Grenzen

- Optionen: Aktualisierungsintervall (1–168 h) und ein Schalter für Meldungen (Push und Aktuelles).
- Jeder `POST /push_devices` legt einen neuen Datensatz an. Die Integration löscht deshalb vor
  einer Neuregistrierung und beim Entfernen des Eintrags den alten per
  `DELETE /push_devices/<token>`.
- Eine Abfallart, die erst nach der Einrichtung neu auftaucht, wird erst nach
  einem Neuladen des Eintrags als Sensor angelegt.
- Der Sensor „Letzte Meldung" ist nach einem HA-Neustart `unknown`, bis die
  nächste Meldung eintrifft.
- Live empfangen wurden eine Abfuhr-Erinnerung und am 2026-12-23 der erste allgemeine Push
  („Nachfuhr Bioabfall"). Ob solche Pushes auch ohne registrierte Abfallarten kämen, ist offen;
  deshalb werden alle Abfallarten registriert.
- Nachholtermine stehen nur im Meldungstext. Kalender und Sensoren zeigen weiter den
  ursprünglichen Termin.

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

## Push: verifiziert am 2026-12-22

### Registrierung

Bis Version 0.1.0 registrierte sich die Integration mit `push_service: "fcm"`. Das Backend nahm
das an (HTTP 200), es kam aber nie eine Nachricht an. Der Aufruf entspricht jetzt dem der App
(Version 2.1.76, aus dem App-Code abgelesen): erst `DELETE /push_devices/<token>`, dann
`POST /push_devices` mit

| Feld | Beispielwert |
|---|---|
| `device_token` | `"ebvmBpmz…"` (gekürzt) |
| `push_service` | `"android"` |
| `interval` | `"1"` (Tage vorher; das Backend hängt selbst ` days` an) |
| `time_hour` / `time_minute` | `18` / `0` (Uhrzeit der Erinnerung; `time_hour` ist Pflicht) |
| `city_id` / `city_str` | `77` / `"Birkenheide"` |
| `district_id` / `district_str` | `741` / `"Birkenheide"` |
| `street_id` / `street_str` | `0` / `""` (ohne Straße) |
| `tour_categories` | `["restabfall", "bioabfall", …]` (Kürzel, nicht IDs) |

Mit einem Testgerät geprüft: `"fcm"` mit Kategorie-IDs → keine Nachricht; der Aufruf wie oben →
Erinnerung zur eingestellten Zeit. Die abweichenden Felder wurden nicht einzeln getestet.
Bestehende Installationen registrieren sich nach dem Update einmalig neu
(`REGISTRATION_VERSION` in `storage.py`).

### Nachricht

```json
{
  "data": {
    "title": "Birkenheide",
    "body": "Mittwoch, 23.12.2026 - Bioabfall",
    "model": "App\\Tour",
    "model_id": "1547"
  },
  "notification": {
    "title": "Birkenheide",
    "body": "Mittwoch, 23.12.2026 - Bioabfall"
  }
}
```

(gekürzt um `icon`, `sound`, `click_action` und die FCM-Felder)

### Eigenheiten von `firebase-messaging` 0.4.5

- Der Header `crypto-key` dieser Nachrichten hat zwei Teile (`dh=…; p256ecdsa=…`) und kein
  Base64-Padding. Daran beendet sich die Bibliothek; `fcm_client.py` bereitet den Header auf und
  überspringt unlesbare Nachrichten.
- Nach etwa drei Minuten ohne Verbindung gibt die Bibliothek endgültig auf. Ein Watchdog in
  `push.py` prüft alle fünf Minuten und startet den Client neu.

Die FCM-Anmeldedaten (Installation-ID, Token, Kryptoschlüssel) liegen je Entry in
`config/.storage/abfall_rp.fcm_<entry_id>`, nicht im Config Entry selbst.
