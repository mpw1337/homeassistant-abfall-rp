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
