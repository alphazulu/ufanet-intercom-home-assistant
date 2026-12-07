"""Tests for intercom and call-history coordinators."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.ufanet_intercom.api import (
    UfanetAuthError,
    UfanetConnectionError,
)
from custom_components.ufanet_intercom.coordinator import (
    UfanetCallCoordinator,
    UfanetCoordinator,
    UfanetKeyPassageCoordinator,
    _PassageCursor,
    _advance_passage_cursor,
    _event_timestamp,
    _parse_passage_cursors,
)


def _api() -> MagicMock:
    api = MagicMock()
    api.async_get_skuds = AsyncMock(return_value=[])
    api.async_get_call_history = AsyncMock(return_value=[])
    api.async_get_call_media = AsyncMock(return_value={})
    return api


def _passage_page(*results: dict) -> dict:
    return {
        "count": len(results),
        "current_page": 0,
        "page_count": 1 if results else 0,
        "page_size": 25,
        "results": list(results),
    }


def _passage(key_id: int, key_name: str, timestamp: int) -> dict:
    return {
        "key_id": key_id,
        "key_name": key_name,
        "timestamp": timestamp,
    }


def _passage_coordinator(hass, *, stored=None):
    api = MagicMock()
    api.async_get_key_recording_intercom_ids = AsyncMock(return_value={7})
    api.async_get_physical_keys = AsyncMock(return_value=[])
    api.async_get_key_passage_history = AsyncMock(return_value=_passage_page())
    coordinator = UfanetKeyPassageCoordinator(hass, api, "entry", {7})
    store = MagicMock()
    store.async_load = AsyncMock(return_value=stored)
    store.async_save = AsyncMock()
    coordinator._store = store  # noqa: SLF001
    return coordinator, api, store


@pytest.mark.asyncio
async def test_intercom_coordinator_indexes_items_and_uses_configured_interval(hass) -> None:
    api = _api()
    api.async_get_skuds.return_value = [
        {"id": "7", "title": "Front"},
        {"id": 8, "title": "Back"},
    ]
    coordinator = UfanetCoordinator(hass, api, scan_interval_seconds=123)

    result = await coordinator._async_update_data()  # noqa: SLF001

    assert list(result) == [7, 8]
    assert result[7]["title"] == "Front"
    assert coordinator.scan_interval_seconds == 123
    assert coordinator.update_interval.total_seconds() == 123


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (UfanetAuthError("expired"), ConfigEntryAuthFailed),
        (UfanetConnectionError("offline"), UpdateFailed),
    ],
)
async def test_intercom_coordinator_maps_api_errors(hass, error, expected) -> None:
    api = _api()
    api.async_get_skuds.side_effect = error
    coordinator = UfanetCoordinator(hass, api)

    with pytest.raises(expected):
        await coordinator._async_update_data()  # noqa: SLF001


@pytest.mark.asyncio
async def test_key_passage_empty_baseline_allows_first_future_event(hass) -> None:
    coordinator, api, store = _passage_coordinator(hass)
    await coordinator.async_initialize()

    first = await coordinator._async_update_data()  # noqa: SLF001

    assert first == {7: {"key_count": 0, "last_passage_at": None}}
    assert coordinator.new_passages == {}
    saved = store.async_save.await_args.args[0]
    assert saved == {"intercoms": {"7": {"timestamp": 0, "key_ids": []}}}

    api.async_get_physical_keys.return_value = [
        {"key_id": 11, "devices": (7,)}
    ]
    api.async_get_key_passage_history.return_value = _passage_page(
        _passage(11, "Private key name", 1_788_220_800)
    )

    second = await coordinator._async_update_data()  # noqa: SLF001

    assert second == {7: {"key_count": 1, "last_passage_at": 1_788_220_800}}
    assert coordinator.new_passages == {
        7: [
            {
                "key_name": "Private key name",
                "occurred_at": "2026-09-01T00:00:00+00:00",
            }
        ]
    }


@pytest.mark.asyncio
async def test_key_passage_cursor_survives_reload_and_handles_same_second(hass) -> None:
    baseline = _passage(11, "First private name", 1_788_220_800)
    coordinator, api, store = _passage_coordinator(hass)
    api.async_get_key_passage_history.return_value = _passage_page(baseline)
    await coordinator.async_initialize()
    await coordinator._async_update_data()  # noqa: SLF001
    stored = store.async_save.await_args.args[0]

    restarted, restarted_api, restarted_store = _passage_coordinator(
        hass,
        stored=stored,
    )
    restarted_api.async_get_key_passage_history.return_value = _passage_page(
        baseline,
        _passage(12, "Second private name", 1_788_220_800),
        _passage(13, "Latest private name", 1_788_220_801),
    )
    await restarted.async_initialize()

    await restarted._async_update_data()  # noqa: SLF001

    assert restarted.new_passages == {
        7: [
            {
                "key_name": "Second private name",
                "occurred_at": "2026-09-01T00:00:00+00:00",
            },
            {
                "key_name": "Latest private name",
                "occurred_at": "2026-09-01T00:00:01+00:00",
            },
        ]
    }
    serialized = restarted_store.async_save.await_args.args[0]
    assert serialized == {
        "intercoms": {"7": {"timestamp": 1_788_220_801, "key_ids": [13]}}
    }
    assert "private" not in str(serialized).lower()

    await restarted._async_update_data()  # noqa: SLF001
    assert restarted.new_passages == {}


@pytest.mark.asyncio
async def test_failed_key_passage_poll_clears_transient_batch(hass) -> None:
    coordinator, api, _store = _passage_coordinator(
        hass,
        stored={"intercoms": {"7": {"timestamp": 0, "key_ids": []}}},
    )
    await coordinator.async_initialize()
    coordinator.new_passages = {7: [{"key_name": "must-not-replay"}]}
    api.async_get_key_recording_intercom_ids.side_effect = UfanetConnectionError(
        "offline"
    )

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()  # noqa: SLF001

    assert coordinator.new_passages == {}


def _event(
    uuid: str,
    called_at: str,
    camera: str | None = "CAM1",
) -> dict[str, str | None]:
    return {
        "uuid": uuid,
        "called_at": called_at,
        "camera_number": camera,
    }


def test_call_coordinator_reschedules_when_scan_interval_changes(hass) -> None:
    coordinator = UfanetCallCoordinator(hass, _api(), scan_interval_seconds=10)
    coordinator._listeners = {MagicMock(): None}  # noqa: SLF001
    coordinator._schedule_refresh = MagicMock()  # noqa: SLF001

    coordinator.async_set_scan_interval(300)

    assert coordinator.scan_interval_seconds == 300
    assert coordinator.update_interval.total_seconds() == 300
    coordinator._schedule_refresh.assert_called_once()  # noqa: SLF001

    coordinator.async_set_scan_interval(300)
    coordinator._schedule_refresh.assert_called_once()  # noqa: SLF001


@pytest.mark.asyncio
async def test_call_coordinator_first_poll_is_baseline_and_selects_latest_camera_event(
    hass,
) -> None:
    api = _api()
    api.async_get_call_history.return_value = [
        _event("older", "2026-08-28T09:00:00+00:00"),
        _event("latest", "2026-08-28T10:00:00Z"),
        _event("no-camera", "2026-08-28T11:00:00Z", None),
        {"uuid": ""},
        "garbage",
    ]
    api.async_get_call_media.side_effect = lambda uuid: {
        "preview": f"https://preview.invalid/{uuid}.jpg",
        "url": f"https://archive.invalid/{uuid}.mp4",
    }
    coordinator = UfanetCallCoordinator(hass, api)

    await coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    result = coordinator.data

    assert coordinator.new_calls == []
    assert coordinator._initialized is True  # noqa: SLF001
    assert coordinator._seen_uuids == {"older", "latest", "no-camera"}  # noqa: SLF001
    assert list(result) == ["CAM1"]
    assert result["CAM1"]["uuid"] == "latest"
    assert result["CAM1"]["preview_url"].endswith("latest.jpg")
    assert result["CAM1"]["archive_url"].endswith("latest.mp4")
    api.async_get_call_media.assert_awaited_once_with("latest")


@pytest.mark.asyncio
async def test_call_coordinator_emits_events_without_waiting_for_media(hass) -> None:
    api = _api()
    coordinator = UfanetCallCoordinator(hass, api)
    media_released = asyncio.Event()

    async def get_media(uuid):
        await media_released.wait()
        return {"preview": f"preview-{uuid}", "url": f"archive-{uuid}"}

    api.async_get_call_media.side_effect = get_media
    api.async_get_call_history.return_value = [
        _event("baseline", "2026-08-28T10:00:00Z"),
    ]
    await coordinator.async_refresh()
    api.async_get_call_history.return_value = [
        _event("newer", "2026-08-28T10:03:00Z", "CAM2"),
        _event("baseline", "2026-08-28T10:00:00Z", "CAM1"),
        _event("new-older", "2026-08-28T10:02:00Z", "CAM1"),
    ]
    try:
        await asyncio.wait_for(coordinator.async_refresh(), timeout=1)
        assert [item["uuid"] for item in coordinator.new_calls] == ["new-older", "newer"]
        assert "preview_url" not in coordinator.data["CAM1"]
        media_released.set()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert coordinator.data["CAM1"]["preview_url"] == "preview-new-older"
        assert coordinator.data["CAM2"]["archive_url"] == "archive-newer"
        assert "baseline" not in coordinator._media_cache
    finally:
        await coordinator.async_shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (UfanetAuthError("expired"), ConfigEntryAuthFailed),
        (UfanetConnectionError("offline"), UpdateFailed),
    ],
)
async def test_failed_call_poll_clears_transient_new_calls(hass, error, expected) -> None:
    api = _api()
    api.async_get_call_history.side_effect = error
    coordinator = UfanetCallCoordinator(hass, api)
    coordinator.new_calls = [{"uuid": "must-not-replay"}]

    with pytest.raises(expected):
        await coordinator._async_update_data()  # noqa: SLF001

    assert coordinator.new_calls == []


@pytest.mark.asyncio
async def test_media_cache_reuses_then_refreshes_by_monotonic_age(hass) -> None:
    api = _api()
    api.async_get_call_media.side_effect = [
        {"preview": "preview-1", "url": "archive-1"},
        {"preview": "preview-2", "url": "archive-2"},
    ]
    coordinator = UfanetCallCoordinator(hass, api, media_refresh_seconds=30)
    event = _event("same", "2026-08-28T10:00:00Z")

    first = await coordinator._async_enrich_media(event)  # noqa: SLF001
    second = await coordinator._async_enrich_media(event)  # noqa: SLF001

    cached_at, media = coordinator._media_cache["same"]  # noqa: SLF001
    coordinator._media_cache["same"] = (cached_at - 31, media)  # noqa: SLF001

    third = await coordinator._async_enrich_media(event)  # noqa: SLF001

    assert first["preview_url"] == "preview-1"
    assert second["archive_url"] == "archive-1"
    assert third["preview_url"] == "preview-2"
    assert api.async_get_call_media.await_count == 2


@pytest.mark.asyncio
async def test_media_enrichment_is_best_effort_and_ignores_missing_uuid(hass) -> None:
    api = _api()
    coordinator = UfanetCallCoordinator(hass, api)

    assert await coordinator._async_enrich_media({"called_at": "x"}) == {  # noqa: SLF001
        "called_at": "x"
    }
    api.async_get_call_media.side_effect = UfanetConnectionError("offline")
    event = _event("u1", "2026-08-28T10:00:00Z")
    assert await coordinator._async_enrich_media(event) == event  # noqa: SLF001


@pytest.mark.asyncio
async def test_seen_uuid_memory_is_bounded_to_recent_page(hass) -> None:
    api = _api()
    coordinator = UfanetCallCoordinator(hass, api)
    coordinator._initialized = True  # noqa: SLF001
    coordinator._seen_uuids = {f"old-{idx}" for idx in range(251)}  # noqa: SLF001
    api.async_get_call_history.return_value = [
        _event("current-1", "2026-08-28T10:00:00Z"),
        _event("current-2", "2026-08-28T10:01:00Z"),
    ]

    await coordinator._async_update_data()  # noqa: SLF001

    assert coordinator._seen_uuids == {"current-1", "current-2"}  # noqa: SLF001
    assert [item["uuid"] for item in coordinator.new_calls] == [
        "current-1",
        "current-2",
    ]


def test_event_timestamp_handles_offsets_naive_and_invalid_values() -> None:
    assert _event_timestamp({"called_at": "2026-08-28T10:00:00+10:00"}) == datetime(
        2026, 8, 28, 0, 0, tzinfo=timezone.utc
    )
    assert _event_timestamp({"called_at": "2026-08-28T10:00:00"}) == datetime(
        2026, 8, 28, 10, 0, tzinfo=timezone.utc
    )
    assert _event_timestamp({"called_at": "not-a-date"}) == datetime.min.replace(
        tzinfo=timezone.utc
    )
    assert _event_timestamp({}) == datetime.min.replace(tzinfo=timezone.utc)


@pytest.mark.parametrize("failure", ["no capability", "unauthorized", "store"])
async def test_key_passage_coordinator_optional_failure_paths(hass, failure):
    api = _api()
    api.async_get_key_recording_intercom_ids = AsyncMock(return_value=set() if failure == "no capability" else {7})
    api.async_get_physical_keys = AsyncMock(return_value=[{"devices": [7, 404]}])
    api.async_get_key_passage_history = AsyncMock(return_value=_passage_page({
        "key_id": 1, "key_name": "Fixture", "timestamp": 1_700_000_000,
    }))
    if failure == "unauthorized":
        api.async_get_physical_keys.side_effect = UfanetAuthError("fixture")
    coordinator = UfanetKeyPassageCoordinator(hass, api, "fixture", {7})
    coordinator._store = SimpleNamespace(
        async_load=AsyncMock(side_effect=OSError("bad state")),
        async_save=AsyncMock(side_effect=OSError("read-only storage")),
    )
    await coordinator.async_initialize()
    assert not coordinator._cursors
    if failure == "no capability":
        assert await coordinator._async_update_data() == {}
        api.async_get_physical_keys.assert_not_awaited()
    elif failure == "unauthorized":
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_update_data()
    else:
        with pytest.raises(UpdateFailed, match="save key-passage"):
            await coordinator._async_update_data()
        assert not coordinator._cursors
        assert not coordinator.new_passages


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"intercoms": []}, "schema"),
        ({"intercoms": {"7": None}}, "item"),
        ({"intercoms": {"invalid": {}}}, "intercom"),
        ({"intercoms": {"7": {"timestamp": 1, "key_ids": [False]}}}, "fields"),
    ],
)
def test_malformed_key_passage_cursors_are_rejected(payload, message):
    with pytest.raises((TypeError, ValueError), match=message):
        _parse_passage_cursors(payload)


def test_late_key_passage_page_cannot_move_cursor_backwards():
    cursor = _PassageCursor(200, frozenset({1}))
    older = {"key_id": 9, "timestamp": 100, "key_name": "Fixture"}
    assert _advance_passage_cursor(cursor, [older]) == (cursor, [])


async def test_call_coordinator_reuses_media_until_expiry_and_cancels_pending_on_shutdown(hass):
    api = _api()
    api.async_get_call_history.return_value = [
        _event("fixture", "2026-01-02T03:04:05Z"),
        _event("older", "2026-01-01T03:04:05Z"),
    ]
    api.async_get_call_media.return_value = {"preview": "https://example.invalid/fixture"}
    coordinator = UfanetCallCoordinator(hass, api)
    listener = MagicMock()
    remove = coordinator.async_add_listener(listener)
    coordinator.async_set_scan_interval(33)
    await coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    await coordinator.async_refresh()
    assert coordinator.data["CAM1"]["uuid"] == "fixture"
    assert coordinator.data["CAM1"]["preview_url"].endswith("/fixture")
    api.async_get_call_media.assert_awaited_once_with("fixture")

    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def blocked(_uuid):
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()

    api.async_get_call_media.side_effect = blocked
    api.async_get_call_history.return_value = [_event("new", "2026-01-02T04:04:05Z")]
    await coordinator.async_refresh()
    await asyncio.wait_for(started.wait(), 1)
    await coordinator.async_shutdown()
    assert cancelled.is_set()
    assert not coordinator._media_tasks
    assert not coordinator._media_cache
    remove()


def test_call_polling_updates_interval_before_any_entity_subscribes(hass):
    coordinator = UfanetCallCoordinator(hass, _api())
    coordinator._schedule_refresh = MagicMock()
    coordinator.async_set_scan_interval(33)
    assert coordinator.update_interval.total_seconds() == 33
    coordinator._schedule_refresh.assert_not_called()


async def test_repeated_call_poll_keeps_one_media_task_and_supersedes_it(hass):
    api = _api()
    api.async_get_call_history.return_value = [_event("previous", "2026-01-02T03:04:05Z")]
    pending = asyncio.Event()
    cancelled = asyncio.Event()

    async def get_media(uuid):
        if uuid != "previous":
            return {"preview": "https://example.invalid/current"}
        pending.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            # A provider client can finish a response as cancellation arrives.
            cancelled.set()
            return {"preview": "https://example.invalid/stale"}

    api.async_get_call_media.side_effect = get_media
    coordinator = UfanetCallCoordinator(hass, api)
    try:
        await coordinator.async_refresh()
        await asyncio.wait_for(pending.wait(), 1)
        task = coordinator._media_tasks["CAM1"][1]
        await coordinator.async_refresh()
        assert coordinator._media_tasks["CAM1"][1] is task
        api.async_get_call_media.assert_awaited_once_with("previous")

        api.async_get_call_history.return_value = [_event("current", "2026-01-02T04:04:05Z")]
        await coordinator.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert cancelled.is_set()
        assert task.done()
        assert coordinator.data["CAM1"]["preview_url"].endswith("/current")
    finally:
        await coordinator.async_shutdown()
