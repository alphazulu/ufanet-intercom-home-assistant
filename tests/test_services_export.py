"""Integration-style tests for the local archive MP4 export service."""

from __future__ import annotations

from datetime import datetime, timezone
import asyncio
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_READ_ONLY
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized, UnknownUser
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.api import UfanetConnectionError, UfanetResponseError
from custom_components.ufanet_intercom.const import (
    CONF_EXPORT_AUTO_CLEANUP,
    DOMAIN,
    SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
    SERVICE_GET_ARCHIVE_RANGES,
    SERVICE_GET_ARCHIVE_URL,
    SERVICE_GET_CALL_EVENTS,
    SERVICE_GET_LAST_CALL_PREVIEW_URL,
    SERVICE_GET_RUNTIME_STATUS,
)
from custom_components.ufanet_intercom.services import (
    _find_existing_call_export_sync,
    async_setup_services,
)


def _install_runtime(hass, tmp_path: Path):
    hass.config.media_dirs = {"local": str(tmp_path)}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Export test",
        data={},
        unique_id="export-test",
    )
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "7")},
        name="Door",
    )

    api = MagicMock()
    api.async_get_camera = AsyncMock(return_value={"timezone": "UTC"})
    api.async_get_archive_url = AsyncMock(
        return_value={
            "url": "https://media.invalid/archive.m3u8?token=hidden",
            "start": 1_777_000_000,
            "duration": 30,
            "requested_duration": 30,
            "range_from": 1_776_999_900,
            "range_duration": 300,
            "vendor": "UMS",
        }
    )
    coordinator = SimpleNamespace(
        data={7: {"id": 7, "cctv_number": "CAM/1"}},
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "api": api,
        "coordinator": coordinator,
        "options": {CONF_EXPORT_AUTO_CLEANUP: False},
    }
    async_setup_services(hass, MagicMock())
    return device, api


@pytest.mark.asyncio
async def test_read_only_user_can_read_but_cannot_delete_camera_exports(hass, tmp_path):
    device, api = _install_runtime(hass, tmp_path)
    entry_id = next(iter(device.config_entries))
    er.async_get(hass).async_get_or_create(
        "camera", DOMAIN, "synthetic_camera",
        config_entry=hass.config_entries.async_get_entry(entry_id), device_id=device.id
    )
    await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    viewer = await hass.auth.async_create_user("Viewer", group_ids=[GROUP_ID_READ_ONLY])
    assert not viewer.is_admin
    context = Context(user_id=viewer.id)
    data = {"device_id": device.id}
    response = await hass.services.async_call(
        DOMAIN, "get_archive_url",
        {**data, "start": datetime(2026, 4, 5, tzinfo=timezone.utc)},
        blocking=True, return_response=True, context=context,
    )
    assert response["device_id"] == device.id
    api.async_get_archive_url.assert_awaited_once()

    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN, "delete_archive_export",
            {**data, "filename": "ufanet_CAM_2026-04-05_00-00-00_60s.mp4"},
            blocking=True, return_response=True, context=context,
        )


@pytest.mark.asyncio
async def test_overlapping_account_inventory_uses_the_device_owner(hass, tmp_path):
    device, api = _install_runtime(hass, tmp_path)
    entry = MockConfigEntry(domain=DOMAIN, title="Another account", data={})
    entry.add_to_hass(hass)
    other_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "7")}, name="Other door"
    )
    assert other_device.id != device.id
    other_api = MagicMock()
    hass.data[DOMAIN] = {
        entry.entry_id: {
            "api": other_api,
            "coordinator": SimpleNamespace(data={7: {"id": 7, "cctv_number": "CAM/1"}}),
        },
        **hass.data[DOMAIN],
    }
    await hass.services.async_call(
        DOMAIN, "get_archive_url",
        {"device_id": device.id, "start": datetime(2026, 4, 5, tzinfo=timezone.utc)},
        blocking=True, return_response=True,
    )
    api.async_get_archive_url.assert_awaited_once()
    other_api.async_get_archive_url.assert_not_called()


@pytest.mark.asyncio
async def test_cancelling_export_stops_child_and_removes_partial_file(hass, tmp_path):
    device, _api = _install_runtime(hass, tmp_path)
    process = MagicMock()
    communicating = asyncio.Event()
    stopped = asyncio.Event()

    async def communicate():
        communicating.set()
        await stopped.wait()
        return b"", b""

    process.communicate = communicate
    process.kill.side_effect = stopped.set

    async def spawn(*command, **kwargs):
        Path(command[-1]).write_bytes(b"partial")
        return process

    with patch("asyncio.create_subprocess_exec", side_effect=spawn):
        task = asyncio.create_task(hass.services.async_call(
            DOMAIN, SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
            {"device_id": device.id, "start": datetime(2026, 4, 5, tzinfo=timezone.utc)},
            blocking=True, return_response=True,
        ))
        await asyncio.wait_for(communicating.wait(), timeout=3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    process.kill.assert_called_once()
    assert not list((tmp_path / "ufanet_intercom").iterdir())


@pytest.mark.asyncio
async def test_archive_ranges_resolve_time_zone_asynchronously(
    hass,
    tmp_path: Path,
) -> None:
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_camera = AsyncMock(
        return_value={
            "timezone": "UTC",
            "tariff": {"name": "Archive", "dvr_hours": 120},
        }
    )
    api.async_get_archive_ranges = AsyncMock(
        return_value=[{"from": 1_777_000_000, "duration": 60}]
    )
    loader = AsyncMock(return_value=timezone.utc)

    with patch(
        "custom_components.ufanet_intercom.services.dt_util.async_get_time_zone",
        loader,
    ):
        response = await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_ARCHIVE_RANGES,
            {"device_id": device.id},
            blocking=True,
            return_response=True,
        )

    loader.assert_awaited_once_with("UTC")
    api.async_get_archive_ranges.assert_awaited_once_with("CAM/1")
    assert response["timezone"] == "UTC"
    assert response["count"] == 1
    assert response["archive_name"] == "Archive"


@pytest.mark.asyncio
async def test_archive_url_resolves_naive_start_with_async_time_zone(
    hass,
    tmp_path: Path,
) -> None:
    device, api = _install_runtime(hass, tmp_path)
    start = datetime(2026, 4, 5, 6, 7, 8)
    start_timestamp = int(start.replace(tzinfo=timezone.utc).timestamp())
    api.async_get_archive_url = AsyncMock(
        return_value={
            "url": "https://media.invalid/archive.m3u8?token=hidden",
            "start": start_timestamp,
            "duration": 60,
            "requested_duration": 60,
            "range_from": start_timestamp - 60,
            "range_duration": 180,
            "vendor": "UMS",
            "token_expires_at": None,
        }
    )
    loader = AsyncMock(return_value=timezone.utc)

    with patch(
        "custom_components.ufanet_intercom.services.dt_util.async_get_time_zone",
        loader,
    ):
        response = await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_ARCHIVE_URL,
            {"device_id": device.id, "start": start, "duration": 60},
            blocking=True,
            return_response=True,
        )

    loader.assert_awaited_once_with("UTC")
    api.async_get_archive_url.assert_awaited_once_with(
        "CAM/1",
        start_timestamp,
        60,
    )
    assert response["start"] == "2026-04-05T06:07:08+00:00"
    assert response["start_camera"] == "2026-04-05T06:07:08+00:00"


@pytest.mark.asyncio
async def test_call_events_resolve_time_zone_asynchronously(
    hass,
    tmp_path: Path,
) -> None:
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_call_history = AsyncMock(return_value=[])
    loader = AsyncMock(return_value=timezone.utc)

    with patch(
        "custom_components.ufanet_intercom.services.dt_util.async_get_time_zone",
        loader,
    ):
        response = await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_CALL_EVENTS,
            {"device_id": device.id, "date": "2026-04-05"},
            blocking=True,
            return_response=True,
        )

    loader.assert_awaited_once_with("UTC")
    api.async_get_call_history.assert_awaited_once_with(page=1, page_size=25)
    assert response["timezone"] == "UTC"
    assert response["date"] == "2026-04-05"
    assert response["events"] == []


@pytest.mark.asyncio
async def test_archive_download_service_exports_atomic_mp4_and_deduplicates_call(
    hass,
    tmp_path: Path,
) -> None:
    device, api = _install_runtime(hass, tmp_path)

    async def fake_exec(*args, **kwargs):
        temporary_path = Path(args[-1])
        assert temporary_path.name.startswith(".ufanet_intercom_")
        temporary_path.write_bytes(b"mp4-data")
        process = MagicMock()
        process.returncode = 0
        process.communicate = AsyncMock(return_value=(b"", b""))
        process.kill = MagicMock()
        return process

    event_id = "call-uuid-1"
    with patch(
        "custom_components.ufanet_intercom.services.asyncio.create_subprocess_exec",
        side_effect=fake_exec,
    ) as exec_mock:
        result = await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
            {
                "device_id": device.id,
                "start": datetime.fromtimestamp(1_777_000_000, tz=timezone.utc),
                "duration": 30,
                "source": "call",
                "event_id": event_id,
            },
            blocking=True,
            return_response=True,
        )

    event_ref = hashlib.sha256(event_id.encode()).hexdigest()[:12]
    assert result["existing"] is False
    assert result["source"] == "call"
    assert result["event_ref"] == event_ref
    assert result["filename"].endswith(f"_call_{event_ref}.mp4")
    assert result["content_length"] == len(b"mp4-data")
    assert result["media_content_id"].startswith("media-source://media_source/local/")
    assert (tmp_path / "ufanet_intercom" / result["filename"]).read_bytes() == b"mp4-data"
    assert not list((tmp_path / "ufanet_intercom").glob(".*.part.mp4"))
    exec_mock.assert_awaited_once()
    api.async_get_archive_url.assert_awaited_once()

    executor_targets = []

    async def recording_executor(target, *args):
        executor_targets.append(target)
        return target(*args)

    with (
        patch.object(
            hass,
            "async_add_executor_job",
            AsyncMock(side_effect=recording_executor),
        ),
        patch(
            "custom_components.ufanet_intercom.services.asyncio.create_subprocess_exec",
            side_effect=AssertionError(
                "ffmpeg must not run for an existing call export"
            ),
        ) as second_exec,
    ):
        existing = await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
            {
                "device_id": device.id,
                "start": datetime.fromtimestamp(1_777_000_000, tz=timezone.utc),
                "duration": 30,
                "source": "call",
                "event_id": event_id,
            },
            blocking=True,
            return_response=True,
        )

    assert existing["existing"] is True
    assert existing["filename"] == result["filename"]
    assert _find_existing_call_export_sync in executor_targets
    second_exec.assert_not_awaited()


@pytest.mark.asyncio
async def test_runtime_status_includes_only_safe_image_health(
    hass,
    tmp_path: Path,
) -> None:
    device, api = _install_runtime(hass, tmp_path)
    api.diagnostic_auth_state.return_value = {"ufanet_access_present": True}
    image_status = MagicMock()
    image_status.status.return_value = {
        "configured": True,
        "ffmpeg_available": True,
        "ready": True,
        "loading": False,
        "preview_available": True,
        "preview_https_upgraded": True,
        "success_count": 1,
        "failure_count": 0,
        "consecutive_failures": 0,
        "last_success_at": "2026-08-31T01:00:00+00:00",
        "last_error_at": None,
        "last_error_code": None,
        "last_error_type": None,
        "repair_issue_active": False,
    }
    runtime = next(iter(hass.data[DOMAIN].values()))
    runtime["image_status_manager"] = image_status

    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_RUNTIME_STATUS,
        {"device_id": device.id},
        blocking=True,
        return_response=True,
    )
    serialized = json.dumps(result)

    assert result["last_call_image"]["ready"] is True
    assert result["last_call_image"]["ffmpeg_available"] is True
    assert result["last_call_image"]["preview_https_upgraded"] is True
    assert "preview_url" not in serialized
    assert "archive_url" not in serialized
    assert "token=" not in serialized
    image_status.status.assert_called_once_with(7)


@pytest.mark.asyncio
async def test_preview_url_is_returned_only_by_explicit_response_service(
    hass,
    tmp_path: Path,
) -> None:
    device, api = _install_runtime(hass, tmp_path)
    preview_url = "http://media.invalid/call.mp4?token=EXPLICIT-SECRET"
    api.async_get_call_media = AsyncMock(return_value={"preview": preview_url})
    runtime = next(iter(hass.data[DOMAIN].values()))
    runtime["call_coordinator"] = SimpleNamespace(
        data={
            "CAM/1": {
                "uuid": "call-1",
                "called_at": "2026-08-31T11:22:33+10:00",
            }
        }
    )

    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_LAST_CALL_PREVIEW_URL,
        {"device_id": device.id},
        blocking=True,
        return_response=True,
    )

    assert result["url"] == preview_url.replace("http://", "https://", 1)
    assert result["https_upgraded"] is True
    assert result["called_at"] == "2026-08-31T11:22:33+10:00"
    api.async_get_call_media.assert_awaited_once_with("call-1")


@pytest.mark.asyncio
async def test_preview_service_does_not_expose_private_api_error_text(
    hass,
    tmp_path: Path,
) -> None:
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_call_media = AsyncMock(
        side_effect=UfanetResponseError(
            "https://media.invalid/call.mp4?token=PRIVATE-ERROR-TOKEN"
        )
    )
    runtime = next(iter(hass.data[DOMAIN].values()))
    runtime["call_coordinator"] = SimpleNamespace(
        data={"CAM/1": {"uuid": "call-1"}}
    )

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_LAST_CALL_PREVIEW_URL,
            {"device_id": device.id},
            blocking=True,
            return_response=True,
        )

    message = str(err.value)
    assert "PRIVATE-ERROR-TOKEN" not in message
    assert "media.invalid" not in message


@pytest.mark.asyncio
async def test_preview_service_returns_only_safe_url_validation_code(
    hass,
    tmp_path: Path,
) -> None:
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_call_media = AsyncMock(
        return_value={
            "preview": "ftp://media.invalid/call.mp4?token=PRIVATE-URL-TOKEN"
        }
    )
    runtime = next(iter(hass.data[DOMAIN].values()))
    runtime["call_coordinator"] = SimpleNamespace(
        data={"CAM/1": {"uuid": "call-1"}}
    )

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_LAST_CALL_PREVIEW_URL,
            {"device_id": device.id},
            blocking=True,
            return_response=True,
        )

    message = str(err.value)
    assert "unsupported_scheme" in message
    assert "PRIVATE-URL-TOKEN" not in message
    assert "media.invalid" not in message


@pytest.mark.asyncio
async def test_archive_download_service_reports_ffmpeg_failure_and_cleans_partial(
    hass,
    tmp_path: Path,
) -> None:
    device, _ = _install_runtime(hass, tmp_path)

    async def fake_exec(*args, **kwargs):
        temporary_path = Path(args[-1])
        temporary_path.write_bytes(b"partial")
        process = MagicMock()
        process.returncode = 1
        process.communicate = AsyncMock(return_value=(b"", b"decoder failed"))
        process.kill = MagicMock()
        return process

    with patch(
        "custom_components.ufanet_intercom.services.asyncio.create_subprocess_exec",
        side_effect=fake_exec,
    ):
        with pytest.raises(HomeAssistantError, match="could not export") as err:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
                {
                    "device_id": device.id,
                    "start": datetime.fromtimestamp(1_777_000_000, tz=timezone.utc),
                    "duration": 30,
                },
                blocking=True,
                return_response=True,
            )

    assert "decoder failed" not in str(err.value)

    export_dir = tmp_path / "ufanet_intercom"
    assert not list(export_dir.glob(".*.part.mp4"))
    assert not list(export_dir.glob("*.mp4"))


@pytest.mark.asyncio
async def test_archive_download_service_maps_missing_ffmpeg_to_validation_error(
    hass,
    tmp_path: Path,
) -> None:
    device, _ = _install_runtime(hass, tmp_path)

    with patch(
        "custom_components.ufanet_intercom.services.asyncio.create_subprocess_exec",
        side_effect=FileNotFoundError,
    ):
        with pytest.raises(ServiceValidationError, match="ffmpeg executable"):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
                {
                    "device_id": device.id,
                    "start": datetime.fromtimestamp(1_777_000_000, tz=timezone.utc),
                    "duration": 30,
                },
                blocking=True,
                return_response=True,
            )


async def test_archive_library_lists_removes_and_cleans_only_selected_camera(hass, tmp_path):
    device, _api = _install_runtime(hass, tmp_path)
    root = tmp_path / "ufanet_intercom"
    root.mkdir()
    target = root / "ufanet_CAM_1_2026-04-04_00-00-00_60s.mp4"
    removable = root / "ufanet_CAM_1_2026-04-04_01-00-00_60s.mp4"
    unrelated = root / "ufanet_CAM_1_other_2026-04-04_00-00-00_60s.mp4"
    for path in (target, removable, unrelated):
        path.write_bytes(b"fixture")
        os.utime(path, (1, 1))

    async def call(service, **data):
        return await hass.services.async_call(
            DOMAIN, service, {"device_id": device.id, **data},
            blocking=True, return_response=True,
        )

    listed = await call("list_archive_exports")
    assert {item["filename"] for item in listed["items"]} == {target.name, removable.name}
    assert listed["total_bytes"] == 2 * len(b"fixture")
    assert (await call("delete_archive_export", filename=removable.name))["deleted"]
    with pytest.raises(ServiceValidationError, match="not found"):
        await call("delete_archive_export", filename=removable.name)
    cleaned = await call("cleanup_archive_exports", retention_days=1)
    assert cleaned["deleted_files"] == [target.name]
    assert unrelated.exists()


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("no file", "without creating"),
        ("empty file", "empty MP4"),
        ("timeout", "timed out"),
        ("cleanup", None),
    ],
)
async def test_export_checks_completed_file_and_only_cleans_after_commit(hass, tmp_path, case, message):
    device, _api = _install_runtime(hass, tmp_path)
    entry_id = next(iter(device.config_entries))
    hass.data[DOMAIN][entry_id]["options"][CONF_EXPORT_AUTO_CLEANUP] = True
    process = MagicMock(returncode=0)
    process.communicate = AsyncMock(
        side_effect=[TimeoutError(), (b"", b"")] if case == "timeout" else None,
        return_value=(b"", b""),
    )

    async def spawn(*command, **kwargs):
        if case in {"empty file", "cleanup"}:
            Path(command[-1]).write_bytes(b"data" if case == "cleanup" else b"")
        return process

    async def run():
        return await hass.services.async_call(
            DOMAIN, SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
            {"device_id": device.id, "start": datetime(2026, 4, 5), "retention_days": 1},
            blocking=True, return_response=True,
        )

    with patch("asyncio.create_subprocess_exec", side_effect=spawn):
        if message:
            with pytest.raises(HomeAssistantError, match=message):
                await run()
            assert not list((tmp_path / "ufanet_intercom").iterdir())
        else:
            response = await run()
            assert response["cleanup"]["limit_satisfied"]
            assert (tmp_path / response["relative_path"]).read_bytes() == b"data"
    assert process.kill.call_count == int(case == "timeout")


@pytest.mark.parametrize(
    ("service", "failing_method", "error", "mapped"),
    [
        ("get_archive_ranges", "async_get_camera", UfanetConnectionError("offline"), HomeAssistantError),
        ("get_archive_url", "async_get_archive_url", UfanetResponseError("bad range"), ServiceValidationError),
        ("get_archive_url", "async_get_archive_url", UfanetConnectionError("offline"), HomeAssistantError),
        ("get_archive_download_url", "async_get_archive_url", UfanetResponseError("bad range"), ServiceValidationError),
        ("get_archive_download_url", "async_get_archive_url", UfanetConnectionError("offline"), HomeAssistantError),
        ("get_call_events", "async_get_camera", UfanetConnectionError("offline"), HomeAssistantError),
        ("get_last_call_preview_url", "async_get_call_media", UfanetResponseError("bad preview"), ServiceValidationError),
        ("get_last_call_preview_url", "async_get_call_media", UfanetConnectionError("offline"), HomeAssistantError),
    ],
)
async def test_archive_services_map_provider_errors(hass, tmp_path, service, failing_method, error, mapped):
    device, api = _install_runtime(hass, tmp_path)
    entry_id = next(iter(device.config_entries))
    hass.data[DOMAIN][entry_id]["call_coordinator"] = SimpleNamespace(data={"CAM/1": {"uuid": "fixture"}})
    setattr(api, failing_method, AsyncMock(side_effect=error))
    fields = {}
    if service in {"get_archive_url", "get_archive_download_url"}:
        fields["start"] = datetime(2026, 4, 5, tzinfo=timezone.utc)
    if service == "get_call_events":
        fields["date"] = "2026-04-05"

    with pytest.raises(mapped) as caught:
        await hass.services.async_call(
            DOMAIN, service, {"device_id": device.id, **fields},
            blocking=True, return_response=True,
        )
    assert type(caught.value) is mapped


async def test_call_events_de_duplicate_and_stop_after_old_page(hass, tmp_path):
    device, api = _install_runtime(hass, tmp_path)
    event = {"uuid": "fixture", "camera_number": "CAM/1", "called_at": "2026-04-05T05:10:00Z"}
    missing_uuid = {**event, "uuid": None, "called_at": "2026-04-05T05:00:00Z"}
    first = [
        event, event, missing_uuid, missing_uuid,
        {**event, "uuid": "foreign", "camera_number": "another"},
        {**event, "called_at": "2026-04-06T00:00:00Z"},
        {"called_at": "broken"},
    ]
    api.async_get_call_history = AsyncMock(side_effect=[
        first + [{}] * (25 - len(first)),
        [{**event, "called_at": "2026-04-03T00:00:00Z"}] * 25,
    ])
    result = await hass.services.async_call(
        DOMAIN, "get_call_events", {"device_id": device.id, "date": "2026-04-05"},
        blocking=True, return_response=True,
    )
    assert [row["uuid"] for row in result["events"]] == [None, "fixture"]
    assert result["count"] == 2
    assert api.async_get_call_history.await_count == 2


async def test_preview_fails_when_no_latest_call(hass, tmp_path):
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_call_media = AsyncMock()
    with pytest.raises(ServiceValidationError, match="No confirmed call"):
        await hass.services.async_call(
            DOMAIN, "get_last_call_preview_url", {"device_id": device.id},
            blocking=True, return_response=True,
        )
    api.async_get_call_media.assert_not_awaited()


async def test_settings_and_runtime_status_handle_absent_optional_dependencies(hass, tmp_path):
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_camera.side_effect = UfanetConnectionError("fixture")
    settings = await hass.services.async_call(
        DOMAIN, "get_settings", {"device_id": device.id},
        blocking=True, return_response=True,
    )
    status = await hass.services.async_call(
        DOMAIN, "get_runtime_status", {"device_id": device.id},
        blocking=True, return_response=True,
    )
    assert settings["fcm_configured"] is False
    assert settings["archive_default_duration_seconds"] > 0
    assert status["camera"] is None
    assert "fixture" not in repr(status)


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("missing device", "was not found"),
        ("wrong identifiers", "not a Ufanet Intercom device"),
        ("no runtime", "configuration entry"),
        ("no coordinator", "configuration entry"),
        ("no skud", "configuration entry"),
        ("two skuds", "more than one"),
        ("camera missing", "no linked"),
    ],
)
async def test_archive_uses_only_loaded_unambiguous_intercoms(hass, tmp_path, case, message):
    device, api = _install_runtime(hass, tmp_path)
    entry_id = next(iter(device.config_entries))
    runtime = hass.data[DOMAIN][entry_id]
    device_id = device.id
    if case == "missing device":
        device_id = "missing"
    elif case == "wrong identifiers":
        device_id = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry_id, identifiers={("other", "1"), (DOMAIN, "not-an-intercom")}
        ).id
    elif case == "no runtime":
        hass.data[DOMAIN].pop(entry_id)
    elif case == "no coordinator":
        runtime.pop("coordinator")
    elif case == "no skud":
        runtime["coordinator"].data = {}
    elif case == "two skuds":
        device = dr.async_get(hass).async_update_device(
            device.id, new_identifiers={(DOMAIN, "7"), (DOMAIN, "8")}
        )
        runtime["coordinator"].data[8] = {"id": 8, "cctv_number": "other"}
    else:
        runtime["coordinator"].data[7].pop("cctv_number")
    with pytest.raises(ServiceValidationError, match=message):
        await hass.services.async_call(
            DOMAIN, "get_archive_ranges", {"device_id": device_id},
            blocking=True, return_response=True,
        )
    api.async_get_camera.assert_not_awaited()


async def test_empty_call_history_stops_without_reading_next_page(hass, tmp_path):
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_call_history = AsyncMock(return_value=[])
    result = await hass.services.async_call(
        DOMAIN, "get_call_events", {"device_id": device.id, "date": "2026-04-05"},
        blocking=True, return_response=True,
    )
    assert result["count"] == 0
    api.async_get_call_history.assert_awaited_once_with(page=1, page_size=25)


async def test_runtime_status_includes_available_archive_controller(hass, tmp_path):
    device, _api = _install_runtime(hass, tmp_path)
    entry_id = next(iter(device.config_entries))
    hass.data[DOMAIN][entry_id]["archive_controllers"] = {
        7: SimpleNamespace(
            ready=True, timezone_name="UTC", archive_name="Fixture archive",
            dvr_hours=24, duration=60, step=30, last_archive={"url": "private fixture URL"},
        )
    }
    result = await hass.services.async_call(
        DOMAIN, "get_runtime_status", {"device_id": device.id},
        blocking=True, return_response=True,
    )
    assert result["archive"] == {
        "ready": True, "timezone": "UTC", "archive_name": "Fixture archive",
        "dvr_hours": 24, "duration_seconds": 60, "step_seconds": 30,
        "last_archive_loaded": True,
    }
    assert "private fixture URL" not in repr(result)


async def test_short_call_history_page_stops_without_another_request(hass, tmp_path):
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_call_history = AsyncMock(return_value=[
        {"uuid": "fixture", "camera_number": "CAM/1", "called_at": "2026-04-05T05:10:00Z"},
    ])
    result = await hass.services.async_call(
        DOMAIN, "get_call_events", {"device_id": device.id, "date": "2026-04-05"},
        blocking=True, return_response=True,
    )
    assert result["count"] == 1
    api.async_get_call_history.assert_awaited_once()


async def test_archive_cleanup_error_does_not_hide_primary_ffmpeg_failure(hass, tmp_path):
    device, _api = _install_runtime(hass, tmp_path)
    process = MagicMock(returncode=1, communicate=AsyncMock(return_value=(b"", b"fixture")))
    with (
        patch("asyncio.create_subprocess_exec", AsyncMock(return_value=process)),
        patch("custom_components.ufanet_intercom.services._unlink_if_exists_sync", side_effect=[False, OSError("fixture")]),
        pytest.raises(HomeAssistantError, match="could not export"),
    ):
        await hass.services.async_call(
            DOMAIN, SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
            {"device_id": device.id, "start": "2026-04-05T00:00:00Z"},
            blocking=True, return_response=True,
        )


@pytest.mark.parametrize("admin", [False, True])
async def test_archive_permission_checks_handle_unknown_users_and_administrators(hass, tmp_path, admin):
    device, api = _install_runtime(hass, tmp_path)
    owner = await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    kwargs = {
        "blocking": True, "return_response": True,
        "context": Context(user_id=owner.id if admin else "unknown-user"),
    }
    data = {"device_id": device.id, "start": "2026-04-05T00:00:00Z"}
    if admin:
        result = await hass.services.async_call(DOMAIN, "get_archive_url", data, **kwargs)
        assert result["device_id"] == device.id
        api.async_get_archive_url.assert_awaited_once()
    else:
        with pytest.raises(UnknownUser):
            await hass.services.async_call(DOMAIN, "get_archive_url", data, **kwargs)
        api.async_get_archive_url.assert_not_awaited()


async def test_call_history_caps_full_pages_without_older_rows(hass, tmp_path):
    device, api = _install_runtime(hass, tmp_path)
    api.async_get_call_history = AsyncMock(return_value=[
        {"uuid": "fixture", "camera_number": "CAM/1", "called_at": "2026-04-05T05:10:00Z"},
    ] * 25)
    result = await hass.services.async_call(
        DOMAIN, "get_call_events", {"device_id": device.id, "date": "2026-04-05"},
        blocking=True, return_response=True,
    )
    assert result["count"] == 1
    assert api.async_get_call_history.await_count == 40
