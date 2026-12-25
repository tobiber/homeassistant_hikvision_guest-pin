"""DataUpdateCoordinator for Hikvision User & PIN Control."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Set

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import HikvisionClient, describe_event
from .const import (
    CONF_ALLOWED_EVENTS,
    CONF_PROTECTED_EMPLOYEE_NOS,
    CONF_SCAN_INTERVAL,
    DEFAULT_ALLOWED_EVENTS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_MAX_DURATION,
)
from .client import parse_event_codes, to_set

_LOGGER = logging.getLogger(__name__)


class HikvisionCoordinator(DataUpdateCoordinator):
    """Coordinator that polls users and events from a Hikvision device."""

    def __init__(
        self,
        hass: HomeAssistant,
        client: HikvisionClient,
        entry_options: dict,
        scan_interval: int | None = None,
    ) -> None:
        self.client = client
        self._entry_options = entry_options
        self._events_loading = True
        interval = scan_interval or entry_options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )

    def _get_protected_nos(self) -> Set[str]:
        raw = self._entry_options.get(CONF_PROTECTED_EMPLOYEE_NOS, "")
        return to_set(raw)

    def _get_allowed_events(self) -> Set[tuple]:
        raw = self._entry_options.get(CONF_ALLOWED_EVENTS, "")
        return parse_event_codes(raw, DEFAULT_ALLOWED_EVENTS)

    @property
    def events_loading(self) -> bool:
        """Return True until the initial event fetch has finished."""
        return self._events_loading

    async def _async_update_data(self) -> Dict[str, Any]:
        """Fetch users and events from the device.

        Until the initial event fetch has finished, only users are fetched, so
        that setup never waits for events. async_load_initial_events() adds
        the events afterwards.
        """
        try:
            users = await self.hass.async_add_executor_job(
                self.client.search_users
            )
            if self._events_loading:
                return {"users": users, "events": []}
            events = await self.hass.async_add_executor_job(
                self._fetch_filtered_events
            )
        except Exception as err:
            raise UpdateFailed(f"Error communicating with device: {err}") from err
        return {"users": users, "events": events}

    async def async_load_initial_events(self) -> None:
        """Fetch events for the first time; runs as a background task.

        On failure the next regular poll simply tries again.
        """
        events: List[Dict[str, Any]] | None = None
        try:
            # Without users the device is unreachable, so do not even try.
            if self.data is not None:
                events = await self.hass.async_add_executor_job(
                    self._fetch_filtered_events
                )
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning(
                "Initial event fetch failed (%s) – retrying with the next poll",
                err,
            )
        finally:
            self._events_loading = False

        if events is not None:
            # Users may have been refreshed in the meantime, so merge. This
            # deliberately leaves last_update_success and the poll schedule
            # alone.
            self.data = {**self.data, "events": events}
            self.async_update_listeners()

    def _fetch_filtered_events(self, days: int = 7) -> List[Dict[str, Any]]:
        """Fetch device events, one search per allowed type (runs in executor).

        Filtering on the device matters: an unfiltered search also returns
        remote arm/disarm events, which can make up 99 % of the log.
        """
        end = datetime.now()
        start = end - timedelta(days=days)
        deadline = time.monotonic() + EVENT_MAX_DURATION
        protected = self._get_protected_nos()
        filtered: List[Dict[str, Any]] = []
        succeeded = False
        last_error: Exception | None = None

        for code in sorted(self._get_allowed_events()):
            try:
                events = self.client.search_events(
                    start, end, major=code[0], minor=code[1], deadline=deadline,
                )
            except ConnectionError as err:
                # One failing type (e.g. a code the firmware does not know)
                # must not hide the others.
                _LOGGER.warning(
                    "Event search for %s/%s failed: %s", code[0], code[1], err,
                )
                last_error = err
                continue
            succeeded = True
            kept = self._filter_events(events, code, protected)
            _LOGGER.debug(
                "AcsEvent %s/%s: %s events, %s after filtering",
                code[0], code[1], len(events), len(kept),
            )
            filtered.extend(kept)

        if last_error is not None and not succeeded:
            raise last_error

        def sort_key(ev: Dict[str, Any]):
            t = ev.get("time") or ev.get("Time") or ""
            try:
                return datetime.fromisoformat(t)
            except Exception:
                return datetime.min

        return sorted(filtered, key=sort_key, reverse=True)

    @staticmethod
    def _filter_events(
        events: List[Dict[str, Any]], code: tuple, protected: Set[str]
    ) -> List[Dict[str, Any]]:
        """Keep unprotected events of exactly the requested type.

        Comparing with the requested type instead of all allowed types avoids
        duplicates if a firmware ignores major/minor in the search condition.
        """
        kept: List[Dict[str, Any]] = []
        for ev in events:
            emp = ev.get("employeeNoString") or ev.get("employeeNo") or ""
            if emp and emp in protected:
                continue
            major = ev.get("major")
            minor = ev.get("minor")
            if isinstance(major, str) and major.isdigit():
                major = int(major)
            if isinstance(minor, str) and minor.isdigit():
                minor = int(minor)
            if (major, minor) != code:
                continue
            ev["code"] = f"{major}/{minor}"
            ev["description"] = describe_event(major, minor)
            kept.append(ev)
        return kept

    def update_options(self, options: dict) -> None:
        """Update options and recalculate interval."""
        self._entry_options = options
        interval = options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        self.update_interval = timedelta(seconds=interval)
