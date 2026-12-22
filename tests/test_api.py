"""Tests for the SCRAPP backend client."""

from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.abfall_rp.api import (
    PushAddress,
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

# The two addresses verified against the live backend on 2026-09-03.
SCHIFFERSTADT = PushAddress(
    city_id=84,
    city_name="Schifferstadt",
    district_id=759,
    district_name="Schifferstadt",
    street_id=3696,
    street_name="Adelheid-Braun-Straße",
)
BOBENHEIM = PushAddress(
    city_id=60,
    city_name="Bobenheim-Roxheim",
    district_id=724,
    district_name="Bobenheim-Roxheim",
    street_id=None,
    street_name=None,
)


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
    await client.register_push_device("FCMTOKEN123", SCHIFFERSTADT, ["bioabfall"])
    assert aioclient_mock.call_count == 1
    method, url, data, _headers = aioclient_mock.mock_calls[0]
    assert method == "POST"
    assert url.query["tenant_token"] == TENANT_TOKEN
    assert data == {
        "device_token": "FCMTOKEN123",
        # "fcm" is accepted too, but nothing was ever delivered to such a device.
        "push_service": "android",
        "interval": "1",
        # Mandatory: the backend reads both keys unguarded and answers HTTP 400
        # `Undefined array key "time_hour"` when they are missing.
        "time_hour": 18,
        "time_minute": 0,
        "city_id": 84,
        "city_str": "Schifferstadt",
        "district_id": 759,
        "district_str": "Schifferstadt",
        "street_id": 3696,
        "street_str": "Adelheid-Braun-Straße",
        "tour_categories": ["bioabfall"],
    }


async def test_register_push_device_sends_zeroes_without_street(
    client, aioclient_mock: AiohttpClientMocker
):
    """A district without streets registers street_id 0 and an empty street_str."""
    aioclient_mock.post(f"{API_BASE}/push_devices", params=TOKEN, json={"id": 2})
    await client.register_push_device("FCMTOKEN456", BOBENHEIM, [])
    _method, _url, data, _headers = aioclient_mock.mock_calls[0]
    assert data["street_id"] == 0
    assert data["street_str"] == ""
    assert data["district_id"] == 724
    assert data["district_str"] == "Bobenheim-Roxheim"


async def test_unregister_push_device(client, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.delete(
        f"{API_BASE}/push_devices/abc:DEF_1-2",
        params=TOKEN,
        json={"message": "Deleted", "success": True},
    )
    await client.unregister_push_device("abc:DEF_1-2")
    assert aioclient_mock.call_count == 1


async def test_get_tour_category_slugs(client, aioclient_mock: AiohttpClientMocker):
    aioclient_mock.get(
        f"{API_BASE}/tour_categories",
        params={**TOKEN, "limit": "-1"},
        json={
            "data": [{"id": 1, "slug": "restabfall"}, {"id": 5, "slug": "bioabfall"}]
        },
    )
    assert await client.get_tour_category_slugs() == ["restabfall", "bioabfall"]


async def test_get_posts_skips_drafts_and_strips_html(
    client, aioclient_mock: AiohttpClientMocker
):
    row = {
        "id": 125,
        "title": "Aktueller Hinweis ",
        "content": (
            "<p>Abfuhr bis in die <strong>sp&auml;ten</strong>&nbsp;Abendstunden."
            "</p><p>Danke</p>"
        ),
        "published_at": "2026-12-22T07:00:00.000000Z",
        "draft": 0,
    }
    aioclient_mock.get(
        f"{API_BASE}/posts",
        params={**TOKEN, "limit": "-1"},
        json={
            "data": [
                row,
                {**row, "id": 126, "draft": 1},
                {**row, "id": 127, "published_at": None},
            ]
        },
    )
    posts = await client.get_posts()
    assert [post.id for post in posts] == [125]
    assert posts[0].title == "Aktueller Hinweis"
    assert posts[0].text == "Abfuhr bis in die späten Abendstunden.\nDanke"
    assert posts[0].published_at.isoformat() == "2026-12-22T07:00:00+00:00"
