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

# `POST /push_devices` requires a reminder time. It only drives the reminders
# selected via `tour_categories`, which stays empty here, so the value is inert.
_REMINDER_HOUR = 18
_REMINDER_MINUTE = 0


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
class PushAddress:
    """The address a push device is bound to in `POST /push_devices`.

    Verified on the live backend: it stores an address with every device and
    rejects the POST without one, so the registration mirrors the address of
    the config entry.
    """

    city_id: int
    city_name: str
    district_id: int
    district_name: str
    street_id: int | None
    street_name: str | None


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
        self, device_token: str, address: PushAddress, *, language: str = "de"
    ) -> None:
        """Register an FCM device token with the backend so it receives pushes.

        Verified against the live backend on 2026-09-03: a missing `time_hour`
        answers HTTP 400 `Undefined array key`, so that key is mandatory;
        `time_minute` is sent alongside it because the backend evidently reads
        both keys the same way (inferred, not directly observed). Every POST
        creates a new record instead of updating an existing one -- hence the
        caller only registers a token that changed. `tour_categories` stays
        empty on purpose: it selects the collection reminders, which Home
        Assistant already derives from the calendar, so only the provider's
        disruption messages remain.
        """
        payload = {
            "device_token": device_token,
            "push_service": "fcm",
            "platform": "android",
            "language": language,
            "locale": language,
            "enabled": True,
            "time_hour": _REMINDER_HOUR,
            "time_minute": _REMINDER_MINUTE,
            "city_id": address.city_id,
            "city_str": address.city_name,
            "district_id": address.district_id,
            "district_str": address.district_name,
            # Convention for districts without streets (no street selected).
            "street_id": address.street_id or 0,
            "street_str": address.street_name or "",
            "tour_categories": [],
        }
        await self._request("POST", "push_devices", json_body=payload)
