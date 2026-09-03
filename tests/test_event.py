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
