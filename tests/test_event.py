"""Tests for the disruption event entity."""

from custom_components.abfall_rp.const import DOMAIN
from custom_components.abfall_rp.event import AbfallDisruptionEvent


def test_entity_declares_types_and_device():
    entity = AbfallDisruptionEvent("e1")
    assert entity.event_types == ["stoerung", "hinweis", "erinnerung"]
    assert entity.unique_id == "e1_disruption"
    assert entity.device_info["identifiers"] == {(DOMAIN, "e1")}
