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
