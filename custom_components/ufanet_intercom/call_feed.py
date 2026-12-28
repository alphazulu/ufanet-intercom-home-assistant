"""Read-only combined intercom feed with bounded on-demand account history."""

from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import datetime, timezone
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from .api import UfanetApiError
from .const import DOMAIN

SERVICE_GET_CALL_FEED = "get_call_feed"
_CACHE_SECONDS = 60
_PAGE_SIZE = 25
_MAX_PAGES = 4
_MAX_CALLS = 100


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def call_feed_row(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Keep only opaque identity, camera mapping and absolute time in memory."""
    camera = raw.get("camera_number")
    timestamp = _timestamp(raw.get("called_at"))
    uuid = raw.get("uuid")
    if not camera or timestamp is None or not isinstance(uuid, str) or not uuid:
        return None
    return {
        "id": hashlib.sha256(f"{camera}\0{uuid}".encode()).hexdigest()[:32],
        "camera_number": str(camera),
        "called_at": timestamp.isoformat(),
    }


def merge_feed(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate and bound recent rows (all timestamps are normalized UTC)."""
    rows = {row["id"]: row for group in groups for row in group}
    return sorted(rows.values(), key=lambda row: (row["called_at"], row["id"]), reverse=True)[
        :_MAX_CALLS
    ]


async def _fetch_history(runtime: dict[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """Coalesce requests and retain previous history on a failed refresh."""
    lock = runtime.setdefault("call_feed_lock", asyncio.Lock())
    async with lock:
        cache = runtime.get("call_feed_history", (float("-inf"), [], False))
        if time.monotonic() - cache[0] < _CACHE_SECONDS:
            return cache[1], cache[2]
        rows = []
        try:
            for page in range(1, _MAX_PAGES + 1):
                raw_rows = await runtime["api"].async_get_call_history(
                    page=page, page_size=_PAGE_SIZE
                )
                rows.extend(
                    row
                    for raw in raw_rows
                    if isinstance(raw, dict) and (row := call_feed_row(raw)) is not None
                )
                if len(raw_rows) < _PAGE_SIZE:
                    break
        except UfanetApiError:
            rows = merge_feed(cache[1], rows)
            runtime["call_feed_history"] = (time.monotonic(), rows, False)
            return rows, False
        rows = merge_feed(rows)
        runtime["call_feed_history"] = (time.monotonic(), rows, True)
        return rows, True


def async_setup_call_feed_service(hass: HomeAssistant) -> None:
    """Admin-only account-wide feed, with explicit history requests only."""

    async def get_feed(call: ServiceCall) -> ServiceResponse:
        selected = call.data.get("config_entry_id")
        runtimes = hass.data.get(DOMAIN, {})
        entries = [
            (key, runtime)
            for key, runtime in runtimes.items()
            if isinstance(runtime, dict)
            and "call_coordinator" in runtime
            and "coordinator" in runtime
            and "api" in runtime
            and (selected is None or key == selected)
        ]
        if not entries:
            raise ServiceValidationError("No matching Ufanet account is loaded")
        all_rows = []
        incomplete = False
        for key, runtime in entries:
            history = runtime.get("call_feed_history", (None, [], False))[1]
            if call.data["load_history"]:
                history, success = await _fetch_history(runtime)
                incomplete |= not success
            else:
                incomplete |= not runtime.get("call_feed_history", (None, [], False))[2]
            if hass.data.get(DOMAIN, {}).get(key) is not runtime:
                incomplete = True
                continue
            coordinator = runtime["call_coordinator"]
            incomplete |= getattr(coordinator, "last_update_success", True) is False
            cached = getattr(coordinator, "recent_call_feed", [])
            if not isinstance(cached, list):
                cached = []
            latest = [
                row
                for raw in (coordinator.data or {}).values()
                if isinstance(raw, dict) and (row := call_feed_row(raw)) is not None
            ]
            devices = {
                str(skud["cctv_number"]): skud.get("custom_name")
                or skud.get("string_view")
                or "Ufanet"
                for skud in (runtime["coordinator"].data or {}).values()
                if isinstance(skud, dict) and skud.get("cctv_number")
            }
            # Never include unknown/deleted intercoms or raw camera/provider IDs.
            all_rows.extend(
                {
                    "id": row["id"],
                    "called_at": row["called_at"],
                    "intercom": devices[row["camera_number"]],
                }
                for row in merge_feed(history, cached, latest)
                if row["camera_number"] in devices
            )
        rows = merge_feed(all_rows)[: call.data["limit"]]
        return {"events": rows, "partial": incomplete}

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_GET_CALL_FEED,
        get_feed,
        schema=vol.Schema(
            {
                vol.Optional("config_entry_id"): cv.string,
                vol.Optional("load_history", default=False): cv.boolean,
                vol.Optional("limit", default=50): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=_MAX_CALLS)
                ),
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
