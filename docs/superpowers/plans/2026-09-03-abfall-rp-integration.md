# Abfall Rhein-Pfalz (`abfall_rp`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Home Assistant custom integration `abfall_rp` that surfaces the Rhein-Pfalz-Kreis waste-collection schedule as a calendar plus per-category sensors, and receives the provider's push disruption messages headlessly via FCM.

**Architecture:** A thin aiohttp client (`api.py`) talks to the SCRAPP Laravel backend using a fixed `tenant_token`. A daily `DataUpdateCoordinator` (`coordinator.py`) turns tours into calendar events and "next collection" sensors. A headless FCM client (`push.py`, using the `firebase-messaging` library) registers a device token with the backend and fires an HA event + sensor on each incoming push. A cascading config flow (city → district → street) resolves the user's tours.

**Tech Stack:** Python 3.14, Home Assistant custom component, `firebase-messaging` (headless FCM), aiohttp (via HA's shared session), pytest + `pytest-homeassistant-custom-component`, ruff.

**Spec:** `docs/superpowers/specs/2026-09-03-abfall-rp-integration-design.md`

## Global Constraints

- **Python:** `requires-python = ">=3.14"`; HA pin `2026.3.2` in `hacs.json` (mirror the sister repo `../ha-development`).
- **Domain:** `abfall_rp`. All entities share one `DeviceInfo` (identifier `(DOMAIN, entry.entry_id)`, name "Abfall Rhein-Pfalz-Kreis").
- **Backend base:** `https://rhein-pfalz-kreis.abfall-app.net/api` (constant `API_BASE`).
- **Auth:** every request carries `?tenant_token=QnR5xtLrtoJE2W262LowlNCogHEynISS` (constant `TENANT_TOKEN`). Without it the backend returns HTTP 403.
- **Firebase config (constants):** `FIREBASE_PROJECT_ID = "scrapp-app"`, `FIREBASE_SENDER_ID = "1051701371513"`, `FIREBASE_APP_ID = "1:1051701371513:android:bbcb1c65829272f119aaa8"`, `FIREBASE_API_KEY = "AIzaSyDRc87IWsYN4m0fuR_wsX_Fmuc2kurAPgU"`.
- **Calendar data path:** never GET `/tour_dates` directly (returns HTML). Always use `GET /tours?include=dates,categories`. Address→tours via `GET /streets/{id}?include=tours` (or `GET /streets?include=tours` filtered client-side).
- **UI language:** user-facing strings are German (`translations/de.json` is the primary); keep an `en.json` mirror. `strings.json` matches `en.json`.
- **iot_class:** `cloud_push`. `config_flow: true`.
- **Timestamps:** backend sends ISO-8601 UTC (`2024-08-24T06:00:00.000000Z`). Parse to timezone-aware `datetime` (UTC); HA renders locally.
- **Lint/format:** `ruff check .` and `ruff format .` clean before each commit (ruff config mirrors sister repo: target py314).
- **Requirements:** `manifest.json` `requirements: ["firebase-messaging>=0.4.5"]`.

---

## File Structure

```
custom_components/abfall_rp/
  __init__.py        # async_setup_entry / async_unload_entry, PLATFORMS, wiring
  const.py           # DOMAIN, API_BASE, TENANT_TOKEN, firebase consts, event names, conf keys
  api.py             # ScrappApiClient, dataclasses (City/District/Street/Tour/TourDate/CollectionEvent), exceptions
  coordinator.py     # AbfallCalendarCoordinator(DataUpdateCoordinator)
  storage.py         # FcmCredentialStore (helpers.storage.Store wrapper)
  push.py            # AbfallPushClient (wraps firebase_messaging.FcmPushClient)
  config_flow.py     # cascading city->district->street flow + options flow
  calendar.py        # AbfallCalendarEntity
  sensor.py          # per-category "next collection" sensors + last-message sensor
  event.py           # AbfallDisruptionEvent
  manifest.json  strings.json
  translations/de.json  translations/en.json
tests/
  conftest.py
  fixtures/{cities,districts,streets,streets_with_tours,tours_with_dates,settings}.json
  test_api.py  test_coordinator.py  test_config_flow.py  test_push.py
scripts/develop  scripts/setup
config/configuration.yaml
hacs.json  pyproject.toml  requirements.txt  README.md  .gitignore  (already present)
```

---

### Task 1: Project scaffolding + constants

**Files:**
- Create: `custom_components/abfall_rp/__init__.py` (minimal), `custom_components/abfall_rp/const.py`, `custom_components/abfall_rp/manifest.json`
- Create: `hacs.json`, `pyproject.toml`, `requirements.txt`, `scripts/develop`, `scripts/setup`, `config/configuration.yaml`, `README.md`
- Test: `tests/conftest.py`, `tests/test_const.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `custom_components.abfall_rp.const` exporting `DOMAIN="abfall_rp"`, `API_BASE`, `TENANT_TOKEN`, `FIREBASE_PROJECT_ID`, `FIREBASE_SENDER_ID`, `FIREBASE_APP_ID`, `FIREBASE_API_KEY`, `EVENT_DISRUPTION="abfall_rp_disruption"`, conf keys `CONF_CITY_ID`, `CONF_DISTRICT_ID`, `CONF_STREET_ID`, `CONF_STREET_NAME`, `CONF_TOUR_IDS`, `CONF_UPDATE_INTERVAL_HOURS`, `CONF_PUSH_ENABLED`, and default `DEFAULT_UPDATE_INTERVAL_HOURS=24`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_const.py
from custom_components.abfall_rp import const


def test_core_constants_present():
    assert const.DOMAIN == "abfall_rp"
    assert const.API_BASE == "https://rhein-pfalz-kreis.abfall-app.net/api"
    assert const.TENANT_TOKEN == "QnR5xtLrtoJE2W262LowlNCogHEynISS"
    assert const.FIREBASE_SENDER_ID == "1051701371513"
    assert const.EVENT_DISRUPTION == "abfall_rp_disruption"
    assert const.DEFAULT_UPDATE_INTERVAL_HOURS == 24
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_const.py -v`
Expected: FAIL with `ModuleNotFoundError: custom_components.abfall_rp`.

- [ ] **Step 3: Create the package files**

`custom_components/abfall_rp/const.py`:

```python
"""Constants for the abfall_rp integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "abfall_rp"
PLATFORMS: list[Platform] = [Platform.CALENDAR, Platform.SENSOR, Platform.EVENT]

# Backend (SCRAPP / DevLabor, Rhein-Pfalz-Kreis tenant)
API_BASE = "https://rhein-pfalz-kreis.abfall-app.net/api"
TENANT_TOKEN = "QnR5xtLrtoJE2W262LowlNCogHEynISS"

# Firebase / FCM (app-wide values, extracted from the official app)
FIREBASE_PROJECT_ID = "scrapp-app"
FIREBASE_SENDER_ID = "1051701371513"
FIREBASE_APP_ID = "1:1051701371513:android:bbcb1c65829272f119aaa8"
FIREBASE_API_KEY = "AIzaSyDRc87IWsYN4m0fuR_wsX_Fmuc2kurAPgU"

# Event fired on each incoming push disruption message.
# Payload: {title, message, category, received_at}
EVENT_DISRUPTION = "abfall_rp_disruption"

# Config-entry data keys
CONF_CITY_ID = "city_id"
CONF_DISTRICT_ID = "district_id"
CONF_STREET_ID = "street_id"
CONF_STREET_NAME = "street_name"
CONF_TOUR_IDS = "tour_ids"

# Options-flow keys
CONF_UPDATE_INTERVAL_HOURS = "update_interval_hours"
CONF_PUSH_ENABLED = "push_enabled"

DEFAULT_UPDATE_INTERVAL_HOURS = 24
```

`custom_components/abfall_rp/__init__.py` (minimal for now; real wiring in Task 9):

```python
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
  "codeowners": ["@mwersig"],
  "config_flow": true,
  "documentation": "https://github.com/mwersig/ha-abfall-rp",
  "integration_type": "service",
  "iot_class": "cloud_push",
  "issue_tracker": "https://github.com/mwersig/ha-abfall-rp/issues",
  "requirements": ["firebase-messaging>=0.4.5"],
  "version": "0.1.0"
}
```

- [ ] **Step 4: Create repo support files**

`hacs.json`:

```json
{ "name": "Abfall Rhein-Pfalz-Kreis", "homeassistant": "2026.3.2", "hacs": "2.0.5" }
```

`pyproject.toml`:

```toml
[project]
name = "abfall_rp"
version = "0.1.0"
requires-python = ">=3.14"

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]

[tool.coverage.run]
source = ["custom_components.abfall_rp"]

[tool.ruff]
target-version = "py314"

[tool.ruff.lint]
select = ["ALL"]
ignore = ["D203", "D213", "COM812"]

[tool.ruff.lint.per-file-ignores]
"tests/*" = ["S101", "ANN", "D"]
```

`requirements.txt`:

```
homeassistant==2026.3.2
pytest-homeassistant-custom-component
firebase-messaging>=0.4.5
```

`scripts/develop` (copy the sister repo's, replacing the comment):

```bash
#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
if [[ ! -d "${PWD}/config" ]]; then
    mkdir -p "${PWD}/config"
    hass --config "${PWD}/config" --script ensure_config
fi
export PYTHONPATH="${PYTHONPATH}:${PWD}"
hass --config "${PWD}/config" --debug
```

`scripts/setup`:

```bash
#!/usr/bin/env bash
set -e
cd "$(dirname "$0")/.."
uv pip install --system -r requirements.txt
```

`config/configuration.yaml`:

```yaml
default_config:
logger:
  default: info
  logs:
    custom_components.abfall_rp: debug
```

`README.md`: one paragraph describing the integration (German), install-via-HACS note, and a link to the spec. Mark both scripts executable: `chmod +x scripts/develop scripts/setup`.

`tests/conftest.py`:

```python
"""Shared fixtures."""

import json
from pathlib import Path

import pytest

pytest_plugins = ["pytest_homeassistant_custom_component"]

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _auto_enable_custom_integrations(enable_custom_integrations):
    """Enable loading the custom component in every test."""
    return


def load_fixture_json(name: str):
    """Return parsed JSON from tests/fixtures/<name>.json."""
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
```

- [ ] **Step 5: Run test to verify it passes**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_const.py -v`
Expected: PASS.

- [ ] **Step 6: Lint and commit**

```bash
ruff check custom_components tests && ruff format --check custom_components tests
git add -A && git commit -m "feat(abfall_rp): scaffold integration package and constants"
```

---

### Task 2: `api.py` — backend client and data models

**Files:**
- Create: `custom_components/abfall_rp/api.py`
- Test: `tests/test_api.py`
- Create fixtures: `tests/fixtures/cities.json`, `districts.json`, `streets_with_tours.json`, `tours_with_dates.json` (capture real shapes; abbreviated real data below).

**Interfaces:**
- Consumes: `const.API_BASE`, `const.TENANT_TOKEN`.
- Produces:
  - Dataclasses: `City(id:int, name:str)`, `District(id:int, city_id:int, name:str, postcode:str)`, `Street(id:int, district_id:int, name:str)`, `TourCategory(id:int, title:str, slug:str, color:str, icon_url:str|None)`, `CollectionEvent(start:datetime, end:datetime, category_title:str, category_slug:str, color:str, location:str|None, tour_id:int)`.
  - `class ScrappApiError(Exception)` and `class ScrappAuthError(ScrappApiError)`.
  - `class ScrappApiClient` with async methods:
    - `async def get_cities(self) -> list[City]`
    - `async def get_districts(self, city_id: int) -> list[District]`
    - `async def get_streets(self, district_id: int) -> list[Street]`
    - `async def get_tours_for_street(self, street_id: int) -> list[int]` (returns tour ids)
    - `async def get_collection_events(self, tour_ids: list[int]) -> list[CollectionEvent]`
    - `async def register_push_device(self, device_token: str, *, language: str = "de") -> None`
  - Constructor: `ScrappApiClient(session: aiohttp.ClientSession)`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_api.py
import pytest
from aioresponses import aioresponses

from custom_components.abfall_rp.api import (
    ScrappApiClient, ScrappAuthError, CollectionEvent,
)
from custom_components.abfall_rp.const import API_BASE, TENANT_TOKEN
from tests.conftest import load_fixture_json


@pytest.fixture
def client(hass):
    from homeassistant.helpers.aiohttp_client import async_get_clientsession
    return ScrappApiClient(async_get_clientsession(hass))


async def test_get_cities_parses_envelope(client):
    with aioresponses() as m:
        m.get(
            f"{API_BASE}/cities?tenant_token={TENANT_TOKEN}&limit=-1",
            payload=load_fixture_json("cities"),
        )
        cities = await client.get_cities()
    assert any(c.name == "Bobenheim-Roxheim" for c in cities)
    assert all(isinstance(c.id, int) for c in cities)


async def test_403_raises_auth_error(client):
    with aioresponses() as m:
        m.get(
            f"{API_BASE}/cities?tenant_token={TENANT_TOKEN}&limit=-1",
            status=403,
            payload={"error": True, "message": "Forbidden"},
        )
        with pytest.raises(ScrappAuthError):
            await client.get_cities()


async def test_html_response_raises_api_error(client):
    with aioresponses() as m:
        m.get(
            f"{API_BASE}/cities?tenant_token={TENANT_TOKEN}&limit=-1",
            status=200,
            body="<!doctype html><html></html>",
            content_type="text/html",
        )
        with pytest.raises(Exception):  # noqa: B017 - ScrappApiError subtype
            await client.get_cities()


async def test_get_collection_events_from_tours(client):
    with aioresponses() as m:
        m.get(
            f"{API_BASE}/tours?tenant_token={TENANT_TOKEN}&include=dates,categories&limit=-1",
            payload=load_fixture_json("tours_with_dates"),
        )
        events = await client.get_collection_events([925])
    assert events
    ev = events[0]
    assert isinstance(ev, CollectionEvent)
    assert ev.start.tzinfo is not None
    assert ev.category_title
```

Create `tests/fixtures/cities.json` (abbreviated real shape):

```json
{"data":[{"id":60,"name":"Bobenheim-Roxheim","_model":{"endpoint":"cities","name":"city"}},
{"id":61,"name":"Böhl-Iggelheim","_model":{"endpoint":"cities","name":"city"}}],
"links":{"first":null,"last":null,"prev":null,"next":null},
"meta":{"current_page":1,"from":1,"last_page":1,"per_page":20,"to":2,"total":2}}
```

Create `tests/fixtures/tours_with_dates.json` (abbreviated real shape):

```json
{"data":[{"id":925,"object_no":"Altrip_Schadstoffmobil","title":"Tour","have_time":1,"is_valid":true,
"dates":[{"id":6513,"tour_id":925,"period_id":1,"start_at":"2024-01-07T07:00:00.000000Z","end_at":"2024-01-07T09:30:00.000000Z","location":"Parkplatz am Waldpark"}],
"categories":[{"id":7,"title":"Schadstoffmobil","slug":"schadstoffmobil","color":"#e30027","text_color":"#ffffff","icon_url":"https://rhein-pfalz-kreis.abfall-app.net/tenancy/assets/6/x.png"}],
"_model":{"endpoint":"tours","name":"tour"}}],
"links":{"first":null,"last":null,"prev":null,"next":null},
"meta":{"current_page":1,"from":1,"last_page":1,"per_page":20,"to":1,"total":1}}
```

Also create `tests/fixtures/districts.json` and `tests/fixtures/streets_with_tours.json` following the shapes in the spec (District: `{id,city_id,postcode,name}`; Street with `tours:[{id,object_no,title,...}]`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_api.py -v`
Expected: FAIL (`ModuleNotFoundError` / attribute errors). If `aioresponses` is missing, add it to `requirements.txt` and `uv pip install aioresponses`.

- [ ] **Step 3: Implement `api.py`**

```python
"""HTTP client for the SCRAPP waste-collection backend."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import aiohttp

from .const import API_BASE, TENANT_TOKEN

_TIMEOUT = aiohttp.ClientTimeout(total=30)


@dataclass(slots=True)
class City:
    id: int
    name: str


@dataclass(slots=True)
class District:
    id: int
    city_id: int
    name: str
    postcode: str


@dataclass(slots=True)
class Street:
    id: int
    district_id: int
    name: str


@dataclass(slots=True)
class TourCategory:
    id: int
    title: str
    slug: str
    color: str
    icon_url: str | None


@dataclass(slots=True)
class CollectionEvent:
    start: datetime
    end: datetime
    category_title: str
    category_slug: str
    color: str
    location: str | None
    tour_id: int


class ScrappApiError(Exception):
    """Backend returned an error or an unexpected payload."""


class ScrappAuthError(ScrappApiError):
    """tenant_token was rejected (HTTP 403)."""


class ScrappApiClient:
    """Async client for the tenant backend."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session

    async def _get(self, endpoint: str, **params: str) -> list[dict[str, Any]]:
        query = {"tenant_token": TENANT_TOKEN, **params}
        url = f"{API_BASE}/{endpoint}"
        async with self._session.get(url, params=query, timeout=_TIMEOUT) as resp:
            if resp.status == 403:
                raise ScrappAuthError(f"tenant_token rejected for {endpoint}")
            ctype = resp.headers.get("Content-Type", "")
            if "application/json" not in ctype:
                raise ScrappApiError(
                    f"{endpoint}: expected JSON, got {ctype!r} (status {resp.status})"
                )
            body = await resp.json()
        if isinstance(body, dict) and body.get("error"):
            raise ScrappApiError(f"{endpoint}: {body.get('message')}")
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise ScrappApiError(f"{endpoint}: no data list in response")
        return data

    async def get_cities(self) -> list[City]:
        rows = await self._get("cities", limit="-1")
        return [City(id=r["id"], name=r["name"]) for r in rows]

    async def get_districts(self, city_id: int) -> list[District]:
        rows = await self._get("districts", limit="-1")
        return [
            District(
                id=r["id"], city_id=r["city_id"], name=r["name"],
                postcode=str(r.get("postcode") or ""),
            )
            for r in rows
            if r.get("city_id") == city_id
        ]

    async def get_streets(self, district_id: int) -> list[Street]:
        rows = await self._get("streets", limit="-1")
        return [
            Street(id=r["id"], district_id=r["district_id"], name=r["name"])
            for r in rows
            if r.get("district_id") == district_id
        ]

    async def get_tours_for_street(self, street_id: int) -> list[int]:
        rows = await self._get("streets", include="tours", limit="-1")
        for r in rows:
            if r.get("id") == street_id:
                return [t["id"] for t in r.get("tours", [])]
        return []

    async def get_collection_events(self, tour_ids: list[int]) -> list[CollectionEvent]:
        rows = await self._get("tours", include="dates,categories", limit="-1")
        wanted = set(tour_ids)
        events: list[CollectionEvent] = []
        for tour in rows:
            if tour.get("id") not in wanted:
                continue
            cats = tour.get("categories") or []
            cat = cats[0] if cats else {}
            title = cat.get("title", "Abfuhr")
            slug = cat.get("slug", "abfuhr")
            color = cat.get("color", "#888888")
            for d in tour.get("dates") or []:
                events.append(
                    CollectionEvent(
                        start=_parse_dt(d["start_at"]),
                        end=_parse_dt(d["end_at"]),
                        category_title=title,
                        category_slug=slug,
                        color=color,
                        location=d.get("location"),
                        tour_id=tour["id"],
                    )
                )
        events.sort(key=lambda e: e.start)
        return events

    async def register_push_device(
        self, device_token: str, *, language: str = "de"
    ) -> None:
        url = f"{API_BASE}/push_devices"
        payload = {
            "device_token": device_token,
            "push_service": "fcm",
            "platform": "android",
            "language": language,
            "enabled": True,
        }
        async with self._session.post(
            url, params={"tenant_token": TENANT_TOKEN}, json=payload, timeout=_TIMEOUT
        ) as resp:
            if resp.status == 403:
                raise ScrappAuthError("tenant_token rejected on push_devices")
            if resp.status >= 400:
                text = await resp.text()
                raise ScrappApiError(f"push_devices failed ({resp.status}): {text[:200]}")


def _parse_dt(raw: str) -> datetime:
    """Parse the backend's ISO-8601 UTC timestamps to aware datetimes."""
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_api.py -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Lint and commit**

```bash
ruff check custom_components/abfall_rp/api.py tests/test_api.py
git add custom_components/abfall_rp/api.py tests/test_api.py tests/fixtures
git commit -m "feat(abfall_rp): backend client and data models"
```

---

### Task 3: `coordinator.py` — calendar data coordinator

**Files:**
- Create: `custom_components/abfall_rp/coordinator.py`
- Test: `tests/test_coordinator.py`

**Interfaces:**
- Consumes: `ScrappApiClient`, `CollectionEvent`, `ScrappAuthError`, `const.CONF_TOUR_IDS`, `const.CONF_UPDATE_INTERVAL_HOURS`, `const.DEFAULT_UPDATE_INTERVAL_HOURS`.
- Produces: `class AbfallCalendarCoordinator(DataUpdateCoordinator[list[CollectionEvent]])`, constructor `(hass, api: ScrappApiClient, tour_ids: list[int], update_hours: int)`. `coordinator.data` is a time-sorted `list[CollectionEvent]`. Method `next_event_for(slug: str) -> CollectionEvent | None` returns the earliest future event for a category slug. Method `slugs() -> list[str]` returns the distinct category slugs present.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_coordinator.py
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

from custom_components.abfall_rp.api import CollectionEvent
from custom_components.abfall_rp.coordinator import AbfallCalendarCoordinator


def _ev(slug, start):
    return CollectionEvent(
        start=start, end=start + timedelta(hours=1),
        category_title=slug.title(), category_slug=slug,
        color="#111111", location=None, tour_id=1,
    )


async def test_next_event_picks_earliest_future(hass):
    api = AsyncMock()
    now = datetime.now(timezone.utc)
    api.get_collection_events.return_value = [
        _ev("restabfall", now - timedelta(days=2)),
        _ev("restabfall", now + timedelta(days=3)),
        _ev("restabfall", now + timedelta(days=10)),
    ]
    coord = AbfallCalendarCoordinator(hass, api, [1], 24)
    await coord.async_refresh()
    nxt = coord.next_event_for("restabfall")
    assert nxt.start == now + timedelta(days=3)
    assert coord.slugs() == ["restabfall"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_coordinator.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `coordinator.py`**

```python
"""Daily coordinator that fetches the collection schedule."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import CollectionEvent, ScrappApiClient, ScrappApiError, ScrappAuthError
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


class AbfallCalendarCoordinator(DataUpdateCoordinator[list[CollectionEvent]]):
    """Fetches and holds the list of upcoming collection events."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: ScrappApiClient,
        tour_ids: list[int],
        update_hours: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(hours=update_hours),
        )
        self._api = api
        self._tour_ids = tour_ids

    async def _async_update_data(self) -> list[CollectionEvent]:
        try:
            return await self._api.get_collection_events(self._tour_ids)
        except ScrappAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except ScrappApiError as err:
            raise UpdateFailed(str(err)) from err

    def slugs(self) -> list[str]:
        seen: list[str] = []
        for ev in self.data or []:
            if ev.category_slug not in seen:
                seen.append(ev.category_slug)
        return seen

    def next_event_for(self, slug: str) -> CollectionEvent | None:
        now = datetime.now(timezone.utc)
        upcoming = [
            e for e in (self.data or [])
            if e.category_slug == slug and e.end >= now
        ]
        return min(upcoming, key=lambda e: e.start) if upcoming else None
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_coordinator.py -v`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
ruff check custom_components/abfall_rp/coordinator.py tests/test_coordinator.py
git add custom_components/abfall_rp/coordinator.py tests/test_coordinator.py
git commit -m "feat(abfall_rp): calendar data coordinator"
```

---

### Task 4: `config_flow.py` — cascading setup + options

**Files:**
- Create: `custom_components/abfall_rp/config_flow.py`
- Create: `custom_components/abfall_rp/strings.json`, `translations/de.json`, `translations/en.json`
- Test: `tests/test_config_flow.py`

**Interfaces:**
- Consumes: `ScrappApiClient`, `ScrappApiError`, all `CONF_*` keys, `DEFAULT_UPDATE_INTERVAL_HOURS`.
- Produces: `class AbfallConfigFlow(ConfigFlow, domain=DOMAIN)` with steps `async_step_user` (city select), `async_step_district`, `async_step_street` (creates entry). `unique_id` = `str(street_id)`. Entry `data` = `{CONF_CITY_ID, CONF_DISTRICT_ID, CONF_STREET_ID, CONF_STREET_NAME, CONF_TOUR_IDS}`. Also `AbfallOptionsFlow` exposing `CONF_UPDATE_INTERVAL_HOURS` (int) and `CONF_PUSH_ENABLED` (bool). Static `async_get_options_flow`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_config_flow.py
from unittest.mock import AsyncMock, patch

from homeassistant import config_entries, data_entry_flow

from custom_components.abfall_rp.api import City, District, Street
from custom_components.abfall_rp.const import DOMAIN, CONF_TOUR_IDS


async def test_full_flow_creates_entry(hass):
    api = AsyncMock()
    api.get_cities.return_value = [City(60, "Bobenheim-Roxheim")]
    api.get_districts.return_value = [District(724, 60, "Bobenheim-Roxheim", "67240")]
    api.get_streets.return_value = [Street(3696, 724, "Akazienweg")]
    api.get_tours_for_street.return_value = [1020, 1021]

    with patch(
        "custom_components.abfall_rp.config_flow.ScrappApiClient", return_value=api
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"city_id": "60"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"district_id": "724"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"street_id": "3696"}
        )

    assert result["type"] == data_entry_flow.FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TOUR_IDS] == [1020, 1021]
    assert result["title"] == "Akazienweg"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_config_flow.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `config_flow.py`**

```python
"""Config flow: cascading city -> district -> street selection."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ScrappApiClient, ScrappApiError
from .const import (
    CONF_CITY_ID, CONF_DISTRICT_ID, CONF_PUSH_ENABLED, CONF_STREET_ID,
    CONF_STREET_NAME, CONF_TOUR_IDS, CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_UPDATE_INTERVAL_HOURS, DOMAIN,
)


class AbfallConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the guided setup."""

    VERSION = 1

    def __init__(self) -> None:
        self._api: ScrappApiClient | None = None
        self._city_id: int | None = None
        self._district_id: int | None = None

    def _client(self) -> ScrappApiClient:
        if self._api is None:
            self._api = ScrappApiClient(async_get_clientsession(self.hass))
        return self._api

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._city_id = int(user_input[CONF_CITY_ID])
            return await self.async_step_district()
        try:
            cities = await self._client().get_cities()
        except ScrappApiError:
            return self.async_abort(reason="cannot_connect")
        options = {str(c.id): c.name for c in cities}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_CITY_ID): vol.In(options)}),
        )

    async def async_step_district(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            self._district_id = int(user_input[CONF_DISTRICT_ID])
            return await self.async_step_street()
        districts = await self._client().get_districts(self._city_id)
        options = {str(d.id): f"{d.postcode} {d.name}".strip() for d in districts}
        return self.async_show_form(
            step_id="district",
            data_schema=vol.Schema({vol.Required(CONF_DISTRICT_ID): vol.In(options)}),
        )

    async def async_step_street(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        streets = await self._client().get_streets(self._district_id)
        if user_input is not None:
            street_id = int(user_input[CONF_STREET_ID])
            await self.async_set_unique_id(str(street_id))
            self._abort_if_unique_id_configured()
            name = next((s.name for s in streets if s.id == street_id), str(street_id))
            tour_ids = await self._client().get_tours_for_street(street_id)
            return self.async_create_entry(
                title=name,
                data={
                    CONF_CITY_ID: self._city_id,
                    CONF_DISTRICT_ID: self._district_id,
                    CONF_STREET_ID: street_id,
                    CONF_STREET_NAME: name,
                    CONF_TOUR_IDS: tour_ids,
                },
            )
        options = {str(s.id): s.name for s in streets}
        return self.async_show_form(
            step_id="street",
            data_schema=vol.Schema({vol.Required(CONF_STREET_ID): vol.In(options)}),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return AbfallOptionsFlow()


class AbfallOptionsFlow(OptionsFlow):
    """Update interval and push toggle."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        opts = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_UPDATE_INTERVAL_HOURS,
                        default=opts.get(
                            CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
                        ),
                    ): vol.All(int, vol.Range(min=1, max=168)),
                    vol.Required(
                        CONF_PUSH_ENABLED,
                        default=opts.get(CONF_PUSH_ENABLED, True),
                    ): bool,
                }
            ),
        )
```

Create `strings.json` / `translations/en.json` (same content) and `translations/de.json` with German labels. Example `de.json`:

```json
{
  "config": {
    "step": {
      "user": {"title": "Stadt wählen", "data": {"city_id": "Stadt"}},
      "district": {"title": "Ortsteil wählen", "data": {"district_id": "Ortsteil"}},
      "street": {"title": "Straße wählen", "data": {"street_id": "Straße"}}
    },
    "abort": {
      "cannot_connect": "Verbindung zum Abfall-Backend fehlgeschlagen.",
      "already_configured": "Diese Straße ist bereits eingerichtet."
    }
  },
  "options": {
    "step": {
      "init": {
        "title": "Einstellungen",
        "data": {
          "update_interval_hours": "Aktualisierung (Stunden)",
          "push_enabled": "Push-Meldungen aktiv"
        }
      }
    }
  }
}
```

`en.json` mirrors with English strings; `strings.json` equals `en.json`.

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_config_flow.py -v`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
ruff check custom_components/abfall_rp/config_flow.py tests/test_config_flow.py
git add custom_components/abfall_rp/config_flow.py custom_components/abfall_rp/strings.json custom_components/abfall_rp/translations tests/test_config_flow.py
git commit -m "feat(abfall_rp): cascading config flow and options"
```

---

### Task 5: `calendar.py` + `sensor.py` — entities from the coordinator

This task bundles both entity platforms because they share the coordinator and one `runtime_data` shape, and a reviewer would judge them together.

**Files:**
- Create: `custom_components/abfall_rp/calendar.py`, `custom_components/abfall_rp/sensor.py`
- Modify: `custom_components/abfall_rp/__init__.py` (add `AbfallRuntimeData` dataclass and `type AbfallConfigEntry = ConfigEntry[AbfallRuntimeData]`; full wiring in Task 9)
- Test: `tests/test_entities.py`

**Interfaces:**
- Consumes: `AbfallCalendarCoordinator`, `CollectionEvent`, `DOMAIN`.
- Produces:
  - In `__init__.py`: `@dataclass class AbfallRuntimeData` with fields `coordinator: AbfallCalendarCoordinator`, `push: AbfallPushClient | None`, `last_message: dict | None`. `AbfallConfigEntry = ConfigEntry[AbfallRuntimeData]`. A helper `device_info(entry) -> DeviceInfo`.
  - `calendar.py`: `async_setup_entry(hass, entry, async_add_entities)` adding one `AbfallCalendarEntity`. The entity implements `event` (next `CalendarEvent`) and `async_get_events(hass, start_date, end_date)`.
  - `sensor.py`: `async_setup_entry` adding one `AbfallNextCollectionSensor` per `coordinator.slugs()` plus one `AbfallLastMessageSensor`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_entities.py
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

from homeassistant.components.calendar import CalendarEvent

from custom_components.abfall_rp.api import CollectionEvent
from custom_components.abfall_rp.calendar import AbfallCalendarEntity
from custom_components.abfall_rp.coordinator import AbfallCalendarCoordinator


def _ev(slug, start):
    return CollectionEvent(
        start=start, end=start + timedelta(hours=1),
        category_title=slug.title(), category_slug=slug,
        color="#007dc0", location="Musterstr.", tour_id=1,
    )


async def _coord(hass, events):
    api = AsyncMock()
    api.get_collection_events.return_value = events
    c = AbfallCalendarCoordinator(hass, api, [1], 24)
    await c.async_refresh()
    return c


async def test_calendar_event_is_next_future(hass):
    now = datetime.now(timezone.utc)
    coord = await _coord(hass, [_ev("altpapier", now + timedelta(days=2))])
    ent = AbfallCalendarEntity(coord, entry_id="e1")
    ev = ent.event
    assert isinstance(ev, CalendarEvent)
    assert "Altpapier" in ev.summary


async def test_get_events_filters_window(hass):
    now = datetime.now(timezone.utc)
    coord = await _coord(hass, [
        _ev("altpapier", now + timedelta(days=1)),
        _ev("altpapier", now + timedelta(days=40)),
    ])
    ent = AbfallCalendarEntity(coord, entry_id="e1")
    got = await ent.async_get_events(hass, now, now + timedelta(days=7))
    assert len(got) == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_entities.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Add runtime data + device helper to `__init__.py`**

```python
"""The abfall_rp integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import AbfallCalendarCoordinator
    from .push import AbfallPushClient

_LOGGER = logging.getLogger(__name__)


@dataclass
class AbfallRuntimeData:
    coordinator: "AbfallCalendarCoordinator"
    push: "AbfallPushClient | None" = None
    last_message: dict | None = None


AbfallConfigEntry = ConfigEntry[AbfallRuntimeData]


def device_info(entry: AbfallConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name="Abfall Rhein-Pfalz-Kreis",
        manufacturer="EBA Rhein-Pfalz-Kreis / DevLabor SCRAPP",
    )
```

- [ ] **Step 4: Implement `calendar.py`**

```python
"""Calendar entity exposing the collection schedule."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AbfallConfigEntry, device_info
from .coordinator import AbfallCalendarCoordinator


async def async_setup_entry(hass, entry: AbfallConfigEntry, async_add_entities):
    coord = entry.runtime_data.coordinator
    async_add_entities([AbfallCalendarEntity(coord, entry.entry_id)])


class AbfallCalendarEntity(CoordinatorEntity[AbfallCalendarCoordinator], CalendarEntity):
    _attr_has_entity_name = True
    _attr_name = "Abfuhrtermine"

    def __init__(self, coordinator: AbfallCalendarCoordinator, entry_id: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry_id}_calendar"

    def _to_calendar_event(self, ev) -> CalendarEvent:
        summary = ev.category_title
        if ev.location:
            summary = f"{ev.category_title} — {ev.location}"
        return CalendarEvent(
            start=ev.start, end=ev.end, summary=summary, location=ev.location
        )

    @property
    def event(self) -> CalendarEvent | None:
        slugs = self.coordinator.slugs()
        candidates = [
            self.coordinator.next_event_for(s) for s in slugs
        ]
        upcoming = [c for c in candidates if c is not None]
        if not upcoming:
            return None
        return self._to_calendar_event(min(upcoming, key=lambda e: e.start))

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        return [
            self._to_calendar_event(ev)
            for ev in (self.coordinator.data or [])
            if start_date <= ev.start <= end_date
        ]
```

- [ ] **Step 5: Implement `sensor.py`**

```python
"""Per-category next-collection sensors and last-push-message sensor."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AbfallConfigEntry, device_info
from .coordinator import AbfallCalendarCoordinator

SIGNAL_DISRUPTION = "abfall_rp_disruption_signal"


async def async_setup_entry(hass, entry: AbfallConfigEntry, async_add_entities):
    coord = entry.runtime_data.coordinator
    entities: list[SensorEntity] = [
        AbfallNextCollectionSensor(coord, entry, slug) for slug in coord.slugs()
    ]
    entities.append(AbfallLastMessageSensor(entry))
    async_add_entities(entities)


class AbfallNextCollectionSensor(
    CoordinatorEntity[AbfallCalendarCoordinator], SensorEntity
):
    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator, entry: AbfallConfigEntry, slug: str) -> None:
        super().__init__(coordinator)
        self._slug = slug
        self._attr_unique_id = f"{entry.entry_id}_{slug}"
        self._attr_device_info = device_info(entry)
        nxt = coordinator.next_event_for(slug)
        self._attr_name = (nxt.category_title if nxt else slug.title())

    @property
    def native_value(self):
        nxt = self.coordinator.next_event_for(self._slug)
        return nxt.start if nxt else None

    @property
    def extra_state_attributes(self):
        nxt = self.coordinator.next_event_for(self._slug)
        if not nxt:
            return {}
        return {"location": nxt.location, "category": nxt.category_title, "color": nxt.color}


class AbfallLastMessageSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_name = "Letzte Meldung"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, entry: AbfallConfigEntry) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_last_message"
        self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_DISRUPTION, self._handle_message
            )
        )

    @callback
    def _handle_message(self, message: dict) -> None:
        self._entry.runtime_data.last_message = message
        self.async_write_ha_state()

    @property
    def native_value(self):
        msg = self._entry.runtime_data.last_message
        return msg.get("received_at") if msg else None

    @property
    def extra_state_attributes(self):
        msg = self._entry.runtime_data.last_message
        if not msg:
            return {}
        return {"title": msg.get("title"), "message": msg.get("message"),
                "category": msg.get("category")}
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_entities.py -v`
Expected: PASS (2 tests).

- [ ] **Step 7: Lint and commit**

```bash
ruff check custom_components/abfall_rp/calendar.py custom_components/abfall_rp/sensor.py custom_components/abfall_rp/__init__.py tests/test_entities.py
git add custom_components/abfall_rp/calendar.py custom_components/abfall_rp/sensor.py custom_components/abfall_rp/__init__.py tests/test_entities.py
git commit -m "feat(abfall_rp): calendar and sensor entities"
```

---

### Task 6: `storage.py` + `push.py` — headless FCM client

**Files:**
- Create: `custom_components/abfall_rp/storage.py`, `custom_components/abfall_rp/push.py`
- Test: `tests/test_push.py`

**Interfaces:**
- Consumes: `ScrappApiClient.register_push_device`, firebase config constants, `SIGNAL_DISRUPTION` from `sensor.py`, `EVENT_DISRUPTION`.
- Produces:
  - `storage.py`: `class FcmCredentialStore` with `async def load() -> dict | None` and `async def save(creds: dict) -> None`, backed by `helpers.storage.Store` key `abfall_rp_fcm_{entry_id}`.
  - `push.py`: `class AbfallPushClient(hass, entry_id, api, store)`; `async def async_start()` (load creds → `checkin_or_register()` → `api.register_push_device(token)` if token new → `start()`); `async def async_stop()`; internal `_on_notification(notification, data_message, obj)` that builds `{title, message, category, received_at}`, fires bus event `EVENT_DISRUPTION`, and dispatches `SIGNAL_DISRUPTION`. Must be resilient: registration failure logs and continues (calendar unaffected).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_push.py
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.abfall_rp.const import EVENT_DISRUPTION
from custom_components.abfall_rp.push import AbfallPushClient


async def test_start_registers_token_and_dispatches(hass):
    api = AsyncMock()
    store = AsyncMock()
    store.load.return_value = None

    fake_client = AsyncMock()
    fake_client.checkin_or_register.return_value = "FCMTOKEN123"

    with patch(
        "custom_components.abfall_rp.push.FcmPushClient", return_value=fake_client
    ):
        push = AbfallPushClient(hass, "e1", api, store)
        await push.async_start()

    api.register_push_device.assert_awaited_once_with("FCMTOKEN123", language="de")
    fake_client.start.assert_awaited_once()


async def test_notification_fires_event(hass):
    api = AsyncMock()
    store = AsyncMock()
    store.load.return_value = {"some": "creds"}
    events = []
    hass.bus.async_listen(EVENT_DISRUPTION, lambda e: events.append(e))

    with patch("custom_components.abfall_rp.push.FcmPushClient"):
        push = AbfallPushClient(hass, "e1", api, store)
        push._on_notification(
            {"notification": {"title": "Bioabfall", "body": "Verschiebung"}},
            "persistent-id", None,
        )
        await hass.async_block_till_done()

    assert events
    assert events[0].data["title"] == "Bioabfall"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_push.py -v`
Expected: FAIL (`ModuleNotFoundError`). Note the `firebase-messaging` callback signature is `(notification, data_message, obj)`; adapt if the installed version differs — verify against `python -c "import firebase_messaging"`.

- [ ] **Step 3: Implement `storage.py`**

```python
"""Persistence for the FCM registration credentials."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

_STORAGE_VERSION = 1


class FcmCredentialStore:
    """Stores the firebase-messaging credentials blob for one entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store = Store(hass, _STORAGE_VERSION, f"abfall_rp_fcm_{entry_id}")

    async def load(self) -> dict | None:
        return await self._store.async_load()

    async def save(self, creds: dict) -> None:
        await self._store.async_save(creds)
```

- [ ] **Step 4: Implement `push.py`**

```python
"""Headless FCM client that receives push disruption messages."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from firebase_messaging import FcmPushClient, FcmRegisterConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .api import ScrappApiClient, ScrappApiError
from .const import (
    EVENT_DISRUPTION, FIREBASE_API_KEY, FIREBASE_APP_ID,
    FIREBASE_PROJECT_ID, FIREBASE_SENDER_ID,
)
from .sensor import SIGNAL_DISRUPTION
from .storage import FcmCredentialStore

_LOGGER = logging.getLogger(__name__)


class AbfallPushClient:
    """Registers with FCM and forwards messages onto the HA bus."""

    def __init__(
        self, hass: HomeAssistant, entry_id: str,
        api: ScrappApiClient, store: FcmCredentialStore,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._api = api
        self._store = store
        self._client: FcmPushClient | None = None

    async def async_start(self) -> None:
        creds = await self._store.load()
        config = FcmRegisterConfig(
            project_id=FIREBASE_PROJECT_ID,
            app_id=FIREBASE_APP_ID,
            api_key=FIREBASE_API_KEY,
            messaging_sender_id=FIREBASE_SENDER_ID,
        )
        self._client = FcmPushClient(
            self._on_notification, config, creds, self._on_credentials_updated
        )
        token = await self._client.checkin_or_register()
        try:
            await self._api.register_push_device(token, language="de")
        except ScrappApiError as err:
            _LOGGER.warning("Push-Registrierung fehlgeschlagen: %s", err)
        await self._client.start()

    async def async_stop(self) -> None:
        if self._client is not None:
            await self._client.stop()

    def _on_credentials_updated(self, creds: dict) -> None:
        self._hass.async_create_task(self._store.save(creds))

    @callback
    def _on_notification(self, notification, data_message, obj) -> None:
        body = notification.get("notification", notification) if isinstance(
            notification, dict
        ) else {}
        message = {
            "title": body.get("title"),
            "message": body.get("body") or body.get("message"),
            "category": body.get("category"),
            "received_at": datetime.now(timezone.utc),
        }
        self._hass.bus.async_fire(EVENT_DISRUPTION, message)
        async_dispatcher_send(self._hass, SIGNAL_DISRUPTION, message)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_push.py -v`
Expected: PASS (2 tests). If the callback arity differs in the installed `firebase-messaging`, adjust `_on_notification` signature and the test together.

- [ ] **Step 6: Lint and commit**

```bash
ruff check custom_components/abfall_rp/storage.py custom_components/abfall_rp/push.py tests/test_push.py
git add custom_components/abfall_rp/storage.py custom_components/abfall_rp/push.py tests/test_push.py
git commit -m "feat(abfall_rp): headless FCM push client and credential store"
```

---

### Task 7: `event.py` — disruption event entity

**Files:**
- Create: `custom_components/abfall_rp/event.py`
- Test: `tests/test_event.py`

**Interfaces:**
- Consumes: `SIGNAL_DISRUPTION`, `device_info`, `AbfallConfigEntry`.
- Produces: `event.py` `async_setup_entry` adding one `AbfallDisruptionEvent` (HA `EventEntity`) with `event_types=["stoerung", "hinweis"]`, unique_id `f"{entry_id}_disruption"`, that triggers on `SIGNAL_DISRUPTION` with the message dict as attributes.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_event.py
from datetime import datetime, timezone

from custom_components.abfall_rp.event import AbfallDisruptionEvent


def test_event_types_declared():
    ent = AbfallDisruptionEvent(entry_id="e1")
    assert "stoerung" in ent.event_types
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_event.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `event.py`**

```python
"""Event entity that fires on incoming push disruption messages."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from . import AbfallConfigEntry, device_info
from .sensor import SIGNAL_DISRUPTION

EVENT_TYPE_STOERUNG = "stoerung"
EVENT_TYPE_HINWEIS = "hinweis"


async def async_setup_entry(hass, entry: AbfallConfigEntry, async_add_entities):
    async_add_entities([AbfallDisruptionEvent(entry.entry_id, entry)])


class AbfallDisruptionEvent(EventEntity):
    _attr_has_entity_name = True
    _attr_name = "Störungsmeldung"
    _attr_event_types = [EVENT_TYPE_STOERUNG, EVENT_TYPE_HINWEIS]

    def __init__(self, entry_id: str, entry: AbfallConfigEntry | None = None) -> None:
        self._attr_unique_id = f"{entry_id}_disruption"
        if entry is not None:
            self._attr_device_info = device_info(entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_DISRUPTION, self._handle)
        )

    @callback
    def _handle(self, message: dict) -> None:
        event_type = EVENT_TYPE_STOERUNG
        self._trigger_event(
            event_type,
            {
                "title": message.get("title"),
                "message": message.get("message"),
                "category": message.get("category"),
            },
        )
        self.async_write_ha_state()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_event.py -v`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
ruff check custom_components/abfall_rp/event.py tests/test_event.py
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
- Produces: `async_setup_entry(hass, entry) -> bool` that builds the `ScrappApiClient`, creates and first-refreshes `AbfallCalendarCoordinator` (interval from options), stores `AbfallRuntimeData`, forwards `PLATFORMS`, and — if `CONF_PUSH_ENABLED` is not False — starts an `AbfallPushClient`. `async_unload_entry(hass, entry) -> bool` stops the push client and unloads platforms.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_init.py
from unittest.mock import AsyncMock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.abfall_rp.api import CollectionEvent
from custom_components.abfall_rp.const import (
    DOMAIN, CONF_TOUR_IDS, CONF_STREET_NAME, CONF_PUSH_ENABLED,
)


async def test_setup_and_unload(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_TOUR_IDS: [1], CONF_STREET_NAME: "Akazienweg"},
        options={CONF_PUSH_ENABLED: False},
        unique_id="3696",
    )
    entry.add_to_hass(hass)

    with patch("custom_components.abfall_rp.ScrappApiClient") as api_cls:
        api = api_cls.return_value
        api.get_collection_events = AsyncMock(return_value=[])
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state.recoverable is False or entry.runtime_data is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_init.py -v`
Expected: FAIL (`async_setup_entry` not defined).

- [ ] **Step 3: Add setup/unload to `__init__.py`**

Append to `__init__.py` (keep the Task 5 additions above):

```python
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import ScrappApiClient
from .const import (
    CONF_PUSH_ENABLED, CONF_TOUR_IDS, CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_UPDATE_INTERVAL_HOURS, PLATFORMS,
)
from .coordinator import AbfallCalendarCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: AbfallConfigEntry) -> bool:
    api = ScrappApiClient(async_get_clientsession(hass))
    update_hours = entry.options.get(
        CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS
    )
    coordinator = AbfallCalendarCoordinator(
        hass, api, entry.data[CONF_TOUR_IDS], update_hours
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = AbfallRuntimeData(coordinator=coordinator)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if entry.options.get(CONF_PUSH_ENABLED, True):
        from .push import AbfallPushClient
        from .storage import FcmCredentialStore

        push = AbfallPushClient(
            hass, entry.entry_id, api, FcmCredentialStore(hass, entry.entry_id)
        )
        entry.runtime_data.push = push
        entry.async_create_background_task(
            hass, push.async_start(), name="abfall_rp_push_start"
        )

    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AbfallConfigEntry) -> bool:
    if entry.runtime_data.push is not None:
        await entry.runtime_data.push.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: AbfallConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=$PWD .venv/bin/pytest tests/test_init.py -v`
Expected: PASS.

- [ ] **Step 5: Run the full suite**

Run: `PYTHONPATH=$PWD .venv/bin/pytest --cov`
Expected: all tests pass; coverage report prints for `custom_components.abfall_rp`.

- [ ] **Step 6: Lint and commit**

```bash
ruff check custom_components tests && ruff format --check custom_components tests
git add custom_components/abfall_rp/__init__.py tests/test_init.py
git commit -m "feat(abfall_rp): wire setup/unload with coordinator, platforms, push"
```

---

### Task 9: Live smoke test + push-binding verification (manual, documented)

This closes the spec's one open question (whether push registration must be street-bound) and confirms the integration loads in a real HA. No unit test; the deliverable is a documented result and any follow-up fix.

**Files:**
- Modify: `README.md` (add "Verifiziert am …" note with the outcome)
- Possibly modify: `custom_components/abfall_rp/api.py` (`register_push_device` payload) if binding turns out to need `tour_ids`/`place_id`.

- [ ] **Step 1: Launch HA against the repo**

Run: `scripts/develop` and add the integration via the UI (Settings → Devices & Services → Add → "Abfall Rhein-Pfalz-Kreis"). Pick a real city/district/street. Confirm the calendar entity and per-category sensors populate.

- [ ] **Step 2: Verify push registration shape**

Before enabling push against production, capture the real app's `POST /api/push_devices` once (mitmproxy on a device, or inspect the app) to confirm whether the payload includes a tour/place binding. If it does, extend `register_push_device` to accept and send `tour_ids` (from `entry.data[CONF_TOUR_IDS]`) and add a unit test mirroring Task 6 Step 1 that asserts the bound payload. If disruption pushes are tenant-wide broadcasts, leave the flat payload as-is.

- [ ] **Step 3: Record the outcome and commit**

Write the finding into `README.md` and, if the payload changed, commit:

```bash
git add README.md custom_components/abfall_rp/api.py tests/test_push.py
git commit -m "docs(abfall_rp): record live verification; finalize push payload"
```

---

## Self-Review

**Spec coverage:**
- Push messages (FCM) → Tasks 6, 7, 8. ✓
- Abfuhrtermine calendar + per-category sensors → Tasks 2, 3, 5. ✓
- Cascading config flow + options → Task 4. ✓
- One `DeviceInfo`, cloud_push, firebase-messaging requirement → Tasks 1, 5, 8. ✓
- Error handling (403 → auth failed, HTML → api error, push failure non-fatal) → Tasks 2, 3, 6. ✓
- Open question (push street-binding) → Task 9 explicitly. ✓
- `is_maintenance` handling from spec §5: covered by coordinator surfacing `UpdateFailed`/keeping last data; a dedicated maintenance check is a nice-to-have, not blocking — note left for Task 9 follow-up.

**Placeholder scan:** no TBD/TODO; every code and test step carries real content. ✓

**Type consistency:** `CollectionEvent` fields, `next_event_for`/`slugs` names, `AbfallRuntimeData` shape, `SIGNAL_DISRUPTION`, and the message dict keys (`title`/`message`/`category`/`received_at`) are used identically across coordinator, sensor, push, and event tasks. ✓

**Known adaptation point:** the `firebase-messaging` `on_notification` callback arity and payload shape are library-version-specific; Task 6 flags verifying it against the installed version and adjusting the callback + its test together.
