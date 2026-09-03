# Abfall Rhein-Pfalz (`abfall_rp`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Home Assistant custom integration `abfall_rp` that surfaces the Rhein-Pfalz-Kreis waste-collection schedule as a calendar plus per-category "next collection" sensors, and receives the provider's push disruption messages headlessly via FCM.

**Architecture:** A thin aiohttp client (`api.py`) talks to the SCRAPP Laravel backend using a fixed `tenant_token`. A daily `DataUpdateCoordinator` (`coordinator.py`) re-resolves the user's address (district, optionally street) to its tours on every refresh and flattens them into `CollectionEvent`s. A headless FCM client (`push.py`, library `firebase-messaging`) registers a device token with the backend and fires an HA bus event, an `event` entity and a sensor on each incoming push. A cascading config flow (city → district → street *only where the district has streets*) stores the address; tour ids are never persisted because the backend adds new tours every year.

**Tech Stack:** Python 3.14, Home Assistant 2026.9.0 custom component, `firebase-messaging` 0.4.5 (headless FCM), aiohttp via HA's shared session, pytest + `pytest-homeassistant-custom-component` 0.13.363, ruff.

**Spec:** `docs/superpowers/specs/2026-09-03-abfall-rp-integration-design.md` — read §3–§6 for intent. Where this plan deviates from the spec, the section "Deviations from the spec" below explains why (all deviations come from live verification of the backend on 2026-09-03).

## Global Constraints

- **Versions:** `requires-python = ">=3.14.2"` (HA 2026.9.0 requires 3.14.2+). Pin `homeassistant==2026.9.0` in `requirements.txt` and `"homeassistant": "2026.9.0"` in `hacs.json`. Pin `pytest-homeassistant-custom-component==0.13.363` (it pins HA 2026.9.0, pytest 9.0.3, pytest-asyncio 1.4.0). `manifest.json` `requirements: ["firebase-messaging>=0.4.5"]` (needs `protobuf>=6.30.2,<8`; HA 2026.9.0 constrains `protobuf==6.32.0`, compatible).
- **Domain:** `abfall_rp`. All entities share one `DeviceInfo` (identifier `(DOMAIN, entry.entry_id)`, name "Abfall Rhein-Pfalz-Kreis"), built by `device_info(entry_id)` in `__init__.py`.
- **Backend base:** `https://rhein-pfalz-kreis.abfall-app.net/api` (constant `API_BASE`). **Auth:** every request carries `?tenant_token=QnR5xtLrtoJE2W262LowlNCogHEynISS` (constant `TENANT_TOKEN`); without it the backend answers HTTP 403.
- **Backend behaviour (verified live 2026-09-03 — do not "fix" these in code):**
  - List endpoints (`cities`, `districts`, `streets`, `tours`, `settings`, `tour_categories`) return `{"data": [...], "links": {...}, "meta": {...}}`. `limit=-1` returns everything on one page.
  - Single-resource endpoints (`tours/{id}`, `streets/{id}`, `districts/{id}`) return the object **bare, without envelope**.
  - Backend errors (including "not found" and disallowed includes) come as **HTTP 400** with JSON `{"error": true, "message": "..."}`. Unknown routes and `tour_dates` without filter return the SPA **HTML**.
  - The backend supports **no server-side filtering or sorting at all** (`?district_id=`, `?id=`, `?filter[...]`, `?sort=` are ignored or rejected). Filter client-side.
  - `include=` is supported with these relations: tours → `categories, streets, districts, cities, dates, moreDates`; streets → `district, tours, tours.categories, tours.dates`; districts → `city, streets, streetsCount, streets.tours, streets.tours.dates, streets.tours.categories`; cities → `districts, streets, …`.
  - **Address → tours model:** every tour is bound to one or more `districts` (and their cities). Only in district 759 "Schifferstadt" (239 streets) are tours additionally bound per street; all other 27 districts have **zero streets** and their tours attach to the district directly. `GET /streets?limit=-1` therefore returns only Schifferstadt's 239 streets — never use it to list streets of a district; use `GET /districts/{id}?include=streets`.
  - Tours exist per year (`4_2026_Restabfall`, `6_Restabfall` = 2025, …); a street currently has 25 tours across 2023–2026 and gets new ones each year. Every tour has exactly one category (332/332), but code must tolerate zero or several.
  - Payload sizes: `streets/{id}?include=tours.dates,tours.categories` ≈ 92 KB; `tours?include=districts,dates,categories&limit=-1` ≈ 1.16 MB (332 tours, 6 241 dates, ~1.6 s). Both are acceptable once a day.
  - **TourDate:** `{id, tour_id, period_id, start_at, end_at, location}`. `start_at` is ISO-8601 UTC (`2026-01-09T05:00:00.000000Z`). Tours with `have_time: 0` (regular collections) have `end_at: null` and `start_at` at 06:00 local time → treat as **all-day**. Tours with `have_time: 1` (Schadstoffmobil) have real `end_at` and a `location`.
  - **Categories (slugs):** `restabfall`, `altpapier`, `gelber-sack`, `bioabfall`, `schadstoffmobil`, `hecken-und-baumschnitt`, `altglas`.
  - **Settings:** `GET /settings?limit=-1` is a list of `{key, value}` rows; `is_maintenance` has string value `"0"`/`"1"`.
  - `is_valid` on tours is meaningless for us (229/332 are `false`, including all current tours). Ignore it.
- **firebase-messaging 0.4.5 API (verified against the installed package):** `FcmRegisterConfig(project_id, app_id, api_key, messaging_sender_id)`; `FcmPushClient(callback, fcm_config, credentials: dict | None, credentials_updated_callback, *, http_client_session=...)`; `await client.checkin_or_register() -> str` (FCM token); `await client.start()`; `await client.stop()` (**only after `start()`** — calling it before `start()` raises because internal locks are `None`); notification callback signature **`callback(notification: dict, persistent_id: str, callback_context: Any | None)`**; credentials callback **`callback(credentials: dict) -> None`** (sync). The decrypted notification is the FCM web-push envelope, typically `{"from": "...", "priority": "...", "notification": {"title": "...", "body": "..."}, "data": {...}, "fcmMessageId": "..."}`. Passing HA's shared session is safe: the library only closes sessions it created itself.
- **Firebase constants:** `FIREBASE_PROJECT_ID = "scrapp-app"`, `FIREBASE_SENDER_ID = "1051701371513"`, `FIREBASE_APP_ID = "1:1051701371513:android:bbcb1c65829272f119aaa8"`, `FIREBASE_API_KEY = "AIzaSyDRc87IWsYN4m0fuR_wsX_Fmuc2kurAPgU"`.
- **Timestamps:** parse to timezone-aware UTC `datetime`; HA renders locally. Use `homeassistant.util.dt` for "now"/local-day math, never naive `datetime.now()`.
- **Testing:** use the HA test framework's fixtures — `hass`, `aioclient_mock` (mocks HA's shared aiohttp session; register routes with `aioclient_mock.get(url, params={...}, json=...)`, matching ignores query order), `hass_storage`, `MockConfigEntry`. Do **not** add `aioresponses`. Tests make no real network calls (pytest-socket blocks them).
- **Lint/format:** copy `../ha-development/.ruff.toml` **verbatim** to `.ruff.toml` (it is `select = ["ALL"]`, pep257 docstrings, py314, with the same per-file-ignores for `tests/**`). Consequences for every code step: docstring on every module, class, public function and `__init__`; type annotations everywhere; build exception messages in a variable first (`msg = f"..."; raise ScrappApiError(msg)`) to satisfy EM102/TRY003; compare HTTP codes via `http.HTTPStatus`. Imports used only in annotations go into an `if TYPE_CHECKING:` block (TC001–TC003). Run `ruff check . && ruff format .` before each commit — the snippets below pass ruff 0.16.2 with this config as written.
- **UI language:** German is primary (`translations/de.json`); keep `translations/en.json` and `strings.json` as English mirrors. Entity names are static German strings.
- **GitHub identity:** `codeowners: ["@mpw1337"]` and URLs under `github.com/mpw1337/ha-abfall-rp`, mirroring the sister repo. Change in `manifest.json` if the repo lives elsewhere.
- **iot_class:** `cloud_push`. `config_flow: true`. `integration_type: "service"`.
- **Commits:** one commit per task, message prefix `feat(abfall_rp):` / `test(abfall_rp):` / `docs(abfall_rp):`.

## Verification status

On 2026-09-03 every code block of this plan was extracted verbatim into a scratch tree and run against a fresh virtualenv with `homeassistant==2026.9.0`, `pytest-homeassistant-custom-component==0.13.363` and `firebase-messaging==0.4.5` (Python 3.14.4): **40 tests pass, `ruff check`/`ruff format --check` are clean, coverage 95 %**. Only Task 9 (live smoke test, push payload) remains unverified by design.

## Deviations from the spec

| Spec says | Plan does | Why (verified 2026-09-03) |
|---|---|---|
| Config flow always ends with a street; `unique_id = street_id`; store `tour_ids` | Street step only if `district.streets_count > 0`; store `city_id, district_id, street_id (or null)` + names; `unique_id = "{district_id}-{street_id or 0}"`; tours are re-resolved on every refresh | 27 of 28 districts have no streets; tours are bound per district (per street only in Schifferstadt); tour ids change yearly |
| `GET /streets?include=tours` → filter | `GET /streets/{id}?include=tours.dates,tours.categories` (street address) or `GET /tours?include=districts,dates,categories&limit=-1` filtered by district (district address) | No server-side filters; `streets?limit=-1` returns only Schifferstadt; nested includes work |
| `ConfigEntryAuthFailed` on 403 | `UpdateFailed` with an explicit German log message | The token is a constant, so a re-auth flow cannot fix anything; `ConfigEntryAuthFailed` without `async_step_reauth` only produces errors |
| `sensor.abfall_<slug>` | `has_entity_name` + device name → `sensor.abfall_rhein_pfalz_kreis_<slug>` | HA naming conventions |

---

## File Structure

```
custom_components/abfall_rp/
  __init__.py        # AbfallRuntimeData, device_info(), async_setup_entry / async_unload_entry
  const.py           # DOMAIN, API_BASE, TENANT_TOKEN, firebase consts, conf keys, icons, signal helper
  api.py             # ScrappApiClient, dataclasses, tours_to_events(), exceptions
  coordinator.py     # AbfallCalendarCoordinator(DataUpdateCoordinator), event_end()
  storage.py         # FcmCredentialStore (Store wrapper: credentials + registered token)
  push.py            # AbfallPushClient (wraps firebase_messaging.FcmPushClient), parse_fcm_payload()
  config_flow.py     # city -> district -> [street] flow + OptionsFlowWithReload
  calendar.py        # AbfallCalendarEntity
  sensor.py          # AbfallNextCollectionSensor (per category), AbfallLastMessageSensor
  event.py           # AbfallDisruptionEvent, classify_message()
  manifest.json  strings.json
  translations/de.json  translations/en.json
tests/
  __init__.py  conftest.py
  fixtures/cities.json  districts.json  district_759_streets.json
           street_3696_tours.json  tours_districts.json  settings.json
  test_const.py  test_api.py  test_coordinator.py  test_config_flow.py
  test_entities.py  test_storage.py  test_push.py  test_event.py  test_init.py
scripts/develop  scripts/setup
config/configuration.yaml
.github/workflows/validate.yml
.ruff.toml  hacs.json  pyproject.toml  requirements.txt  README.md
.gitignore  (already present)
```

---

### Task 1: Project scaffolding + constants

**Files:**
- Create: `custom_components/abfall_rp/__init__.py` (minimal), `custom_components/abfall_rp/const.py`, `custom_components/abfall_rp/manifest.json`
- Create: `.ruff.toml` (copy), `hacs.json`, `pyproject.toml`, `requirements.txt`, `scripts/develop`, `scripts/setup`, `config/configuration.yaml`, `.github/workflows/validate.yml`, `README.md`
- Test: `tests/__init__.py`, `tests/conftest.py`, `tests/test_const.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `custom_components.abfall_rp.const` exporting `DOMAIN`, `PLATFORMS`, `API_BASE`, `TENANT_TOKEN`, `FIREBASE_*`, `EVENT_DISRUPTION`, `ISSUE_PUSH_REGISTRATION`, `CONF_CITY_ID`, `CONF_CITY_NAME`, `CONF_DISTRICT_ID`, `CONF_DISTRICT_NAME`, `CONF_STREET_ID`, `CONF_STREET_NAME`, `CONF_UPDATE_INTERVAL_HOURS`, `CONF_PUSH_ENABLED`, `DEFAULT_UPDATE_INTERVAL_HOURS = 24`, `DEFAULT_PUSH_ENABLED = True`, `CATEGORY_ICONS`, `DEFAULT_CATEGORY_ICON`, `signal_disruption(entry_id) -> str`.

- [ ] **Step 1: Set up the virtualenv**

```bash
uv venv --python 3.14
uv pip install -r requirements.txt   # after Step 4 created the file; re-run then
```

- [ ] **Step 2: Write the failing test**

```python
# tests/test_const.py
"""Smoke test for the constants module."""

from custom_components.abfall_rp import const


def test_core_constants_present():
    assert const.DOMAIN == "abfall_rp"
    assert const.API_BASE == "https://rhein-pfalz-kreis.abfall-app.net/api"
    assert const.TENANT_TOKEN == "QnR5xtLrtoJE2W262LowlNCogHEynISS"  # noqa: S105
    assert const.FIREBASE_SENDER_ID == "1051701371513"
    assert const.EVENT_DISRUPTION == "abfall_rp_disruption"
    assert const.DEFAULT_UPDATE_INTERVAL_HOURS == 24
    assert const.signal_disruption("e1") == "abfall_rp_disruption_e1"
    assert const.CATEGORY_ICONS["restabfall"].startswith("mdi:")
```

- [ ] **Step 3: Run test to verify it fails**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_const.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'custom_components'`.

- [ ] **Step 4: Create the package files**

`custom_components/abfall_rp/const.py`:

```python
# custom_components/abfall_rp/const.py
"""Constants for the abfall_rp integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "abfall_rp"
PLATFORMS: list[Platform] = [Platform.CALENDAR, Platform.EVENT, Platform.SENSOR]

# Backend (SCRAPP / DevLabor, tenant "rhein-pfalz-kreis").
API_BASE = "https://rhein-pfalz-kreis.abfall-app.net/api"
# App-embedded tenant constant shipped to every app install, not a user secret.
TENANT_TOKEN = "QnR5xtLrtoJE2W262LowlNCogHEynISS"  # noqa: S105

# Firebase / FCM (app-wide values, extracted from the official app).
FIREBASE_PROJECT_ID = "scrapp-app"
FIREBASE_SENDER_ID = "1051701371513"
FIREBASE_APP_ID = "1:1051701371513:android:bbcb1c65829272f119aaa8"
FIREBASE_API_KEY = "AIzaSyDRc87IWsYN4m0fuR_wsX_Fmuc2kurAPgU"

# Bus event fired on each incoming push message.
# Payload: {"title", "message", "category", "received_at" (ISO string), "entry_id"}
EVENT_DISRUPTION = "abfall_rp_disruption"

# Repair issue id prefix (suffixed with the entry_id).
ISSUE_PUSH_REGISTRATION = "push_registration_failed"

# Config-entry data keys.
CONF_CITY_ID = "city_id"
CONF_CITY_NAME = "city_name"
CONF_DISTRICT_ID = "district_id"
CONF_DISTRICT_NAME = "district_name"
CONF_STREET_ID = "street_id"  # None for districts without streets
CONF_STREET_NAME = "street_name"

# Options keys.
CONF_UPDATE_INTERVAL_HOURS = "update_interval_hours"
CONF_PUSH_ENABLED = "push_enabled"
DEFAULT_UPDATE_INTERVAL_HOURS = 24
DEFAULT_PUSH_ENABLED = True

# Category slug -> MDI icon for the "next collection" sensors.
CATEGORY_ICONS: dict[str, str] = {
    "restabfall": "mdi:trash-can",
    "altpapier": "mdi:newspaper-variant-multiple",
    "gelber-sack": "mdi:recycle",
    "bioabfall": "mdi:leaf",
    "altglas": "mdi:bottle-wine",
    "hecken-und-baumschnitt": "mdi:tree",
    "schadstoffmobil": "mdi:biohazard",
}
DEFAULT_CATEGORY_ICON = "mdi:delete"


def signal_disruption(entry_id: str) -> str:
    """Return the dispatcher signal name for push messages of one entry."""
    return f"{DOMAIN}_disruption_{entry_id}"
```

`custom_components/abfall_rp/__init__.py` (minimal for now; extended in Tasks 5 and 8):

```python
# custom_components/abfall_rp/__init__.py
"""The abfall_rp integration."""

from __future__ import annotations

import logging

_LOGGER = logging.getLogger(__name__)
```

`custom_components/abfall_rp/manifest.json`:

```json
{
  "domain": "abfall_rp",
  "name": "Abfall Rhein-Pfalz-Kreis",
  "codeowners": ["@mpw1337"],
  "config_flow": true,
  "documentation": "https://github.com/mpw1337/ha-abfall-rp",
  "integration_type": "service",
  "iot_class": "cloud_push",
  "issue_tracker": "https://github.com/mpw1337/ha-abfall-rp/issues",
  "requirements": ["firebase-messaging>=0.4.5"],
  "version": "0.1.0"
}
```

- [ ] **Step 5: Create repo support files**

`.ruff.toml`: `cp ../ha-development/.ruff.toml .ruff.toml` (do not edit).

`hacs.json`:

```json
{
  "name": "Abfall Rhein-Pfalz-Kreis",
  "homeassistant": "2026.9.0",
  "hacs": "2.0.5"
}
```

`pyproject.toml` (ruff lives in `.ruff.toml`, not here):

```toml
[project]
name = "abfall_rp"
version = "0.1.0"
requires-python = ">=3.14.2"

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]

[tool.coverage.run]
source = ["custom_components.abfall_rp"]
```

`requirements.txt`:

```
homeassistant==2026.9.0
pytest-homeassistant-custom-component==0.13.363
firebase-messaging>=0.4.5
```

`scripts/setup`:

```bash
#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
uv venv --python 3.14
uv pip install -r requirements.txt
```

`scripts/develop` (HA discovers `custom_components` through `PYTHONPATH`, no symlink needed):

```bash
#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
if [[ ! -d "${PWD}/config" ]]; then
    mkdir -p "${PWD}/config"
    .venv/bin/hass --config "${PWD}/config" --script ensure_config
fi
export PYTHONPATH="${PYTHONPATH}:${PWD}"
.venv/bin/hass --config "${PWD}/config" --debug
```

`config/configuration.yaml` (mirror the sister repo: no `default_config:` because `go2rtc` needs the HA-OS binary):

```yaml
# Minimal dev replacement for default_config (excludes go2rtc).
config:
history:
logbook:
recorder:
person:
sun:
zone:
network:
webhook:
system_health:
frontend:
logger:
  default: info
  logs:
    custom_components.abfall_rp: debug
    firebase_messaging: debug
```

`.github/workflows/validate.yml` (copy of the sister repo's; hassfest, HACS, ruff, pytest):

```yaml
name: Validate

on:
  push:
    branches: [main]
  pull_request:
  schedule:
    - cron: "0 4 * * 1"
  workflow_dispatch:

jobs:
  hassfest:
    name: hassfest
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: home-assistant/actions/hassfest@master

  hacs:
    name: HACS
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: hacs/action@main
        with:
          category: integration
          ignore: brands

  ruff:
    name: ruff
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v9.0.0
      - run: uvx ruff@0.16.2 check .
      - run: uvx ruff@0.16.2 format --check .

  tests:
    name: pytest
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v9.0.0
      - run: uv venv --python 3.14
      - run: uv pip install -r requirements.txt
      - run: PYTHONPATH=$PWD .venv/bin/pytest
```

`README.md`:

```markdown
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
```

`chmod +x scripts/develop scripts/setup`.

`tests/__init__.py`: one line, `"""Tests for the abfall_rp integration."""` (makes `from .conftest import …` work and satisfies D104).

`tests/conftest.py`:

```python
# tests/conftest.py
"""Shared fixtures for the abfall_rp tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest_plugins = "pytest_homeassistant_custom_component"

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):  # noqa: ARG001 - requesting the fixture is the whole effect
    """Enable loading of the custom component for every test."""
    yield


def load_fixture_json(name: str) -> Any:
    """Return parsed JSON from tests/fixtures/<name>.json."""
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
```

- [ ] **Step 6: Install and run the test**

Run: `uv pip install -r requirements.txt && PYTHONPATH=$PWD .venv/bin/pytest tests/test_const.py -v`
Expected: PASS.

- [ ] **Step 7: Lint and commit**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .   # or: uvx ruff@0.16.2 …
git add -A
git commit -m "feat(abfall_rp): scaffold integration package, constants and tooling"
```

---

### Task 2: `api.py` — backend client and data models

**Files:**
- Create: `custom_components/abfall_rp/api.py`
- Create fixtures: `tests/fixtures/cities.json`, `districts.json`, `district_759_streets.json`, `street_3696_tours.json`, `tours_districts.json`, `settings.json` (trimmed real responses from 2026-09-03; content below)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `const.API_BASE`, `const.TENANT_TOKEN`.
- Produces:
  - Frozen dataclasses: `City(id: int, name: str)`, `District(id: int, city_id: int, name: str, postcode: str, streets_count: int)`, `Street(id: int, district_id: int, name: str)`, `Category(slug: str, title: str, color: str)`, `CollectionEvent(start: datetime, end: datetime | None, all_day: bool, category: Category, location: str | None, tour_id: int, tour_title: str)`.
  - `class ScrappApiError(Exception)`, `class ScrappAuthError(ScrappApiError)`.
  - Pure functions: `parse_backend_datetime(raw: str) -> datetime`, `tours_to_events(tours: list[dict]) -> list[CollectionEvent]` (sorted by start).
  - `class ScrappApiClient(session: aiohttp.ClientSession)` with:
    - `async def get_cities(self) -> list[City]`
    - `async def get_districts(self, city_id: int) -> list[District]`
    - `async def get_streets(self, district_id: int) -> list[Street]`
    - `async def get_collection_events(self, district_id: int, street_id: int | None) -> list[CollectionEvent]`
    - `async def get_is_maintenance(self) -> bool`
    - `async def register_push_device(self, device_token: str, *, language: str = "de") -> None`

- [ ] **Step 1: Create the fixtures**

`tests/fixtures/cities.json`:

```json
{"data": [{"id": 60, "name": "Bobenheim-Roxheim"}, {"id": 84, "name": "Schifferstadt"}],
 "links": {"first": null, "last": null, "prev": null, "next": null},
 "meta": {"current_page": 1, "from": 1, "last_page": 1, "per_page": 20, "to": 2, "total": -1}}
```

`tests/fixtures/districts.json` (response of `districts?include=streetsCount&limit=-1`):

```json
{"data": [
  {"id": 724, "city_id": 60, "postcode": "67240", "name": "Bobenheim-Roxheim", "streets_count": 0},
  {"id": 759, "city_id": 84, "postcode": "67105", "name": "Schifferstadt", "streets_count": 239}],
 "links": {"first": null, "last": null, "prev": null, "next": null},
 "meta": {"current_page": 1, "from": 1, "last_page": 1, "per_page": 20, "to": 2, "total": -1}}
```

`tests/fixtures/district_759_streets.json` (response of `districts/759?include=streets` — bare object):

```json
{"id": 759, "city_id": 84, "postcode": "67105", "name": "Schifferstadt",
 "streets": [{"id": 3696, "district_id": 759, "name": "Adelheid-Braun-Straße"},
             {"id": 3697, "district_id": 759, "name": "Akazienweg"}]}
```

`tests/fixtures/street_3696_tours.json` (response of `streets/3696?include=tours.dates,tours.categories` — bare object, dates trimmed):

```json
{"id": 3696, "district_id": 759, "name": "Adelheid-Braun-Straße", "tours": [
  {"id": 949, "object_no": "Schifferstadt_Schadstoffmobil", "title": "Tour Schifferstadt - Schadstoffmobil",
   "have_time": 1, "is_valid": true, "validation_errors": null,
   "dates": [
     {"id": 18649, "tour_id": 949, "period_id": 5, "start_at": "2026-09-12T06:00:00.000000Z", "end_at": "2026-09-12T10:00:00.000000Z", "location": "Parkplatz Wilfried-Dietrich-Halle, Am Sportzentrum"},
     {"id": 18650, "tour_id": 949, "period_id": 5, "start_at": "2026-12-05T07:00:00.000000Z", "end_at": "2026-12-05T11:00:00.000000Z", "location": "Parkplatz Wilfried-Dietrich-Halle, Am Sportzentrum"}],
   "categories": [{"id": 7, "title": "Schadstoffmobil", "slug": "schadstoffmobil", "color": "#e30027", "text_color": "#ffffff", "icon_url": "https://rhein-pfalz-kreis.abfall-app.net/tenancy/assets/6/conversions/x-thumb.jpg"}]},
  {"id": 1515, "object_no": "4_2026_Restabfall", "title": "Tour 4 - 2026 - Restabfall",
   "have_time": 0, "is_valid": false, "validation_errors": null,
   "dates": [
     {"id": 17105, "tour_id": 1515, "period_id": 5, "start_at": "2026-01-09T05:00:00.000000Z", "end_at": null, "location": null},
     {"id": 17155, "tour_id": 1515, "period_id": 5, "start_at": "2026-01-22T05:00:00.000000Z", "end_at": null, "location": null}],
   "categories": [{"id": 1, "title": "Restabfall", "slug": "restabfall", "color": "#717b81", "text_color": "#ffffff", "icon_url": "https://rhein-pfalz-kreis.abfall-app.net/tenancy/assets/57/conversions/Restabfall-thumb.jpg"}]}
 ]}
```

`tests/fixtures/tours_districts.json` (response of `tours?include=districts,dates,categories&limit=-1`, trimmed to three tours; 1528 and 928 are bound to district 724, 1515 to 759/765):

```json
{"data": [
  {"id": 1528, "object_no": "6_2026_Restabfall", "title": "Tour 6 - 2026 - Restabfall", "have_time": 0, "is_valid": false, "validation_errors": null,
   "districts": [{"id": 735, "city_id": 71, "postcode": "67259", "name": "Beindersheim"}, {"id": 724, "city_id": 60, "postcode": "67240", "name": "Bobenheim-Roxheim"}],
   "dates": [{"id": 18495, "tour_id": 1528, "period_id": 5, "start_at": "2026-12-29T05:00:00.000000Z", "end_at": null, "location": null},
             {"id": 18545, "tour_id": 1528, "period_id": 6, "start_at": "2027-01-11T05:00:00.000000Z", "end_at": null, "location": null}],
   "categories": [{"id": 1, "title": "Restabfall", "slug": "restabfall", "color": "#717b81", "text_color": "#ffffff", "icon_url": null}]},
  {"id": 928, "object_no": "Bobenheim-Roxheim_Schadstoffmobil", "title": "Tour Bobenheim-Roxheim - Schadstoffmobil", "have_time": 1, "is_valid": true, "validation_errors": null,
   "districts": [{"id": 724, "city_id": 60, "postcode": "67240", "name": "Bobenheim-Roxheim"}],
   "dates": [{"id": 18582, "tour_id": 928, "period_id": 5, "start_at": "2026-11-21T07:00:00.000000Z", "end_at": "2026-11-21T09:30:00.000000Z", "location": "Parkplatz Rathaus, Roxheimer Straße"}],
   "categories": [{"id": 7, "title": "Schadstoffmobil", "slug": "schadstoffmobil", "color": "#e30027", "text_color": "#ffffff", "icon_url": null}]},
  {"id": 1515, "object_no": "4_2026_Restabfall", "title": "Tour 4 - 2026 - Restabfall", "have_time": 0, "is_valid": false, "validation_errors": null,
   "districts": [{"id": 765, "city_id": 94, "postcode": "67105", "name": "Schifferstadt Bezirke I bis IV"}, {"id": 759, "city_id": 84, "postcode": "67105", "name": "Schifferstadt"}],
   "dates": [{"id": 18535, "tour_id": 1515, "period_id": 6, "start_at": "2027-01-08T05:00:00.000000Z", "end_at": null, "location": null}],
   "categories": [{"id": 1, "title": "Restabfall", "slug": "restabfall", "color": "#717b81", "text_color": "#ffffff", "icon_url": null}]}
 ],
 "links": {"first": null, "last": null, "prev": null, "next": null},
 "meta": {"current_page": 1, "from": 1, "last_page": 1, "per_page": 20, "to": 3, "total": -1}}
```

`tests/fixtures/settings.json`:

```json
{"data": [{"id": 1, "key": "hazardous_name", "value": null}, {"id": 2, "key": "is_maintenance", "value": "0"}],
 "links": {"first": null, "last": null, "prev": null, "next": null},
 "meta": {"current_page": 1, "from": 1, "last_page": 1, "per_page": 20, "to": 2, "total": -1}}
```

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_api.py
"""Tests for the SCRAPP backend client."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.abfall_rp.api import (
    ScrappApiClient,
    ScrappApiError,
    ScrappAuthError,
    tours_to_events,
)
from custom_components.abfall_rp.const import API_BASE, TENANT_TOKEN

from .conftest import load_fixture_json

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from pytest_homeassistant_custom_component.test_util.aiohttp import (
        AiohttpClientMocker,
    )

TOKEN = {"tenant_token": TENANT_TOKEN}


@pytest.fixture
async def client(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,  # noqa: ARG001 - must patch before the session exists
) -> ScrappApiClient:
    """Client on HA's shared session, created after aioclient_mock is active."""
    return ScrappApiClient(async_get_clientsession(hass))


async def test_get_cities_parses_envelope(client, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(
        f"{API_BASE}/cities",
        params={**TOKEN, "limit": "-1"},
        json=load_fixture_json("cities"),
    )
    cities = await client.get_cities()
    assert [(c.id, c.name) for c in cities] == [
        (60, "Bobenheim-Roxheim"),
        (84, "Schifferstadt"),
    ]


async def test_get_districts_filters_client_side_and_reads_streets_count(
    client, aioclient_mock: AiohttpClientMocker
):
    aioclient_mock.get(
        f"{API_BASE}/districts",
        params={**TOKEN, "limit": "-1", "include": "streetsCount"},
        json=load_fixture_json("districts"),
    )
    assert [(d.id, d.streets_count) for d in await client.get_districts(84)] == [
        (759, 239)
    ]
    assert [(d.id, d.streets_count) for d in await client.get_districts(60)] == [
        (724, 0)
    ]


async def test_get_streets_uses_single_district_resource(
    client, aioclient_mock: AiohttpClientMocker
):
    aioclient_mock.get(
        f"{API_BASE}/districts/759",
        params={**TOKEN, "include": "streets"},
        json=load_fixture_json("district_759_streets"),
    )
    streets = await client.get_streets(759)
    assert [(s.id, s.district_id, s.name) for s in streets] == [
        (3696, 759, "Adelheid-Braun-Straße"),
        (3697, 759, "Akazienweg"),
    ]


async def test_events_for_street_address(client, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(
        f"{API_BASE}/streets/3696",
        params={**TOKEN, "include": "tours.dates,tours.categories"},
        json=load_fixture_json("street_3696_tours"),
    )
    events = await client.get_collection_events(759, 3696)
    assert len(events) == 4
    assert [e.start for e in events] == sorted(e.start for e in events)
    rest = [e for e in events if e.category.slug == "restabfall"]
    assert rest[0].all_day is True
    assert rest[0].end is None
    assert rest[0].start.tzinfo is not None
    assert rest[0].start.isoformat() == "2026-01-09T05:00:00+00:00"
    hazmat = next(e for e in events if e.category.slug == "schadstoffmobil")
    assert hazmat.all_day is False
    assert hazmat.end is not None
    assert hazmat.location == "Parkplatz Wilfried-Dietrich-Halle, Am Sportzentrum"
    assert hazmat.category.color == "#e30027"


async def test_events_for_district_address_filters_bound_tours(
    client, aioclient_mock: AiohttpClientMocker
):
    aioclient_mock.get(
        f"{API_BASE}/tours",
        params={**TOKEN, "limit": "-1", "include": "districts,dates,categories"},
        json=load_fixture_json("tours_districts"),
    )
    events = await client.get_collection_events(724, None)
    assert {e.tour_id for e in events} == {1528, 928}
    assert len(events) == 3


def test_tours_to_events_without_category_falls_back():
    tour = {
        "id": 1,
        "title": "T",
        "have_time": 0,
        "categories": [],
        "dates": [
            {"start_at": "2026-05-01T04:00:00.000000Z", "end_at": None, "location": ""}
        ],
    }
    events = tours_to_events([tour])
    assert events[0].category.slug == "abfuhr"
    assert events[0].location is None


async def test_403_raises_auth_error(client, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(
        f"{API_BASE}/cities",
        params={**TOKEN, "limit": "-1"},
        status=HTTPStatus.FORBIDDEN,
        text="Forbidden",
    )
    with pytest.raises(ScrappAuthError):
        await client.get_cities()


async def test_html_body_raises_api_error(client, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(
        f"{API_BASE}/cities",
        params={**TOKEN, "limit": "-1"},
        text='<!doctype html><html lang="de"></html>',
    )
    with pytest.raises(ScrappApiError, match="expected JSON"):
        await client.get_cities()


async def test_error_envelope_raises_api_error(
    client, aioclient_mock: AiohttpClientMocker
):
    aioclient_mock.get(
        f"{API_BASE}/tours/999999",
        params={**TOKEN, "include": "dates"},
        status=HTTPStatus.BAD_REQUEST,
        json={
            "error": True,
            "message": "No query results for model [App\\Models\\Tour] 999999",
        },
    )
    with pytest.raises(ScrappApiError, match="No query results"):
        await client._get_one("tours/999999", include="dates")


async def test_is_maintenance(client, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(
        f"{API_BASE}/settings",
        params={**TOKEN, "limit": "-1"},
        json=load_fixture_json("settings"),
    )
    assert await client.get_is_maintenance() is False
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        f"{API_BASE}/settings",
        params={**TOKEN, "limit": "-1"},
        json={"data": [{"id": 2, "key": "is_maintenance", "value": "1"}]},
    )
    assert await client.get_is_maintenance() is True


async def test_register_push_device_posts_payload(
    client, aioclient_mock: AiohttpClientMocker
):
    aioclient_mock.post(f"{API_BASE}/push_devices", params=TOKEN, json={"id": 1})
    await client.register_push_device("FCMTOKEN123")
    assert aioclient_mock.call_count == 1
    method, url, data, _headers = aioclient_mock.mock_calls[0]
    assert method == "POST"
    assert url.query["tenant_token"] == TENANT_TOKEN
    assert data == {
        "device_token": "FCMTOKEN123",
        "push_service": "fcm",
        "platform": "android",
        "language": "de",
        "locale": "de",
        "enabled": True,
    }
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_api.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'custom_components.abfall_rp.api'`.

- [ ] **Step 4: Implement `api.py`**

```python
# custom_components/abfall_rp/api.py
"""HTTP client for the SCRAPP waste-collection backend (tenant rhein-pfalz-kreis)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from http import HTTPStatus
from typing import Any

import aiohttp

from .const import API_BASE, TENANT_TOKEN

_TIMEOUT = aiohttp.ClientTimeout(total=60)
_FALLBACK_CATEGORY = ("abfuhr", "Abfuhr", "#888888")


@dataclass(slots=True, frozen=True)
class City:
    """A municipality from `GET /cities`."""

    id: int
    name: str


@dataclass(slots=True, frozen=True)
class District:
    """An Ortsteil from `GET /districts?include=streetsCount`.

    `streets_count > 0` means tours are bound per street (only Schifferstadt in
    this tenant); otherwise tours are bound to the district itself.
    """

    id: int
    city_id: int
    name: str
    postcode: str
    streets_count: int


@dataclass(slots=True, frozen=True)
class Street:
    """A street from `GET /districts/{id}?include=streets`."""

    id: int
    district_id: int
    name: str


@dataclass(slots=True, frozen=True)
class Category:
    """A waste category (tour category)."""

    slug: str
    title: str
    color: str


@dataclass(slots=True, frozen=True)
class CollectionEvent:
    """One collection date, normalised from a backend TourDate."""

    start: datetime
    end: datetime | None
    all_day: bool
    category: Category
    location: str | None
    tour_id: int
    tour_title: str


class ScrappApiError(Exception):
    """The backend returned an error or an unexpected payload."""


class ScrappAuthError(ScrappApiError):
    """The tenant_token was rejected (HTTP 403)."""


def parse_backend_datetime(raw: str) -> datetime:
    """Parse `2026-01-09T05:00:00.000000Z` into an aware UTC datetime."""
    return datetime.fromisoformat(raw)


def tours_to_events(tours: list[dict[str, Any]]) -> list[CollectionEvent]:
    """Flatten tour dicts (with `dates` and `categories`) into start-sorted events."""
    events: list[CollectionEvent] = []
    for tour in tours:
        categories = tour.get("categories") or []
        if categories:
            first = categories[0]
            category = Category(
                slug=first["slug"],
                title=first["title"],
                color=first.get("color") or _FALLBACK_CATEGORY[2],
            )
        else:
            category = Category(*_FALLBACK_CATEGORY)
        all_day = not tour.get("have_time")
        for date in tour.get("dates") or []:
            end_raw = date.get("end_at")
            events.append(
                CollectionEvent(
                    start=parse_backend_datetime(date["start_at"]),
                    end=parse_backend_datetime(end_raw) if end_raw else None,
                    all_day=all_day,
                    category=category,
                    location=date.get("location") or None,
                    tour_id=tour["id"],
                    tour_title=tour.get("title") or "",
                )
            )
    events.sort(key=lambda event: event.start)
    return events


class ScrappApiClient:
    """Async client for the tenant backend, using HA's shared aiohttp session."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Store the shared session."""
        self._session = session

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        """Send a request with the tenant_token and decode the JSON body."""
        query = {"tenant_token": TENANT_TOKEN, **(params or {})}
        url = f"{API_BASE}/{endpoint}"
        try:
            async with self._session.request(
                method, url, params=query, json=json_body, timeout=_TIMEOUT
            ) as resp:
                status = resp.status
                text = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            msg = f"{method} {endpoint}: {err}"
            raise ScrappApiError(msg) from err
        if status == HTTPStatus.FORBIDDEN:
            msg = f"{endpoint}: tenant_token rejected (HTTP 403)"
            raise ScrappAuthError(msg)
        if not text.strip():
            if status >= HTTPStatus.BAD_REQUEST:
                msg = f"{endpoint}: HTTP {status} with empty body"
                raise ScrappApiError(msg)
            return None
        try:
            body = json.loads(text)
        except ValueError as err:
            msg = (
                f"{endpoint}: expected JSON, got non-JSON body "
                f"(HTTP {status}, {len(text)} bytes)"
            )
            raise ScrappApiError(msg) from err
        if isinstance(body, dict) and body.get("error"):
            msg = f"{endpoint}: {body.get('message')} (HTTP {status})"
            raise ScrappApiError(msg)
        if status >= HTTPStatus.BAD_REQUEST:
            msg = f"{endpoint}: HTTP {status}: {text[:200]}"
            raise ScrappApiError(msg)
        return body

    async def _get_list(self, endpoint: str, **params: str) -> list[dict[str, Any]]:
        """GET a list endpoint (`{"data": [...]}` envelope) with `limit=-1`."""
        body = await self._request("GET", endpoint, params={"limit": "-1", **params})
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            msg = f"{endpoint}: response has no data list"
            raise ScrappApiError(msg)
        return data

    async def _get_one(self, endpoint: str, **params: str) -> dict[str, Any]:
        """GET a single resource (returned bare, without envelope)."""
        body = await self._request("GET", endpoint, params=params)
        if not isinstance(body, dict) or "id" not in body:
            msg = f"{endpoint}: response is not a single resource"
            raise ScrappApiError(msg)
        return body

    async def get_cities(self) -> list[City]:
        """Return all municipalities."""
        rows = await self._get_list("cities")
        return [City(id=row["id"], name=row["name"]) for row in rows]

    async def get_districts(self, city_id: int) -> list[District]:
        """Return the districts of one city (filtered client-side)."""
        rows = await self._get_list("districts", include="streetsCount")
        return [
            District(
                id=row["id"],
                city_id=row["city_id"],
                name=row["name"],
                postcode=str(row.get("postcode") or ""),
                streets_count=int(row.get("streets_count") or 0),
            )
            for row in rows
            if row.get("city_id") == city_id
        ]

    async def get_streets(self, district_id: int) -> list[Street]:
        """Return the streets of one district (empty for most districts)."""
        district = await self._get_one(f"districts/{district_id}", include="streets")
        return [
            Street(id=row["id"], district_id=district_id, name=row["name"])
            for row in district.get("streets") or []
        ]

    async def get_collection_events(
        self, district_id: int, street_id: int | None
    ) -> list[CollectionEvent]:
        """Resolve the address to its current tours and flatten their dates."""
        if street_id is not None:
            street = await self._get_one(
                f"streets/{street_id}", include="tours.dates,tours.categories"
            )
            tours = street.get("tours") or []
        else:
            rows = await self._get_list("tours", include="districts,dates,categories")
            tours = [
                tour
                for tour in rows
                if any(d.get("id") == district_id for d in tour.get("districts") or [])
            ]
        return tours_to_events(tours)

    async def get_is_maintenance(self) -> bool:
        """Return True if the backend flags itself as under maintenance."""
        rows = await self._get_list("settings")
        for row in rows:
            if row.get("key") == "is_maintenance":
                return str(row.get("value")).lower() in ("1", "true")
        return False

    async def register_push_device(
        self, device_token: str, *, language: str = "de"
    ) -> None:
        """Register an FCM device token with the backend so it receives pushes."""
        payload = {
            "device_token": device_token,
            "push_service": "fcm",
            "platform": "android",
            "language": language,
            "locale": language,
            "enabled": True,
        }
        await self._request("POST", "push_devices", json_body=payload)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_api.py -v`
Expected: PASS (11 tests).

- [ ] **Step 6: Lint and commit**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format .
git add custom_components/abfall_rp/api.py tests/test_api.py tests/fixtures
git commit -m "feat(abfall_rp): backend client, data models and fixtures"
```

---

### Task 3: `coordinator.py` — calendar data coordinator

**Files:**
- Create: `custom_components/abfall_rp/coordinator.py`
- Test: `tests/test_coordinator.py`

**Interfaces:**
- Consumes: `ScrappApiClient.get_collection_events`, `ScrappApiClient.get_is_maintenance`, `CollectionEvent`, `Category`, `ScrappApiError`, `ScrappAuthError`, conf keys.
- Produces:
  - `event_end(event: CollectionEvent) -> datetime` — `event.end` if set; for all-day events the start of the next local day; otherwise `start + 1 h`.
  - `class AbfallCalendarCoordinator(DataUpdateCoordinator[list[CollectionEvent]])`, constructor `(hass, entry: ConfigEntry, api: ScrappApiClient)`; reads `CONF_DISTRICT_ID`, `CONF_STREET_ID` from `entry.data` and the interval from `entry.options`. `data` is the start-sorted event list.
  - `categories() -> dict[str, Category]` (slug → category, insertion order = first appearance).
  - `next_event_for(slug: str) -> CollectionEvent | None` — earliest event of that category whose `event_end` is still in the future.
  - `next_event() -> CollectionEvent | None` — earliest such event across all categories.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_coordinator.py
"""Tests for the calendar coordinator."""

from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.abfall_rp.api import (
    Category,
    CollectionEvent,
    ScrappApiError,
    ScrappAuthError,
)
from custom_components.abfall_rp.const import CONF_DISTRICT_ID, CONF_STREET_ID, DOMAIN
from custom_components.abfall_rp.coordinator import AbfallCalendarCoordinator, event_end

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

REST = Category("restabfall", "Restabfall", "#717b81")
PAPER = Category("altpapier", "Altpapier", "#007dc0")


def _event(category, start, *, all_day=True):
    return CollectionEvent(
        start=start,
        end=None if all_day else start + timedelta(hours=2),
        all_day=all_day,
        category=category,
        location=None,
        tour_id=1,
        tour_title="Tour",
    )


def _entry(street_id=None):
    return MockConfigEntry(
        domain=DOMAIN, data={CONF_DISTRICT_ID: 724, CONF_STREET_ID: street_id}
    )


async def test_refresh_passes_address_and_sorts_categories(hass: HomeAssistant):
    now = dt_util.utcnow()
    api = AsyncMock()
    api.get_collection_events.return_value = [
        _event(REST, now - timedelta(days=2)),
        _event(PAPER, now + timedelta(days=1)),
        _event(REST, now + timedelta(days=3)),
        _event(REST, now + timedelta(days=17)),
    ]
    entry = _entry(street_id=3696)
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()

    api.get_collection_events.assert_awaited_once_with(724, 3696)
    assert coordinator.last_update_success is True
    assert list(coordinator.categories()) == ["restabfall", "altpapier"]
    assert coordinator.next_event_for("restabfall").start == now + timedelta(days=3)
    assert coordinator.next_event().category is PAPER
    assert coordinator.next_event_for("bioabfall") is None


async def test_all_day_event_counts_until_end_of_local_day(hass: HomeAssistant):
    today_0600 = dt_util.start_of_local_day() + timedelta(hours=6)
    event = _event(REST, dt_util.as_utc(today_0600))
    assert event_end(event) == dt_util.as_utc(
        dt_util.start_of_local_day() + timedelta(days=1)
    )
    api = AsyncMock()
    api.get_collection_events.return_value = [event]
    entry = _entry()
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()
    # Today's collection stays "next" for the whole day, even after 06:00.
    assert coordinator.next_event_for("restabfall") is event


async def test_maintenance_keeps_last_data(hass: HomeAssistant):
    now = dt_util.utcnow()
    api = AsyncMock()
    api.get_collection_events.return_value = [_event(REST, now + timedelta(days=1))]
    entry = _entry()
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()
    assert len(coordinator.data) == 1

    api.get_collection_events.side_effect = ScrappApiError("expected JSON, got HTML")
    api.get_is_maintenance.return_value = True
    await coordinator.async_refresh()
    assert coordinator.last_update_success is True
    assert len(coordinator.data) == 1

    api.get_is_maintenance.return_value = False
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False


async def test_auth_error_fails_update_without_reauth(hass: HomeAssistant):
    api = AsyncMock()
    api.get_collection_events.side_effect = ScrappAuthError("403")
    entry = _entry()
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()
    assert coordinator.last_update_success is False
    assert "tenant_token" in str(coordinator.last_exception)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_coordinator.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `coordinator.py`**

```python
# custom_components/abfall_rp/coordinator.py
"""Daily coordinator that resolves the address to its collection schedule."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    Category,
    CollectionEvent,
    ScrappApiClient,
    ScrappApiError,
    ScrappAuthError,
)
from .const import (
    CONF_DISTRICT_ID,
    CONF_STREET_ID,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

_TIMED_EVENT_FALLBACK_DURATION = timedelta(hours=1)


def event_end(event: CollectionEvent) -> datetime:
    """Return when an event stops being 'upcoming' (aware datetime)."""
    if event.end is not None:
        return event.end
    if event.all_day:
        local_day = dt_util.as_local(event.start).date()
        return dt_util.as_utc(dt_util.start_of_local_day(local_day + timedelta(days=1)))
    return event.start + _TIMED_EVENT_FALLBACK_DURATION


class AbfallCalendarCoordinator(DataUpdateCoordinator[list[CollectionEvent]]):
    """Fetch and hold the list of collection events for one address."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, api: ScrappApiClient
    ) -> None:
        """Read the address and interval from the entry."""
        hours = entry.options.get(
            CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(hours=hours),
        )
        self._api = api
        self._district_id: int = entry.data[CONF_DISTRICT_ID]
        self._street_id: int | None = entry.data.get(CONF_STREET_ID)

    async def _async_update_data(self) -> list[CollectionEvent]:
        """Fetch the schedule; keep old data while the backend is in maintenance."""
        try:
            return await self._api.get_collection_events(
                self._district_id, self._street_id
            )
        except ScrappAuthError as err:
            msg = (
                "tenant_token ungültig (HTTP 403) - ein Update der Abfall-App könnte "
                "den Token geändert haben; TENANT_TOKEN in const.py prüfen"
            )
            raise UpdateFailed(msg) from err
        except ScrappApiError as err:
            if self.data is not None and await self._is_maintenance():
                _LOGGER.warning(
                    "Abfall-Backend im Wartungsmodus (is_maintenance=1); "
                    "behalte letzte Termine"
                )
                return self.data
            raise UpdateFailed(str(err)) from err

    async def _is_maintenance(self) -> bool:
        """Ask the settings endpoint; treat its own failure as 'not maintenance'."""
        try:
            return await self._api.get_is_maintenance()
        except ScrappApiError:
            return False

    def categories(self) -> dict[str, Category]:
        """Return slug -> category in order of first appearance."""
        result: dict[str, Category] = {}
        for event in self.data or []:
            result.setdefault(event.category.slug, event.category)
        return result

    def _upcoming(self) -> list[CollectionEvent]:
        now = dt_util.utcnow()
        return [event for event in self.data or [] if event_end(event) > now]

    def next_event_for(self, slug: str) -> CollectionEvent | None:
        """Return the next upcoming event of one category."""
        for event in self._upcoming():
            if event.category.slug == slug:
                return event
        return None

    def next_event(self) -> CollectionEvent | None:
        """Return the next upcoming event of any category."""
        upcoming = self._upcoming()
        return upcoming[0] if upcoming else None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_coordinator.py -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Lint and commit**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format .
git add custom_components/abfall_rp/coordinator.py tests/test_coordinator.py
git commit -m "feat(abfall_rp): calendar data coordinator with maintenance fallback"
```

---

### Task 4: `config_flow.py` — cascading setup + options

**Files:**
- Create: `custom_components/abfall_rp/config_flow.py`
- Create: `custom_components/abfall_rp/strings.json`, `translations/de.json`, `translations/en.json`
- Test: `tests/test_config_flow.py`

**Interfaces:**
- Consumes: `ScrappApiClient`, `ScrappApiError`, `City`, `District`, `Street`, all `CONF_*`, `DEFAULT_*`.
- Produces: `class AbfallConfigFlow(ConfigFlow, domain=DOMAIN)` with `async_step_user` (city), `async_step_district`, `async_step_street` (only when `district.streets_count > 0`). Entry: `title` = `"<district>, <street>"` or `"<postcode> <district>"`; `unique_id` = `f"{district_id}-{street_id or 0}"`; `data` = `{CONF_CITY_ID, CONF_CITY_NAME, CONF_DISTRICT_ID, CONF_DISTRICT_NAME, CONF_STREET_ID (int | None), CONF_STREET_NAME (str | None)}`. `AbfallOptionsFlow(OptionsFlowWithReload)` with `CONF_UPDATE_INTERVAL_HOURS` (int 1–168) and `CONF_PUSH_ENABLED` (bool); reload is automatic, so `__init__.py` must **not** register an update listener.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config_flow.py
"""Tests for the config and options flows."""

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.abfall_rp.api import City, District, ScrappApiError, Street
from custom_components.abfall_rp.const import (
    CONF_CITY_ID,
    CONF_DISTRICT_ID,
    CONF_PUSH_ENABLED,
    CONF_STREET_ID,
    CONF_STREET_NAME,
    CONF_UPDATE_INTERVAL_HOURS,
    DOMAIN,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CITIES = [City(60, "Bobenheim-Roxheim"), City(84, "Schifferstadt")]
DISTRICTS = {
    60: [District(724, 60, "Bobenheim-Roxheim", "67240", 0)],
    84: [District(759, 84, "Schifferstadt", "67105", 239)],
}
STREETS = [Street(3696, 759, "Adelheid-Braun-Straße"), Street(3697, 759, "Akazienweg")]


@pytest.fixture
def api():
    api = AsyncMock()
    api.get_cities.return_value = CITIES
    api.get_districts.side_effect = lambda city_id: DISTRICTS[city_id]
    api.get_streets.return_value = STREETS
    with (
        patch(
            "custom_components.abfall_rp.config_flow.ScrappApiClient", return_value=api
        ),
        patch("custom_components.abfall_rp.async_setup_entry", return_value=True),
    ):
        yield api


async def test_district_without_streets_skips_street_step(hass: HomeAssistant, api):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CITY_ID: "60"}
    )
    assert result["step_id"] == "district"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DISTRICT_ID: "724"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "67240 Bobenheim-Roxheim"
    assert result["data"][CONF_DISTRICT_ID] == 724
    assert result["data"][CONF_STREET_ID] is None
    assert result["result"].unique_id == "724-0"
    api.get_streets.assert_not_awaited()


@pytest.mark.usefixtures("api")
async def test_district_with_streets_asks_for_street(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CITY_ID: "84"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DISTRICT_ID: "759"}
    )
    assert result["step_id"] == "street"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_STREET_ID: "3697"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Schifferstadt, Akazienweg"
    assert result["data"][CONF_STREET_ID] == 3697
    assert result["data"][CONF_STREET_NAME] == "Akazienweg"
    assert result["result"].unique_id == "759-3697"


@pytest.mark.usefixtures("api")
async def test_duplicate_address_aborts(hass: HomeAssistant):
    MockConfigEntry(domain=DOMAIN, unique_id="724-0", data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CITY_ID: "60"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DISTRICT_ID: "724"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_backend_error_aborts_with_cannot_connect(hass: HomeAssistant, api):
    api.get_cities.side_effect = ScrappApiError("expected JSON")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


@pytest.mark.usefixtures("api")
async def test_options_flow_roundtrip(hass: HomeAssistant):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="724-0", data={CONF_DISTRICT_ID: 724}
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_UPDATE_INTERVAL_HOURS: 12, CONF_PUSH_ENABLED: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_UPDATE_INTERVAL_HOURS: 12, CONF_PUSH_ENABLED: False}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_config_flow.py -v`
Expected: FAIL (`ModuleNotFoundError` / flow handler not found).

- [ ] **Step 3: Implement `config_flow.py`**

```python
# custom_components/abfall_rp/config_flow.py
"""Config flow: city -> district -> (street, only where the district has streets)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .api import City, District, ScrappApiClient, ScrappApiError, Street
from .const import (
    CONF_CITY_ID,
    CONF_CITY_NAME,
    CONF_DISTRICT_ID,
    CONF_DISTRICT_NAME,
    CONF_PUSH_ENABLED,
    CONF_STREET_ID,
    CONF_STREET_NAME,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_PUSH_ENABLED,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    DOMAIN,
)

_MAX_INTERVAL_HOURS = 168


def _dropdown(key: str, options: dict[str, str]) -> vol.Schema:
    """Build a one-field schema with a sorted dropdown."""
    return vol.Schema(
        {
            vol.Required(key): SelectSelector(
                SelectSelectorConfig(
                    options=[
                        SelectOptionDict(value=value, label=label)
                        for value, label in options.items()
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                    sort=True,
                )
            )
        }
    )


def _district_label(district: District) -> str:
    return f"{district.postcode} {district.name}".strip()


class AbfallConfigFlow(ConfigFlow, domain=DOMAIN):
    """Guided address selection."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialise flow state."""
        self._api: ScrappApiClient | None = None
        self._cities: dict[int, City] = {}
        self._districts: dict[int, District] = {}
        self._streets: dict[int, Street] = {}
        self._city: City | None = None
        self._district: District | None = None

    def _client(self) -> ScrappApiClient:
        if self._api is None:
            self._api = ScrappApiClient(async_get_clientsession(self.hass))
        return self._api

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the city."""
        if user_input is not None:
            self._city = self._cities[int(user_input[CONF_CITY_ID])]
            return await self.async_step_district()
        try:
            cities = await self._client().get_cities()
        except ScrappApiError:
            return self.async_abort(reason="cannot_connect")
        self._cities = {city.id: city for city in cities}
        return self.async_show_form(
            step_id="user",
            data_schema=_dropdown(CONF_CITY_ID, {str(c.id): c.name for c in cities}),
        )

    async def async_step_district(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the district; continue to the street step only if it has streets."""
        if self._city is None:
            return self.async_abort(reason="unknown")
        if user_input is not None:
            self._district = self._districts[int(user_input[CONF_DISTRICT_ID])]
            if self._district.streets_count > 0:
                return await self.async_step_street()
            return await self._async_create(street=None)
        try:
            districts = await self._client().get_districts(self._city.id)
        except ScrappApiError:
            return self.async_abort(reason="cannot_connect")
        self._districts = {district.id: district for district in districts}
        return self.async_show_form(
            step_id="district",
            data_schema=_dropdown(
                CONF_DISTRICT_ID, {str(d.id): _district_label(d) for d in districts}
            ),
            description_placeholders={"city": self._city.name},
        )

    async def async_step_street(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the street (Schifferstadt only)."""
        if self._district is None:
            return self.async_abort(reason="unknown")
        if user_input is not None:
            return await self._async_create(
                street=self._streets[int(user_input[CONF_STREET_ID])]
            )
        try:
            streets = await self._client().get_streets(self._district.id)
        except ScrappApiError:
            return self.async_abort(reason="cannot_connect")
        self._streets = {street.id: street for street in streets}
        return self.async_show_form(
            step_id="street",
            data_schema=_dropdown(CONF_STREET_ID, {str(s.id): s.name for s in streets}),
            description_placeholders={"district": self._district.name},
        )

    async def _async_create(self, *, street: Street | None) -> ConfigFlowResult:
        """Set the unique id and create the entry."""
        if self._city is None or self._district is None:
            return self.async_abort(reason="unknown")
        await self.async_set_unique_id(
            f"{self._district.id}-{street.id if street else 0}"
        )
        self._abort_if_unique_id_configured()
        title = (
            f"{self._district.name}, {street.name}"
            if street
            else _district_label(self._district)
        )
        return self.async_create_entry(
            title=title,
            data={
                CONF_CITY_ID: self._city.id,
                CONF_CITY_NAME: self._city.name,
                CONF_DISTRICT_ID: self._district.id,
                CONF_DISTRICT_NAME: self._district.name,
                CONF_STREET_ID: street.id if street else None,
                CONF_STREET_NAME: street.name if street else None,
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:  # noqa: ARG004 - HA signature
        """Return the options flow handler."""
        return AbfallOptionsFlow()


class AbfallOptionsFlow(OptionsFlowWithReload):
    """Update interval and push toggle; the entry reloads automatically on change."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and store the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_UPDATE_INTERVAL_HOURS,
                        default=options.get(
                            CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
                        ),
                    ): vol.All(
                        vol.Coerce(int), vol.Range(min=1, max=_MAX_INTERVAL_HOURS)
                    ),
                    vol.Required(
                        CONF_PUSH_ENABLED,
                        default=options.get(CONF_PUSH_ENABLED, DEFAULT_PUSH_ENABLED),
                    ): bool,
                }
            ),
        )
```

- [ ] **Step 4: Create the translation files**

`custom_components/abfall_rp/translations/de.json`:

```json
{
  "config": {
    "step": {
      "user": {
        "title": "Stadt / Gemeinde wählen",
        "data": { "city_id": "Stadt / Gemeinde" }
      },
      "district": {
        "title": "Ortsteil wählen",
        "description": "Ortsteil in {city}.",
        "data": { "district_id": "Ortsteil" }
      },
      "street": {
        "title": "Straße wählen",
        "description": "In {district} werden die Touren je Straße geführt.",
        "data": { "street_id": "Straße" }
      }
    },
    "abort": {
      "cannot_connect": "Verbindung zum Abfall-Backend fehlgeschlagen.",
      "already_configured": "Diese Adresse ist bereits eingerichtet."
    }
  },
  "options": {
    "step": {
      "init": {
        "title": "Einstellungen",
        "data": {
          "update_interval_hours": "Aktualisierung der Termine (Stunden)",
          "push_enabled": "Push-Meldungen empfangen"
        }
      }
    }
  },
  "issues": {
    "push_registration_failed": {
      "title": "Push-Meldungen: Registrierung fehlgeschlagen",
      "description": "Der FCM-Push-Client konnte nicht gestartet oder beim Abfall-Backend registriert werden ({error}). Die Abfuhrtermine funktionieren weiter; die Integration versucht es automatisch erneut."
    }
  }
}
```

`custom_components/abfall_rp/translations/en.json` and `custom_components/abfall_rp/strings.json` (identical content):

```json
{
  "config": {
    "step": {
      "user": {
        "title": "Choose municipality",
        "data": { "city_id": "Municipality" }
      },
      "district": {
        "title": "Choose district",
        "description": "District in {city}.",
        "data": { "district_id": "District" }
      },
      "street": {
        "title": "Choose street",
        "description": "In {district} tours are managed per street.",
        "data": { "street_id": "Street" }
      }
    },
    "abort": {
      "cannot_connect": "Could not reach the waste-collection backend.",
      "already_configured": "This address is already configured."
    }
  },
  "options": {
    "step": {
      "init": {
        "title": "Settings",
        "data": {
          "update_interval_hours": "Schedule refresh interval (hours)",
          "push_enabled": "Receive push messages"
        }
      }
    }
  },
  "issues": {
    "push_registration_failed": {
      "title": "Push messages: registration failed",
      "description": "The FCM push client could not start or register with the backend ({error}). The collection schedule keeps working; the integration retries automatically."
    }
  }
}
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_config_flow.py -v`
Expected: PASS (5 tests). (`OptionsFlowWithReload` only reloads loaded entries; the test asserts the stored options, not the reload, so an unloaded `MockConfigEntry` is fine.)

- [ ] **Step 6: Lint and commit**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format .
git add custom_components/abfall_rp/config_flow.py custom_components/abfall_rp/strings.json custom_components/abfall_rp/translations tests/test_config_flow.py
git commit -m "feat(abfall_rp): cascading config flow with optional street step and options"
```

---

### Task 5: `calendar.py` + `sensor.py` — entities from the coordinator

Both platforms share the coordinator and the runtime-data shape; a reviewer judges them together.

**Files:**
- Modify: `custom_components/abfall_rp/__init__.py` (add `AbfallRuntimeData`, `AbfallConfigEntry`, `device_info()`; setup/unload come in Task 8)
- Create: `custom_components/abfall_rp/calendar.py`, `custom_components/abfall_rp/sensor.py`
- Test: `tests/test_entities.py`

**Interfaces:**
- Consumes: `AbfallCalendarCoordinator` (`categories`, `next_event_for`, `next_event`, `data`), `event_end`, `CollectionEvent`, `CATEGORY_ICONS`, `DEFAULT_CATEGORY_ICON`, `signal_disruption`.
- Produces:
  - `__init__.py`: `@dataclass class AbfallRuntimeData(coordinator: AbfallCalendarCoordinator, push: AbfallPushClient | None = None, last_message: dict[str, Any] | None = None)`; `type AbfallConfigEntry = ConfigEntry[AbfallRuntimeData]`; `device_info(entry_id: str) -> DeviceInfo`.
  - `calendar.py`: `async_setup_entry` adds one `AbfallCalendarEntity(coordinator, entry_id)`; `event` = next upcoming `CalendarEvent`; `async_get_events(hass, start, end)` returns events overlapping the window. All-day backend events become all-day `CalendarEvent`s (`date` start/end).
  - `sensor.py`: `async_setup_entry` adds one `AbfallNextCollectionSensor(coordinator, entry_id, slug)` per `coordinator.categories()` and one `AbfallLastMessageSensor(entry)`. Message dict keys consumed from the dispatcher: `title`, `message`, `category`, `received_at` (aware datetime).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_entities.py
"""Tests for the calendar and sensor entities."""

from datetime import date, timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

from homeassistant.components.calendar import CalendarEvent
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.abfall_rp.api import Category, CollectionEvent
from custom_components.abfall_rp.calendar import AbfallCalendarEntity
from custom_components.abfall_rp.const import CONF_DISTRICT_ID, DOMAIN
from custom_components.abfall_rp.coordinator import AbfallCalendarCoordinator
from custom_components.abfall_rp.sensor import AbfallNextCollectionSensor

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

PAPER = Category("altpapier", "Altpapier", "#007dc0")
HAZMAT = Category("schadstoffmobil", "Schadstoffmobil", "#e30027")


def _event(category, start, *, all_day=True, location=None):
    return CollectionEvent(
        start=start,
        end=None if all_day else start + timedelta(hours=3),
        all_day=all_day,
        category=category,
        location=location,
        tour_id=1,
        tour_title="Tour",
    )


async def _coordinator(hass, events):
    api = AsyncMock()
    api.get_collection_events.return_value = events
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_DISTRICT_ID: 724})
    entry.add_to_hass(hass)
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_refresh()
    return coordinator


async def test_calendar_event_is_next_upcoming_all_day(hass: HomeAssistant):
    start = dt_util.as_utc(dt_util.start_of_local_day() + timedelta(days=2, hours=6))
    coordinator = await _coordinator(hass, [_event(PAPER, start)])
    entity = AbfallCalendarEntity(coordinator, "e1")
    event = entity.event
    assert isinstance(event, CalendarEvent)
    assert event.summary == "Altpapier"
    assert event.all_day is True
    assert event.start == (dt_util.now() + timedelta(days=2)).date()
    assert event.end == event.start + timedelta(days=1)
    assert entity.unique_id == "e1_calendar"
    assert entity.device_info["identifiers"] == {(DOMAIN, "e1")}


async def test_calendar_timed_event_keeps_time_and_location(hass: HomeAssistant):
    start = dt_util.utcnow() + timedelta(days=1)
    coordinator = await _coordinator(
        hass, [_event(HAZMAT, start, all_day=False, location="Parkplatz Rathaus")]
    )
    event = AbfallCalendarEntity(coordinator, "e1").event
    assert event.all_day is False
    assert event.start == start
    assert event.end == start + timedelta(hours=3)
    assert event.location == "Parkplatz Rathaus"
    assert event.summary == "Schadstoffmobil (Parkplatz Rathaus)"


async def test_get_events_filters_window(hass: HomeAssistant):
    now = dt_util.utcnow()
    coordinator = await _coordinator(
        hass,
        [
            _event(PAPER, now + timedelta(days=1)),
            _event(PAPER, now + timedelta(days=40)),
        ],
    )
    got = await AbfallCalendarEntity(coordinator, "e1").async_get_events(
        hass, now, now + timedelta(days=7)
    )
    assert len(got) == 1
    assert isinstance(got[0].start, date)


async def test_next_collection_sensor(hass: HomeAssistant):
    now = dt_util.utcnow()
    coordinator = await _coordinator(
        hass,
        [
            _event(PAPER, now - timedelta(days=3)),
            _event(PAPER, now + timedelta(days=4)),
        ],
    )
    sensor = AbfallNextCollectionSensor(coordinator, "e1", "altpapier")
    assert sensor.unique_id == "e1_altpapier"
    assert sensor.name == "Altpapier"
    assert sensor.icon == "mdi:newspaper-variant-multiple"
    assert sensor.native_value == now + timedelta(days=4)
    assert sensor.extra_state_attributes["color"] == "#007dc0"
    assert sensor.extra_state_attributes["all_day"] is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_entities.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Add runtime data + device helper to `__init__.py`**

Replace the file content with:

```python
# custom_components/abfall_rp/__init__.py
"""The abfall_rp integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import AbfallCalendarCoordinator
    from .push import AbfallPushClient

_LOGGER = logging.getLogger(__name__)


@dataclass
class AbfallRuntimeData:
    """Objects shared by all platforms of one config entry."""

    coordinator: AbfallCalendarCoordinator
    push: AbfallPushClient | None = None
    last_message: dict[str, Any] | None = None


type AbfallConfigEntry = ConfigEntry[AbfallRuntimeData]


def device_info(entry_id: str) -> DeviceInfo:
    """Return the shared device for all entities of one entry."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Abfall Rhein-Pfalz-Kreis",
        manufacturer="EBA Rhein-Pfalz-Kreis / DevLabor SCRAPP",
        configuration_url="https://rhein-pfalz-kreis.abfall-app.net",
    )
```

- [ ] **Step 4: Implement `calendar.py`**

```python
# custom_components/abfall_rp/calendar.py
"""Calendar entity exposing the collection schedule."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import AbfallConfigEntry, device_info
from .coordinator import AbfallCalendarCoordinator, event_end

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .api import CollectionEvent


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 - HA platform signature
    entry: AbfallConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the single calendar entity."""
    async_add_entities(
        [AbfallCalendarEntity(entry.runtime_data.coordinator, entry.entry_id)]
    )


def to_calendar_event(event: CollectionEvent) -> CalendarEvent:
    """Map a backend event to an HA CalendarEvent (all-day where applicable)."""
    summary = event.category.title
    if event.location:
        summary = f"{event.category.title} ({event.location})"
    if event.all_day:
        day = dt_util.as_local(event.start).date()
        return CalendarEvent(
            start=day,
            end=day + timedelta(days=1),
            summary=summary,
            location=event.location,
        )
    return CalendarEvent(
        start=event.start,
        end=event_end(event),
        summary=summary,
        location=event.location,
    )


class AbfallCalendarEntity(
    CoordinatorEntity[AbfallCalendarCoordinator], CalendarEntity
):
    """One calendar with all collection dates of the configured address."""

    _attr_has_entity_name = True
    _attr_name = "Abfuhrtermine"

    def __init__(self, coordinator: AbfallCalendarCoordinator, entry_id: str) -> None:
        """Bind to the coordinator and the shared device."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_calendar"
        self._attr_device_info = device_info(entry_id)

    @property
    def event(self) -> CalendarEvent | None:
        """Return the next upcoming collection."""
        nxt = self.coordinator.next_event()
        return to_calendar_event(nxt) if nxt else None

    async def async_get_events(
        self,
        hass: HomeAssistant,  # noqa: ARG002 - HA signature
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return all collections overlapping the requested window."""
        return [
            to_calendar_event(event)
            for event in self.coordinator.data or []
            if event.start < end_date and event_end(event) > start_date
        ]
```

- [ ] **Step 5: Implement `sensor.py`**

```python
# custom_components/abfall_rp/sensor.py
"""Per-category 'next collection' sensors and the last-push-message sensor."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AbfallConfigEntry, device_info
from .const import CATEGORY_ICONS, DEFAULT_CATEGORY_ICON, signal_disruption
from .coordinator import AbfallCalendarCoordinator

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 - HA platform signature
    entry: AbfallConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one sensor per category present in the schedule plus the message sensor."""
    coordinator = entry.runtime_data.coordinator
    entities: list[SensorEntity] = [
        AbfallNextCollectionSensor(coordinator, entry.entry_id, slug)
        for slug in coordinator.categories()
    ]
    entities.append(AbfallLastMessageSensor(entry))
    async_add_entities(entities)


class AbfallNextCollectionSensor(
    CoordinatorEntity[AbfallCalendarCoordinator], SensorEntity
):
    """Timestamp of the next collection of one waste category."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, coordinator: AbfallCalendarCoordinator, entry_id: str, slug: str
    ) -> None:
        """Bind to one category slug."""
        super().__init__(coordinator)
        self._slug = slug
        category = coordinator.categories().get(slug)
        self._attr_name = category.title if category else slug
        self._attr_unique_id = f"{entry_id}_{slug}"
        self._attr_device_info = device_info(entry_id)
        self._attr_icon = CATEGORY_ICONS.get(slug, DEFAULT_CATEGORY_ICON)

    @property
    def native_value(self) -> datetime | None:
        """Return the start of the next collection."""
        nxt = self.coordinator.next_event_for(self._slug)
        return nxt.start if nxt else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose category colour, location and all-day flag."""
        nxt = self.coordinator.next_event_for(self._slug)
        if nxt is None:
            return {}
        return {
            "category": nxt.category.title,
            "color": nxt.category.color,
            "location": nxt.location,
            "all_day": nxt.all_day,
            "tour": nxt.tour_title,
        }


class AbfallLastMessageSensor(SensorEntity):
    """Time of the last received push message, with title/text as attributes."""

    _attr_has_entity_name = True
    _attr_name = "Letzte Meldung"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:bell-alert"

    def __init__(self, entry: AbfallConfigEntry) -> None:
        """Bind to the entry whose runtime data holds the last message."""
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_last_message"
        self._attr_device_info = device_info(entry.entry_id)

    async def async_added_to_hass(self) -> None:
        """Subscribe to push messages of this entry."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_disruption(self._entry.entry_id), self._handle_message
            )
        )

    @callback
    def _handle_message(self, message: dict[str, Any]) -> None:
        self._entry.runtime_data.last_message = message
        self.async_write_ha_state()

    @property
    def native_value(self) -> datetime | None:
        """Return when the last message arrived."""
        message = self._entry.runtime_data.last_message
        return message["received_at"] if message else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the message content."""
        message = self._entry.runtime_data.last_message
        if not message:
            return {}
        return {
            "title": message.get("title"),
            "message": message.get("message"),
            "category": message.get("category"),
        }
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_entities.py -v`
Expected: PASS (4 tests).

- [ ] **Step 7: Lint and commit**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format .
git add custom_components/abfall_rp/__init__.py custom_components/abfall_rp/calendar.py custom_components/abfall_rp/sensor.py tests/test_entities.py
git commit -m "feat(abfall_rp): calendar and sensor entities"
```

---

### Task 6: `storage.py` + `push.py` — headless FCM client

**Files:**
- Create: `custom_components/abfall_rp/storage.py`, `custom_components/abfall_rp/push.py`
- Test: `tests/test_storage.py`, `tests/test_push.py`

**Interfaces:**
- Consumes: `ScrappApiClient.register_push_device`, `ScrappApiError`, firebase constants, `EVENT_DISRUPTION`, `ISSUE_PUSH_REGISTRATION`, `DOMAIN`, `signal_disruption`.
- Produces:
  - `storage.py`: `@dataclass StoredPushData(credentials: dict | None = None, registered_token: str | None = None)`; `class FcmCredentialStore(hass, entry_id)` with `async_load() -> StoredPushData`, `async_save_credentials(credentials: dict) -> None`, `async_save_registered_token(token: str) -> None`. Backed by `Store(hass, 1, f"{DOMAIN}.fcm_{entry_id}", private=True)`.
  - `push.py`: `parse_fcm_payload(raw: dict) -> dict` returning `{"title", "message", "category"}`; `class AbfallPushClient(hass, entry_id, api, store)` with `async_start()` (never raises: on failure logs, creates a repair issue and retries with exponential backoff 60 s → 3600 s), `async_stop()`, and the callback `_on_notification(notification, persistent_id, context)` that fires bus event `EVENT_DISRUPTION` (JSON-safe payload) and dispatches `signal_disruption(entry_id)` with `{"title", "message", "category", "received_at": datetime}`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_storage.py
"""Tests for the FCM credential store."""

from typing import TYPE_CHECKING

from custom_components.abfall_rp.storage import FcmCredentialStore, StoredPushData

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


async def test_roundtrip(hass: HomeAssistant, hass_storage):
    store = FcmCredentialStore(hass, "e1")
    assert await store.async_load() == StoredPushData(None, None)

    await store.async_save_credentials({"fcm": {"registration": {"token": "T1"}}})
    await store.async_save_registered_token("T1")

    loaded = await FcmCredentialStore(hass, "e1").async_load()
    assert loaded.credentials == {"fcm": {"registration": {"token": "T1"}}}
    assert loaded.registered_token == "T1"  # noqa: S105
    assert "abfall_rp.fcm_e1" in hass_storage
```

```python
# tests/test_push.py
"""Tests for the headless FCM push client."""

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from custom_components.abfall_rp.api import ScrappApiError
from custom_components.abfall_rp.const import (
    DOMAIN,
    EVENT_DISRUPTION,
    signal_disruption,
)
from custom_components.abfall_rp.push import AbfallPushClient, parse_fcm_payload
from custom_components.abfall_rp.storage import StoredPushData

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


@pytest.fixture
def fcm():
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="FCMTOKEN123")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    with patch(
        "custom_components.abfall_rp.push.FcmPushClient", return_value=client
    ) as cls:
        yield cls


def _store(registered_token=None):
    store = AsyncMock()
    store.async_load.return_value = StoredPushData(
        {"fcm": {}} if registered_token else None, registered_token
    )
    return store


async def test_start_registers_new_token_and_listens(hass: HomeAssistant, fcm):
    api = AsyncMock()
    store = _store()
    push = AbfallPushClient(hass, "e1", api, store)
    await push.async_start()

    api.register_push_device.assert_awaited_once_with("FCMTOKEN123")
    store.async_save_registered_token.assert_awaited_once_with("FCMTOKEN123")
    fcm.return_value.start.assert_awaited_once()
    assert (
        ir.async_get(hass).async_get_issue(DOMAIN, "push_registration_failed_e1")
        is None
    )
    await push.async_stop()
    fcm.return_value.stop.assert_awaited_once()


async def test_start_skips_registration_for_known_token(hass: HomeAssistant, fcm):
    api = AsyncMock()
    push = AbfallPushClient(hass, "e1", api, _store(registered_token="FCMTOKEN123"))  # noqa: S106
    await push.async_start()
    api.register_push_device.assert_not_awaited()
    fcm.return_value.start.assert_awaited_once()


async def test_registration_failure_creates_issue_and_schedules_retry(
    hass: HomeAssistant, fcm
):
    api = AsyncMock()
    api.register_push_device.side_effect = ScrappApiError("push_devices: HTTP 422")
    push = AbfallPushClient(hass, "e1", api, _store())
    with patch("custom_components.abfall_rp.push.async_call_later") as call_later:
        await push.async_start()
    fcm.return_value.start.assert_not_awaited()
    call_later.assert_called_once()
    assert call_later.call_args.args[1] == 60
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "push_registration_failed_e1")
    assert issue is not None
    assert "422" in issue.translation_placeholders["error"]
    await push.async_stop()  # must not call FcmPushClient.stop() before start()
    fcm.return_value.stop.assert_not_awaited()


async def test_stop_before_start_is_safe(hass: HomeAssistant, fcm):
    push = AbfallPushClient(hass, "e1", AsyncMock(), _store())
    await push.async_stop()
    fcm.return_value.stop.assert_not_awaited()


@pytest.mark.usefixtures("fcm")
async def test_notification_fires_event_and_signal(hass: HomeAssistant):
    bus_events = []
    hass.bus.async_listen(EVENT_DISRUPTION, bus_events.append)
    signals = []
    async_dispatcher_connect(hass, signal_disruption("e1"), signals.append)

    push = AbfallPushClient(hass, "e1", AsyncMock(), _store())
    push._on_notification(
        {
            "from": "1051701371513",
            "notification": {
                "title": "Bioabfall",
                "body": "Abholung verschiebt sich auf Freitag.",
            },
            "data": {"category": "bioabfall"},
            "fcmMessageId": "abc",
        },
        "persistent-1",
        None,
    )
    await hass.async_block_till_done()

    assert bus_events[0].data["title"] == "Bioabfall"
    assert bus_events[0].data["category"] == "bioabfall"
    assert bus_events[0].data["entry_id"] == "e1"
    assert isinstance(bus_events[0].data["received_at"], str)
    assert signals[0]["message"] == "Abholung verschiebt sich auf Freitag."
    assert signals[0]["received_at"].tzinfo is not None


def test_parse_fcm_payload_variants():
    assert parse_fcm_payload({"notification": {"title": "T", "body": "B"}}) == {
        "title": "T",
        "message": "B",
        "category": None,
    }
    assert parse_fcm_payload(
        {"data": {"title": "T", "message": "B", "category": "restabfall"}}
    ) == {
        "title": "T",
        "message": "B",
        "category": "restabfall",
    }
    assert parse_fcm_payload({"message": b"raw"}) == {
        "title": None,
        "message": "b'raw'",
        "category": None,
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_storage.py tests/test_push.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `storage.py`**

```python
# custom_components/abfall_rp/storage.py
"""Persistence for the FCM registration (credentials + last registered token)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.storage import Store

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_STORAGE_VERSION = 1


@dataclass(slots=True)
class StoredPushData:
    """What we persist between restarts."""

    credentials: dict[str, Any] | None = None
    registered_token: str | None = None


class FcmCredentialStore:
    """Small wrapper around HA's Store for one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create the store under `.storage/abfall_rp.fcm_<entry_id>`."""
        self._store: Store[dict[str, Any]] = Store(
            hass, _STORAGE_VERSION, f"{DOMAIN}.fcm_{entry_id}", private=True
        )
        self._data: dict[str, Any] | None = None

    async def async_load(self) -> StoredPushData:
        """Load persisted data (empty defaults on first run)."""
        self._data = await self._store.async_load() or {}
        return StoredPushData(
            credentials=self._data.get("credentials"),
            registered_token=self._data.get("registered_token"),
        )

    async def _async_update(self, key: str, value: Any) -> None:
        if self._data is None:
            await self.async_load()
        data = self._data or {}
        data[key] = value
        self._data = data
        await self._store.async_save(data)

    async def async_save_credentials(self, credentials: dict[str, Any]) -> None:
        """Persist the firebase-messaging credentials blob."""
        await self._async_update("credentials", credentials)

    async def async_save_registered_token(self, token: str) -> None:
        """Remember which token was successfully POSTed to the backend."""
        await self._async_update("registered_token", token)
```

- [ ] **Step 4: Implement `push.py`**

```python
# custom_components/abfall_rp/push.py
"""Headless FCM client that receives the provider's push messages."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from firebase_messaging import FcmPushClient, FcmRegisterConfig
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    EVENT_DISRUPTION,
    FIREBASE_API_KEY,
    FIREBASE_APP_ID,
    FIREBASE_PROJECT_ID,
    FIREBASE_SENDER_ID,
    ISSUE_PUSH_REGISTRATION,
    signal_disruption,
)

if TYPE_CHECKING:
    from datetime import datetime

    from .api import ScrappApiClient
    from .storage import FcmCredentialStore

_LOGGER = logging.getLogger(__name__)

_RETRY_INITIAL_SECONDS = 60
_RETRY_MAX_SECONDS = 3600

_REGISTER_CONFIG = FcmRegisterConfig(
    project_id=FIREBASE_PROJECT_ID,
    app_id=FIREBASE_APP_ID,
    api_key=FIREBASE_API_KEY,
    messaging_sender_id=FIREBASE_SENDER_ID,
)


def parse_fcm_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Extract title/message/category from the decrypted FCM envelope.

    FCM delivers `{"notification": {"title", "body"}, "data": {...}, ...}`; some
    senders put everything into `data`. Unknown shapes degrade to a raw message.
    """
    notification = raw.get("notification")
    data = raw.get("data")
    notification = notification if isinstance(notification, dict) else {}
    data = data if isinstance(data, dict) else {}
    title = notification.get("title") or data.get("title")
    message = notification.get("body") or data.get("body") or data.get("message")
    if message is None and not notification and "message" in raw:
        message = str(raw["message"])
    category = data.get("category") or data.get("tour_category") or data.get("type")
    return {
        "title": str(title) if title is not None else None,
        "message": str(message) if message is not None else None,
        "category": str(category) if category is not None else None,
    }


class AbfallPushClient:
    """Register with FCM and the backend, forward messages onto the HA bus."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        api: ScrappApiClient,
        store: FcmCredentialStore,
    ) -> None:
        """Keep references; nothing is started yet."""
        self._hass = hass
        self._entry_id = entry_id
        self._api = api
        self._store = store
        self._client: FcmPushClient | None = None
        self._started = False
        self._retry_delay = _RETRY_INITIAL_SECONDS
        self._cancel_retry: CALLBACK_TYPE | None = None

    @property
    def _issue_id(self) -> str:
        return f"{ISSUE_PUSH_REGISTRATION}_{self._entry_id}"

    async def async_start(self) -> None:
        """Start listening; on any failure log, raise a repair issue and retry later."""
        self._cancel_retry = None
        try:
            await self._async_connect()
        except Exception as err:  # noqa: BLE001 - resilience boundary of a background task
            _LOGGER.warning(
                "Push-Client konnte nicht starten (%s); neuer Versuch in %s s",
                err,
                self._retry_delay,
            )
            ir.async_create_issue(
                self._hass,
                DOMAIN,
                self._issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_PUSH_REGISTRATION,
                translation_placeholders={"error": str(err)},
            )
            self._cancel_retry = async_call_later(
                self._hass, self._retry_delay, self._async_retry
            )
            self._retry_delay = min(self._retry_delay * 2, _RETRY_MAX_SECONDS)
            return
        ir.async_delete_issue(self._hass, DOMAIN, self._issue_id)
        self._retry_delay = _RETRY_INITIAL_SECONDS

    async def _async_connect(self) -> None:
        stored = await self._store.async_load()
        self._client = FcmPushClient(
            self._on_notification,
            _REGISTER_CONFIG,
            stored.credentials,
            self._on_credentials_updated,
            http_client_session=async_get_clientsession(self._hass),
        )
        token = await self._client.checkin_or_register()
        if token != stored.registered_token:
            await self._api.register_push_device(token)
            await self._store.async_save_registered_token(token)
            _LOGGER.info("FCM-Token beim Abfall-Backend registriert")
        await self._client.start()
        self._started = True
        _LOGGER.debug("FCM-Push-Client gestartet")

    async def _async_retry(self, _now: datetime) -> None:
        await self.async_start()

    async def async_stop(self) -> None:
        """Cancel retries and stop the listener if it was started."""
        if self._cancel_retry is not None:
            self._cancel_retry()
            self._cancel_retry = None
        if self._client is not None and self._started:
            await self._client.stop()
        self._started = False

    def _on_credentials_updated(self, credentials: dict[str, Any]) -> None:
        self._hass.async_create_task(self._store.async_save_credentials(credentials))

    @callback
    def _on_notification(
        self, notification: dict[str, Any], persistent_id: str, _context: Any | None
    ) -> None:
        """Handle one decrypted FCM message (called by firebase-messaging)."""
        _LOGGER.debug("FCM-Nachricht %s: %s", persistent_id, notification)
        parsed = parse_fcm_payload(notification)
        received_at = dt_util.utcnow()
        self._hass.bus.async_fire(
            EVENT_DISRUPTION,
            {
                **parsed,
                "received_at": received_at.isoformat(),
                "entry_id": self._entry_id,
            },
        )
        async_dispatcher_send(
            self._hass,
            signal_disruption(self._entry_id),
            {**parsed, "received_at": received_at},
        )
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_storage.py tests/test_push.py -v`
Expected: PASS (7 tests).

- [ ] **Step 6: Lint and commit**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format .
git add custom_components/abfall_rp/storage.py custom_components/abfall_rp/push.py tests/test_storage.py tests/test_push.py
git commit -m "feat(abfall_rp): headless FCM push client with persistence, retry and repair issue"
```

---

### Task 7: `event.py` — disruption event entity

**Files:**
- Create: `custom_components/abfall_rp/event.py`
- Test: `tests/test_event.py`

**Interfaces:**
- Consumes: `signal_disruption`, `device_info`, `AbfallConfigEntry`.
- Produces: `classify_message(title: str | None, message: str | None) -> str` returning `"stoerung"` when the text contains a disruption keyword, else `"hinweis"`; `AbfallDisruptionEvent(entry_id)` (HA `EventEntity`, `event_types = ["stoerung", "hinweis"]`, unique id `f"{entry_id}_disruption"`) that triggers on the dispatcher signal with attributes `title`, `message`, `category`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_event.py
"""Tests for the disruption event entity."""

import pytest

from custom_components.abfall_rp.const import DOMAIN
from custom_components.abfall_rp.event import AbfallDisruptionEvent, classify_message


@pytest.mark.parametrize(
    ("title", "message", "expected"),
    [
        ("Störung Restabfall", "Tour fällt aus", "stoerung"),
        ("Info", "Abholung verschoben auf Freitag", "stoerung"),
        ("Hinweis", "Der Recyclinghof hat länger geöffnet", "hinweis"),
        (None, None, "hinweis"),
    ],
)
def test_classify_message(title, message, expected):
    assert classify_message(title, message) == expected


def test_entity_declares_types_and_device():
    entity = AbfallDisruptionEvent("e1")
    assert entity.event_types == ["stoerung", "hinweis"]
    assert entity.unique_id == "e1_disruption"
    assert entity.device_info["identifiers"] == {(DOMAIN, "e1")}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_event.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `event.py`**

```python
# custom_components/abfall_rp/event.py
"""Event entity that fires on incoming push messages."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import AbfallConfigEntry, device_info
from .const import signal_disruption

if TYPE_CHECKING:
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

EVENT_TYPE_STOERUNG = "stoerung"
EVENT_TYPE_HINWEIS = "hinweis"

_DISRUPTION_KEYWORDS = (
    "störung",
    "stoerung",
    "ausfall",
    "fällt aus",
    "entfällt",
    "verschoben",
    "verschiebung",
    "verschiebt",
    "nachholtermin",
    "nicht abgeholt",
)


def classify_message(title: str | None, message: str | None) -> str:
    """Return 'stoerung' if the text mentions a disruption, otherwise 'hinweis'."""
    text = f"{title or ''} {message or ''}".lower()
    if any(keyword in text for keyword in _DISRUPTION_KEYWORDS):
        return EVENT_TYPE_STOERUNG
    return EVENT_TYPE_HINWEIS


async def async_setup_entry(
    hass: HomeAssistant,  # noqa: ARG001 - HA platform signature
    entry: AbfallConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the single event entity."""
    async_add_entities([AbfallDisruptionEvent(entry.entry_id)])


class AbfallDisruptionEvent(EventEntity):
    """Fires once per received push message; the primary automation trigger."""

    _attr_has_entity_name = True
    _attr_name = "Störungsmeldung"
    _attr_icon = "mdi:alert-circle-outline"

    def __init__(self, entry_id: str) -> None:
        """Bind to the entry's dispatcher signal and shared device."""
        self._entry_id = entry_id
        self._attr_event_types = [EVENT_TYPE_STOERUNG, EVENT_TYPE_HINWEIS]
        self._attr_unique_id = f"{entry_id}_disruption"
        self._attr_device_info = device_info(entry_id)

    async def async_added_to_hass(self) -> None:
        """Subscribe to push messages of this entry."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_disruption(self._entry_id), self._handle
            )
        )

    @callback
    def _handle(self, message: dict[str, Any]) -> None:
        self._trigger_event(
            classify_message(message.get("title"), message.get("message")),
            {
                "title": message.get("title"),
                "message": message.get("message"),
                "category": message.get("category"),
            },
        )
        self.async_write_ha_state()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_event.py -v`
Expected: PASS (5 tests).

- [ ] **Step 5: Lint and commit**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format .
git add custom_components/abfall_rp/event.py tests/test_event.py
git commit -m "feat(abfall_rp): disruption event entity"
```

---

### Task 8: `__init__.py` — setup/unload wiring (end-to-end)

**Files:**
- Modify: `custom_components/abfall_rp/__init__.py` (add `async_setup_entry` / `async_unload_entry`)
- Test: `tests/test_init.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `async_setup_entry(hass, entry) -> bool` that builds `ScrappApiClient`, creates and first-refreshes `AbfallCalendarCoordinator`, stores `AbfallRuntimeData`, forwards `PLATFORMS`, and — if `CONF_PUSH_ENABLED` (default True) — starts an `AbfallPushClient` in a background task. `async_unload_entry(hass, entry) -> bool` stops the push client and unloads platforms. **No update listener** (options flow reloads automatically).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_init.py
"""Integration tests: set up a real entry with a mocked backend."""

from datetime import timedelta
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.abfall_rp.api import Category, CollectionEvent, ScrappApiError
from custom_components.abfall_rp.const import (
    CONF_CITY_ID,
    CONF_CITY_NAME,
    CONF_DISTRICT_ID,
    CONF_DISTRICT_NAME,
    CONF_PUSH_ENABLED,
    CONF_STREET_ID,
    CONF_STREET_NAME,
    DOMAIN,
    signal_disruption,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

REST = Category("restabfall", "Restabfall", "#717b81")


def _entry(**options):
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="724-0",
        title="67240 Bobenheim-Roxheim",
        data={
            CONF_CITY_ID: 60,
            CONF_CITY_NAME: "Bobenheim-Roxheim",
            CONF_DISTRICT_ID: 724,
            CONF_DISTRICT_NAME: "Bobenheim-Roxheim",
            CONF_STREET_ID: None,
            CONF_STREET_NAME: None,
        },
        options={CONF_PUSH_ENABLED: False, **options},
    )


async def test_setup_creates_entities_and_unloads(hass: HomeAssistant):
    start = (dt_util.utcnow() + timedelta(days=2)).replace(microsecond=0)
    events = [
        CollectionEvent(
            start=start,
            end=None,
            all_day=True,
            category=REST,
            location=None,
            tour_id=1528,
            tour_title="Tour 6 - 2026 - Restabfall",
        )
    ]
    entry = _entry()
    entry.add_to_hass(hass)

    with patch("custom_components.abfall_rp.ScrappApiClient") as api_cls:
        api_cls.return_value.get_collection_events = AsyncMock(return_value=events)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.push is None
    calendar = hass.states.get("calendar.abfall_rhein_pfalz_kreis_abfuhrtermine")
    assert calendar is not None
    assert calendar.attributes["message"] == "Restabfall"
    sensor = hass.states.get("sensor.abfall_rhein_pfalz_kreis_restabfall")
    assert sensor is not None
    assert sensor.state == start.isoformat()
    assert (
        hass.states.get("sensor.abfall_rhein_pfalz_kreis_letzte_meldung").state
        == "unknown"
    )
    assert (
        hass.states.get("event.abfall_rhein_pfalz_kreis_storungsmeldung").state
        == "unknown"
    )

    async_dispatcher_send(
        hass,
        signal_disruption(entry.entry_id),
        {
            "title": "Störung",
            "message": "Tour fällt aus",
            "category": None,
            "received_at": dt_util.utcnow(),
        },
    )
    await hass.async_block_till_done()
    assert (
        hass.states.get("sensor.abfall_rhein_pfalz_kreis_letzte_meldung").attributes[
            "title"
        ]
        == "Störung"
    )
    event_state = hass.states.get("event.abfall_rhein_pfalz_kreis_storungsmeldung")
    assert event_state.attributes["event_type"] == "stoerung"
    assert event_state.attributes["message"] == "Tour fällt aus"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_starts_push_when_enabled(hass: HomeAssistant):
    entry = _entry(**{CONF_PUSH_ENABLED: True})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.abfall_rp.ScrappApiClient") as api_cls,
        patch(
            "custom_components.abfall_rp.push.AbfallPushClient.async_start",
            new=AsyncMock(),
        ) as start,
        patch(
            "custom_components.abfall_rp.push.AbfallPushClient.async_stop",
            new=AsyncMock(),
        ) as stop,
    ):
        api_cls.return_value.get_collection_events = AsyncMock(return_value=[])
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.runtime_data.push is not None
        start.assert_awaited_once()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        stop.assert_awaited_once()


async def test_backend_failure_on_setup_retries(hass: HomeAssistant):
    entry = _entry()
    entry.add_to_hass(hass)
    with patch("custom_components.abfall_rp.ScrappApiClient") as api_cls:
        api_cls.return_value.get_collection_events = AsyncMock(
            side_effect=ScrappApiError("boom")
        )
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_init.py -v`
Expected: FAIL (`async_setup_entry` missing → entry cannot be set up).

- [ ] **Step 3: Add setup/unload to `__init__.py`**

Replace the whole file with the version below (the Task 5 content plus setup/unload; the coordinator/push/storage imports become real runtime imports, so the `TYPE_CHECKING` block goes away):

```python
# custom_components/abfall_rp/__init__.py  (complete file)
"""The abfall_rp integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo

from .api import ScrappApiClient
from .const import CONF_PUSH_ENABLED, DEFAULT_PUSH_ENABLED, DOMAIN, PLATFORMS
from .coordinator import AbfallCalendarCoordinator
from .push import AbfallPushClient
from .storage import FcmCredentialStore

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


@dataclass
class AbfallRuntimeData:
    """Objects shared by all platforms of one config entry."""

    coordinator: AbfallCalendarCoordinator
    push: AbfallPushClient | None = None
    last_message: dict[str, Any] | None = None


type AbfallConfigEntry = ConfigEntry[AbfallRuntimeData]


def device_info(entry_id: str) -> DeviceInfo:
    """Return the shared device for all entities of one entry."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Abfall Rhein-Pfalz-Kreis",
        manufacturer="EBA Rhein-Pfalz-Kreis / DevLabor SCRAPP",
        configuration_url="https://rhein-pfalz-kreis.abfall-app.net",
    )


async def async_setup_entry(hass: HomeAssistant, entry: AbfallConfigEntry) -> bool:
    """Set up the coordinator, the platforms and (optionally) the push client."""
    api = ScrappApiClient(async_get_clientsession(hass))
    coordinator = AbfallCalendarCoordinator(hass, entry, api)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = AbfallRuntimeData(coordinator=coordinator)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if entry.options.get(CONF_PUSH_ENABLED, DEFAULT_PUSH_ENABLED):
        push = AbfallPushClient(
            hass, entry.entry_id, api, FcmCredentialStore(hass, entry.entry_id)
        )
        entry.runtime_data.push = push
        entry.async_create_background_task(
            hass, push.async_start(), name=f"{DOMAIN} push start"
        )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AbfallConfigEntry) -> bool:
    """Stop the push client and unload the platforms."""
    if entry.runtime_data.push is not None:
        await entry.runtime_data.push.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
```

The platform modules import `from . import AbfallConfigEntry, device_info`; that is safe because HA imports `__init__` fully before loading platforms, and `push.py`/`coordinator.py` do not import from the package root.

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_init.py -v`
Expected: PASS (3 tests). Entity ids follow `<domain>.<device name slug>_<entity name slug>`; HA's slugify turns "Störungsmeldung" into `storungsmeldung` (ö → o, not oe) — the ids in the test are the verified ones.

- [ ] **Step 5: Run the full suite with coverage**

Run: `PYTHONPATH=$PWD .venv/bin/pytest --cov --cov-report=term-missing`
Expected: all tests pass; coverage for `custom_components.abfall_rp` above 85 %.

- [ ] **Step 6: Lint and commit**

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
git add custom_components/abfall_rp/__init__.py tests/test_init.py
git commit -m "feat(abfall_rp): wire setup/unload with coordinator, platforms and push"
```

---

### Task 9: Live smoke test + push-registration verification (manual, documented)

This closes the spec's open question (whether the `push_devices` POST needs more fields or an address binding) and confirms the integration loads in a real HA. The deliverable is a documented result plus any follow-up fix.

**Files:**
- Modify: `README.md` (section "Verifiziert am …")
- Possibly modify: `custom_components/abfall_rp/api.py` (`register_push_device` payload) and `tests/test_api.py`

- [ ] **Step 1: Launch HA against the repo**

Run `scripts/develop`, open http://localhost:8123, add the integration twice: once for a district without streets (e.g. Bobenheim-Roxheim) and once for a Schifferstadt street. Confirm for each: the calendar shows the coming weeks, one sensor per category exists with a plausible next date, all-day entries render as all-day, Schadstoffmobil shows time and location.

- [ ] **Step 2: Verify the push registration**

With push enabled (default), watch the log (`custom_components.abfall_rp` and `firebase_messaging` at debug). Expected sequence: `checkin_or_register` obtains a token → `POST /push_devices` → "FCM-Token beim Abfall-Backend registriert" → client started. If the backend answers 4xx, the error message is logged verbatim via the repair issue; Laravel validation errors (HTTP 422) list the missing/invalid fields — extend the payload in `register_push_device` accordingly, add the field to `test_register_push_device_posts_payload`, and re-run. Note: the app is Flutter-based and ignores system proxies and user CAs, so a mitmproxy capture of the real app is **not** a realistic fallback; the 422 message and static strings in the APK are the sources of truth.

- [ ] **Step 3: Wait for a real message**

Disruption pushes are rare. Leave the dev instance (or the production HA) running with debug logging until the first message arrives; the raw decrypted payload is logged at debug level. Compare it against `parse_fcm_payload`, adjust the parser and `test_parse_fcm_payload_variants` if the shape differs (e.g. category in another key), and check the event type chosen by `classify_message`.

- [ ] **Step 4: Record the outcome and commit**

Add to `README.md`: date, the two addresses that were verified, the exact `push_devices` payload that was accepted, and the observed payload shape (or "noch kein Push empfangen"). Commit:

```bash
git add README.md custom_components/abfall_rp/api.py tests/test_api.py custom_components/abfall_rp/push.py tests/test_push.py
git commit -m "docs(abfall_rp): record live verification; finalize push payload"
```

---

## Self-Review

**Spec coverage:**
- Push messages via headless FCM → Tasks 6, 7, 8 (event entity, bus event, last-message sensor, credential persistence, registration POST, retry + repair issue). ✓
- Calendar + per-category sensors → Tasks 2, 3, 5. ✓ All-day handling added (spec did not know `end_at` is null).
- Cascading config flow + options (interval, push toggle) → Task 4; street step is conditional per verified address model. ✓
- One `DeviceInfo`, `cloud_push`, `firebase-messaging` requirement → Tasks 1, 5. ✓
- Error handling: 403 → `UpdateFailed` with German message (deviation explained); HTML → `ScrappApiError`; `is_maintenance` → keep last data (Task 3); push failure non-fatal with backoff + repair issue (Task 6); network errors → `UpdateFailed`/`SETUP_RETRY` (Task 8 test). ✓
- Category icon mapping (spec §3 `const.py`) → Task 1 + sensor icons. ✓
- Open question (push payload/binding) → Task 9, with realistic verification path. ✓
- Not in scope (unchanged): posts, FAQ, Recyclinghof map, other tenants. Backend test data (`cities` "Test"/"TEST", district 751 with empty name) is shown as-is in the dropdown; hiding it would need a tours fetch in the config flow — deliberately skipped.

**Placeholder scan:** no TBD/TODO; every code and test step carries real content; fixtures are trimmed real responses. ✓

**Type consistency:** `CollectionEvent(start, end, all_day, category: Category, location, tour_id, tour_title)` is used identically in api, coordinator, calendar, sensor and tests. `AbfallCalendarCoordinator(hass, entry, api)` everywhere. `device_info(entry_id: str)` everywhere. `signal_disruption(entry_id)` in push, sensor, event, tests. Dispatcher message keys `title/message/category/received_at (datetime)`; bus event additionally `entry_id` and `received_at` as ISO string. `StoredPushData(credentials, registered_token)` in storage and push. ✓

**Known adaptation points:** (1) the FCM payload shape is an educated guess until the first real message (Task 9 Step 3); (2) `push_devices` may require more fields (Task 9 Step 2).

---

## Review changelog (2026-09-03, plan v2)

Changes relative to the first version of this plan, all from live verification of the backend, the installed `firebase-messaging` 0.4.5 and the HA 2026.3.2/2026.9.0 sources:

1. **Address model rewritten.** Streets exist only in Schifferstadt; tours bind to districts. Config flow makes the street step conditional, stores the address instead of `tour_ids`, and the coordinator re-resolves tours on every refresh (tour ids change yearly).
2. **Endpoints corrected.** `streets?limit=-1` is unusable (returns one district). Use `districts/{id}?include=streets`, `streets/{id}?include=tours.dates,tours.categories`, `tours?include=districts,dates,categories`. Single resources are bare (no envelope); errors are HTTP 400 JSON; no server-side filters.
3. **Data shape fixes.** `end_at` is `null` for regular collections (old plan would crash in `_parse_dt`); `have_time` drives all-day handling; settings are a `{key,value}` list.
4. **Versions.** HA 2026.9.0 (per user), `pytest-homeassistant-custom-component==0.13.363`, Python ≥3.14.2; `.ruff.toml` copied from the sister repo (`select = ALL`), code written to pass it.
5. **Tests.** `aioclient_mock`/`hass_storage`/`MockConfigEntry` instead of `aioresponses`; coordinator receives the config entry (HA deprecation); real assertions in `test_init` (old one was a tautology); coverage of maintenance fallback, options flow, duplicate abort, push retry/issue, stop-before-start.
6. **Push robustness.** Verified callback signature `(notification, persistent_id, context)`; only re-POST on token change; retry with backoff; repair issue with translations; `stop()` guarded (library raises if never started); HA's shared session passed in.
7. **Entities.** Calendar carries `device_info` (was missing); all-day `CalendarEvent`s; icons per category; per-entry dispatcher signal; `OptionsFlowWithReload` instead of an update listener; no `ConfigEntryAuthFailed` (no reauth flow exists).
8. **CI.** `.github/workflows/validate.yml` (hassfest, HACS, ruff, pytest) copied from the sister repo.
