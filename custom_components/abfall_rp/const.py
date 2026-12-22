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

# Bus event fired on each incoming message (push or news post).
# Payload: {"title", "message", "category", "type" (stoerung/hinweis/erinnerung),
#           "source" (push/aktuelles), "received_at" (ISO string), "entry_id"}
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
