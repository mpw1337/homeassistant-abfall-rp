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
