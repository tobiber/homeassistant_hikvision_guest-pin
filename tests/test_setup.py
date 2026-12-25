"""Tests for coordinator and setup against a real Home Assistant core.

Skipped unless ``requirements_test.txt`` is installed.
"""

import asyncio
import json
import threading
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from pytest_homeassistant_custom_component.common import (  # noqa: E402
    MockConfigEntry,
)

from custom_components.hikvision_userpin.const import DOMAIN  # noqa: E402
from custom_components.hikvision_userpin.coordinator import (  # noqa: E402
    HikvisionCoordinator,
)
from custom_components.hikvision_userpin.panel import HikvisionDataApiView  # noqa: E402

PKG = "custom_components.hikvision_userpin"
USERS = [{"name": "A", "employeeNo": "1"}]


def _event(minor, day, emp="1", major=5):
    return {
        "major": major,
        "minor": minor,
        "employeeNoString": emp,
        "time": f"2026-01-{day:02d}T08:00:00+01:00",
    }


class FakeClient:
    """Device double. ``gate`` blocks event searches while it is not set."""

    def __init__(self, by_code=None):
        self.by_code = by_code or {}
        self.calls = []
        self.users = USERS
        self.gate = threading.Event()
        self.gate.set()

    def search_users(self):
        if isinstance(self.users, Exception):
            raise self.users
        return self.users

    def search_events(self, start, end, *, major=0, minor=0, deadline=None):
        self.calls.append((major, minor, deadline))
        assert self.gate.wait(10)
        result = self.by_code.get((major, minor), [])
        if isinstance(result, Exception):
            raise result
        return [dict(ev) for ev in result]


# ---------------------------------------------------------------------------
# Coordinator: one search per event type
# ---------------------------------------------------------------------------

def _fetch(hass, client, **options):
    return HikvisionCoordinator(hass, client, options)._fetch_filtered_events()


async def test_event_types_are_queried_separately_and_merged(hass):
    client = FakeClient({
        (5, 75): [_event(75, 1), _event(75, 5), _event(75, 6, emp="99")],
        (5, 38): [_event(38, 3)],
        (5, 39): [_event(39, 4)],
    })
    events = _fetch(hass, client, protected_employee_nos="99")

    assert [c[:2] for c in client.calls] == [(5, 8), (5, 38), (5, 39), (5, 75)]
    assert len({c[2] for c in client.calls}) == 1  # one shared deadline
    assert [e["code"] for e in events] == ["5/75", "5/39", "5/38", "5/75"]
    assert events[0]["description"] == "Authentifizierung erfolgreich (FaceID)"


async def test_no_duplicates_if_device_ignores_the_filter(hass):
    everything = [_event(75, 1), _event(38, 2), _event(121, 3, major=3)]
    client = FakeClient({(5, 75): everything, (5, 38): everything})
    events = _fetch(hass, client, allowed_events="5/75,5/38")
    assert [e["code"] for e in events] == ["5/38", "5/75"]


async def test_one_failing_event_type_does_not_hide_the_others(hass, caplog):
    client = FakeClient({(5, 75): [_event(75, 1)], (5, 38): ConnectionError("x")})
    assert len(_fetch(hass, client, allowed_events="5/75,5/38")) == 1
    assert "5/38 failed" in caplog.text


async def test_all_event_types_failing_raises(hass):
    client = FakeClient({(5, 75): ConnectionError("x")})
    with pytest.raises(ConnectionError):
        _fetch(hass, client, allowed_events="5/75")


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

@pytest.fixture
async def setup_entry(hass, enable_custom_integrations):
    """Return a function that sets up a config entry with a fake client."""
    # The frontend stack is irrelevant here; only the integration itself runs.
    hass.config.components.update({"frontend", "http", "lovelace", "panel_custom"})
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    clients = []

    async def _setup(client):
        clients.append(client)
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={"base_url": "http://device", "username": "u", "password": "p"},
        )
        entry.add_to_hass(hass)
        with patch(f"{PKG}.HikvisionClient", return_value=client):
            assert await hass.config_entries.async_setup(entry.entry_id)
        return entry

    with (
        patch(f"{PKG}.add_extra_js_url"),
        patch(f"{PKG}.async_register_panel", AsyncMock()),
        patch(f"{PKG}.async_unregister_panel"),
    ):
        yield _setup
        for client in clients:
            client.gate.set()
        for entry in hass.config_entries.async_entries(DOMAIN):
            await hass.config_entries.async_unload(entry.entry_id)


def _state(hass, suffix):
    states = [s for s in hass.states.async_all("sensor") if s.entity_id.endswith(suffix)]
    assert len(states) == 1
    return states[0]


async def _api_data(hass):
    request = MagicMock(app={"hass": hass}, query={})
    return json.loads((await HikvisionDataApiView().get(request)).body)


async def test_slow_events_do_not_block_setup(hass, setup_entry):
    client = FakeClient({(5, 75): [_event(75, 1)]})
    client.gate.clear()  # the device does not answer event searches

    entry = await asyncio.wait_for(setup_entry(client), 5)
    # HA start waits for this; background tasks must not count.
    await asyncio.wait_for(hass.async_block_till_done(), 5)

    assert entry.state is ConfigEntryState.LOADED
    assert _state(hass, "user_count").state == "1"
    assert _state(hass, "last_event").state == "unknown"
    data = await _api_data(hass)
    assert data["users"] == USERS
    assert data["events"] == []
    assert data["events_loading"] is True

    # A refresh while events are pending updates users and does not wait.
    coordinator = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    client.users = USERS * 2
    await asyncio.wait_for(coordinator.async_refresh(), 5)
    assert _state(hass, "user_count").state == "2"

    client.gate.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _state(hass, "last_event").state.startswith("Authentifizierung")
    assert _state(hass, "user_count").state == "2"
    data = await _api_data(hass)
    assert len(data["events"]) == 1
    assert data["events_loading"] is False


async def test_failed_initial_events_are_retried_by_the_next_poll(hass, setup_entry):
    codes = [(5, 75), (5, 38), (5, 39), (5, 8)]
    client = FakeClient({code: ConnectionError("x") for code in codes})
    entry = await setup_entry(client)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.state is ConfigEntryState.LOADED
    assert _state(hass, "user_count").state == "1"
    assert _state(hass, "last_event").state == "unknown"

    client.by_code = {(5, 75): [_event(75, 1)]}
    await hass.data[DOMAIN][entry.entry_id]["coordinator"].async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "last_event").state.startswith("Authentifizierung")


async def test_unreachable_device_recovers_with_the_next_poll(hass, setup_entry):
    client = FakeClient({(5, 75): [_event(75, 1)]})
    client.users = ConnectionError("offline")
    entry = await setup_entry(client)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert client.calls == []
    assert (await _api_data(hass))["events_loading"] is False

    client.users = USERS
    await hass.data[DOMAIN][entry.entry_id]["coordinator"].async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, "last_event").state.startswith("Authentifizierung")


async def test_unload_while_events_are_loading(hass, setup_entry):
    client = FakeClient()
    client.gate.clear()
    entry = await setup_entry(client)
    assert await asyncio.wait_for(hass.config_entries.async_unload(entry.entry_id), 5)
    assert entry.state is ConfigEntryState.NOT_LOADED
