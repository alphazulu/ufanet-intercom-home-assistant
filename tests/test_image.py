"""Tests for the latest confirmed call image entity."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.api import (
    UfanetAuthError,
    UfanetCallPreviewError,
    UfanetConnectionError,
)
from custom_components.ufanet_intercom.const import DOMAIN
from custom_components.ufanet_intercom.image import (
    UfanetFfmpegUnavailableError,
    UfanetLastCallImage,
    UfanetPreviewFrameError,
    _async_extract_preview_frame,
    _async_run_preview_ffmpeg,
    _call_timestamp,
    _create_preview_memfd_sync,
    _preview_download_error_code,
    _preview_extract_error_code,
    _preview_payload_kind,
    async_setup_entry,
)


@pytest.fixture(autouse=True)
def mock_unused_image_http_client():
    """Avoid the base ImageEntity HTTP client; this entity serves cached bytes."""
    with patch(
        "homeassistant.components.image.get_async_client",
        return_value=MagicMock(),
    ):
        yield


def _skud(skud_id: int = 7) -> dict:
    return {
        "id": skud_id,
        "cctv_number": f"CAM-{skud_id}",
        "custom_name": "Front door",
        "role": {"name": "Intercom"},
        "model": 39,
    }


def _call(uuid: str = "call-1") -> dict:
    return {
        "uuid": uuid,
        "camera_number": "CAM-7",
        "called_at": "2026-08-31T11:22:33+10:00",
        "preview_url": "https://media.example/private-preview.mp4?token=secret",
    }


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (UfanetAuthError("private auth detail"), "download_error"),
        (UfanetConnectionError("private network detail"), "download_error"),
        (RuntimeError("private unexpected detail"), "unexpected_error"),
    ],
)
def test_preview_download_failures_have_fixed_safe_codes(
    error: Exception,
    expected: str,
) -> None:
    assert _preview_download_error_code(error) == expected


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (UfanetFfmpegUnavailableError("private path"), "ffmpeg_unavailable"),
        (UfanetPreviewFrameError("private decoder detail"), "decode_error"),
        (RuntimeError("private unexpected detail"), "unexpected_error"),
    ],
)
def test_preview_extract_failures_have_fixed_safe_codes(
    error: Exception,
    expected: str,
) -> None:
    assert _preview_extract_error_code(error) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (b"\xff\xd8jpeg", "jpeg"),
        (b"\x89PNG\r\n\x1a\nimage", "png"),
        (b"GIF89aimage", "gif"),
        (b"\x1aE\xdf\xa3webm", "webm"),
        (b"\x00\x00\x00\x18ftypisom", "mp4"),
        (b"<!doctype html><title>not media</title>", "unknown"),
    ],
)
def test_preview_payload_kind_is_fixed_and_content_free(
    payload: bytes,
    expected: str,
) -> None:
    assert _preview_payload_kind(payload) == expected


def test_preview_memfd_is_anonymous_seekable_and_complete() -> None:
    payload = b"private-mp4-bytes"
    fd = _create_preview_memfd_sync(payload)
    try:
        assert os.read(fd, len(payload)) == payload
        assert os.lseek(fd, 0, os.SEEK_SET) == 0
        assert "ufanet-call-preview" in os.readlink(f"/proc/self/fd/{fd}")
    finally:
        os.close(fd)


@pytest.mark.asyncio
async def test_setup_creates_image_only_for_intercoms_with_camera(hass) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    coordinator = MagicMock()
    coordinator.data = {
        7: _skud(),
        8: {"id": 8, "custom_name": "No camera"},
    }
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "api": MagicMock(),
        "coordinator": coordinator,
        "call_coordinator": MagicMock(),
        "image_status_manager": MagicMock(),
    }
    async_add_entities = MagicMock()

    await async_setup_entry(hass, entry, async_add_entities)

    entities = list(async_add_entities.call_args.args[0])
    assert len(entities) == 1
    assert entities[0].unique_id == "7_last_call_image"
    assert entities[0].content_type == "image/jpeg"


@pytest.mark.asyncio
async def test_refresh_caches_only_jpeg_and_rotates_proxy_token(hass) -> None:
    event = _call()
    call_coordinator = MagicMock()
    call_coordinator.data = {"CAM-7": event}
    call_coordinator.last_update_success = True
    api = MagicMock()
    api.async_get_call_preview = AsyncMock(return_value=b"private-mp4")
    status_manager = MagicMock()
    entity = UfanetLastCallImage(
        hass,
        call_coordinator,
        api,
        status_manager,
        _skud(),
    )
    entity.async_write_ha_state = MagicMock()
    previous_token = entity.access_tokens[-1]
    jpeg = b"\xff\xd8jpeg\xff\xd9"

    with patch(
        "custom_components.ufanet_intercom.image._async_extract_preview_frame",
        AsyncMock(return_value=jpeg),
    ):
        await entity._async_refresh_image(
            event["uuid"],
            event["preview_url"],
            event["called_at"],
        )

    assert await entity.async_image() == jpeg
    assert entity.image_last_updated == datetime.fromisoformat(event["called_at"])
    assert entity.access_tokens[-1] != previous_token
    assert "private-preview" not in repr(entity.state_attributes)
    assert "secret" not in repr(entity.state_attributes)
    api.async_get_call_preview.assert_awaited_once_with(event["preview_url"])
    status_manager.mark_success.assert_called_once_with(7)
    entity.async_write_ha_state.assert_called_once_with()


@pytest.mark.asyncio
async def test_refresh_upgrades_http_preview_before_download(hass) -> None:
    event = _call()
    event["preview_url"] = "http://media.example/private-preview.mp4?token=secret"
    call_coordinator = MagicMock()
    call_coordinator.data = {"CAM-7": event}
    api = MagicMock()
    api.async_get_call_preview = AsyncMock(return_value=b"private-mp4")
    status_manager = MagicMock()
    entity = UfanetLastCallImage(
        hass,
        call_coordinator,
        api,
        status_manager,
        _skud(),
    )
    entity.async_write_ha_state = MagicMock()

    with patch(
        "custom_components.ufanet_intercom.image._async_extract_preview_frame",
        AsyncMock(return_value=b"\xff\xd8jpeg\xff\xd9"),
    ):
        await entity._async_refresh_image(
            event["uuid"],
            event["preview_url"],
            event["called_at"],
        )

    api.async_get_call_preview.assert_awaited_once_with(
        "https://media.example/private-preview.mp4?token=secret"
    )
    status_manager.set_preview_https_upgraded.assert_any_call(7, True)
    status_manager.mark_success.assert_called_once_with(7)


@pytest.mark.asyncio
async def test_refresh_discards_frame_if_latest_call_changed(hass) -> None:
    old = _call("old-call")
    call_coordinator = MagicMock()
    call_coordinator.data = {"CAM-7": _call("new-call")}
    api = MagicMock()
    api.async_get_call_preview = AsyncMock(return_value=b"private-mp4")
    status_manager = MagicMock()
    entity = UfanetLastCallImage(
        hass,
        call_coordinator,
        api,
        status_manager,
        _skud(),
    )
    entity.async_write_ha_state = MagicMock()

    with patch(
        "custom_components.ufanet_intercom.image._async_extract_preview_frame",
        AsyncMock(return_value=b"\xff\xd8jpeg\xff\xd9"),
    ):
        await entity._async_refresh_image(
            old["uuid"],
            old["preview_url"],
            old["called_at"],
        )

    assert await entity.async_image() is None
    status_manager.mark_cancelled.assert_called_once_with(7)
    entity.async_write_ha_state.assert_not_called()


@pytest.mark.asyncio
async def test_refresh_failure_logs_only_safe_exception_type(hass, caplog) -> None:
    event = _call()
    call_coordinator = MagicMock()
    call_coordinator.data = {"CAM-7": event}
    api = MagicMock()
    api.async_get_call_preview = AsyncMock(
        side_effect=RuntimeError("https://media.example/private.mp4?token=VERY-SECRET")
    )
    status_manager = MagicMock()
    entity = UfanetLastCallImage(
        hass,
        call_coordinator,
        api,
        status_manager,
        _skud(),
    )

    with caplog.at_level(
        logging.WARNING,
        logger="custom_components.ufanet_intercom.image",
    ):
        await entity._async_refresh_image(
            event["uuid"],
            event["preview_url"],
            event["called_at"],
        )

    assert "RuntimeError" in caplog.text
    assert "VERY-SECRET" not in caplog.text
    assert "media.example" not in caplog.text
    assert "reason=unexpected_error" in caplog.text
    status_manager.mark_failure.assert_called_once_with(
        7,
        "RuntimeError",
        error_code="unexpected_error",
    )


@pytest.mark.asyncio
async def test_refresh_propagates_fixed_preview_reason_without_message(
    hass,
    caplog,
) -> None:
    event = _call()
    call_coordinator = MagicMock()
    call_coordinator.data = {"CAM-7": event}
    api = MagicMock()
    api.async_get_call_preview = AsyncMock(
        side_effect=UfanetCallPreviewError(
            "invalid_url",
            "https://media.example/private.mp4?token=VERY-SECRET",
        )
    )
    status_manager = MagicMock()
    entity = UfanetLastCallImage(
        hass,
        call_coordinator,
        api,
        status_manager,
        _skud(),
    )

    with caplog.at_level(
        logging.WARNING,
        logger="custom_components.ufanet_intercom.image",
    ):
        await entity._async_refresh_image(
            event["uuid"],
            event["preview_url"],
            event["called_at"],
        )

    assert "reason=invalid_url" in caplog.text
    assert "VERY-SECRET" not in caplog.text
    assert "media.example" not in caplog.text
    status_manager.mark_failure.assert_called_once_with(
        7,
        "UfanetCallPreviewError",
        error_code="invalid_url",
    )


@pytest.mark.asyncio
async def test_refresh_decode_failure_reports_fixed_safe_reason(hass) -> None:
    event = _call()
    call_coordinator = MagicMock()
    call_coordinator.data = {"CAM-7": event}
    api = MagicMock()
    api.async_get_call_preview = AsyncMock(return_value=b"private-mp4")
    status_manager = MagicMock()
    entity = UfanetLastCallImage(
        hass,
        call_coordinator,
        api,
        status_manager,
        _skud(),
    )

    with patch(
        "custom_components.ufanet_intercom.image._async_extract_preview_frame",
        AsyncMock(side_effect=UfanetPreviewFrameError("private decoder text")),
    ):
        await entity._async_refresh_image(
            event["uuid"],
            event["preview_url"],
            event["called_at"],
        )

    status_manager.mark_failure.assert_called_once_with(
        7,
        "UfanetPreviewFrameError",
        error_code="decode_error",
        ffmpeg_available=True,
    )
    assert entity._terminal_failure_uuid == event["uuid"]
    status_manager.set_retry_suppressed.assert_any_call(7, True)

    entity.async_write_ha_state = MagicMock()
    entity._handle_call_update()
    assert entity._load_task is None
    entity.async_write_ha_state.assert_called_once_with()


@pytest.mark.asyncio
async def test_ffmpeg_extracts_one_jpeg_from_private_stdin() -> None:
    jpeg = b"\xff\xd8jpeg\xff\xd9"
    process = MagicMock()
    process.returncode = 0
    process.communicate = AsyncMock(return_value=(jpeg, b""))

    with patch(
        "custom_components.ufanet_intercom.image.asyncio.create_subprocess_exec",
        AsyncMock(return_value=process),
    ) as create_process:
        assert await _async_extract_preview_frame(b"private-mp4") == jpeg

    args = create_process.await_args.args
    assert any(str(value).startswith("/proc/self/fd/") for value in args)
    assert "pipe:1" in args
    assert not any("http" in str(value) for value in args)
    assert len(create_process.await_args.kwargs["pass_fds"]) == 1
    process.communicate.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_ffmpeg_falls_back_to_first_frame_after_seek_failure() -> None:
    failed = MagicMock()
    failed.returncode = 1
    failed.communicate = AsyncMock(return_value=(b"", b"private detail"))
    recovered = MagicMock()
    recovered.returncode = 0
    recovered.communicate = AsyncMock(
        return_value=(b"\xff\xd8first-frame\xff\xd9", b"")
    )

    with patch(
        "custom_components.ufanet_intercom.image.asyncio.create_subprocess_exec",
        AsyncMock(side_effect=(failed, recovered)),
    ) as create_process:
        result = await _async_extract_preview_frame(b"private-mp4")

    assert result == b"\xff\xd8first-frame\xff\xd9"
    assert create_process.await_count == 2
    first_args = create_process.await_args_list[0].args
    fallback_args = create_process.await_args_list[1].args
    assert "-ss" in first_args
    assert "-ss" not in fallback_args


@pytest.mark.asyncio
async def test_ffmpeg_failure_does_not_include_private_media_data() -> None:
    process = MagicMock()
    process.returncode = 1
    process.communicate = AsyncMock(
        return_value=(b"", b"https://media.example/video.mp4?token=secret")
    )

    with (
        patch(
            "custom_components.ufanet_intercom.image.asyncio.create_subprocess_exec",
            AsyncMock(return_value=process),
        ),
        pytest.raises(UfanetPreviewFrameError) as err,
    ):
        await _async_extract_preview_frame(b"private-mp4")

    assert "secret" not in str(err.value)
    assert "media.example" not in str(err.value)


def test_mpeg_transport_stream_signature_requires_three_sync_bytes():
    payload = bytearray(377)
    payload[0] = payload[188] = payload[376] = 0x47
    assert _preview_payload_kind(payload) == "mpeg_ts"
    payload[376] = 0
    assert _preview_payload_kind(payload) == "unknown"


@pytest.mark.parametrize("stage", ["download", "decode"])
async def test_cancelled_image_load_clears_state_without_reporting_failure(hass, stage):
    event = _call()
    coordinator = MagicMock(data={"CAM-7": event}, last_update_success=True)
    coordinator.async_add_listener.return_value = MagicMock()
    api = MagicMock(async_get_call_preview=AsyncMock(return_value=b"fixture"))
    entered = asyncio.Event()
    status = MagicMock()
    entity = UfanetLastCallImage(hass, coordinator, api, status, _skud())
    entity.hass = hass
    entity.async_write_ha_state = MagicMock()

    async def pending(*_args):
        entered.set()
        await asyncio.Future()

    if stage == "download":
        api.async_get_call_preview = AsyncMock(side_effect=pending)
    decoder = AsyncMock(side_effect=pending)
    with (
        patch("homeassistant.components.image.ImageEntity.async_added_to_hass", AsyncMock()),
        patch("custom_components.ufanet_intercom.image._async_extract_preview_frame", decoder),
    ):
        await entity.async_added_to_hass()
        coordinator.async_add_listener.assert_called_once_with(entity._handle_call_update)
        await asyncio.wait_for(entered.wait(), 1)
        task = entity._load_task
        assert task is not None
        entity._handle_call_update()
        assert entity._load_task is task
        entity._cancel_load_task()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert entity.available
    assert entity._load_task is None
    status.mark_cancelled.assert_called_with(7)
    status.mark_failure.assert_not_called()


async def test_image_metadata_and_retry_deadline_prevent_duplicate_download(hass):
    event = _call()
    coordinator = MagicMock(data={}, last_update_success=False)
    api = MagicMock(async_get_call_preview=AsyncMock())
    manager = MagicMock()
    image = UfanetLastCallImage(hass, coordinator, api, manager, _skud())
    image.hass = hass
    image.async_write_ha_state = MagicMock()
    assert not image.available
    image._handle_call_update()
    manager.set_preview_available.assert_called_with(7, False)
    coordinator.data["CAM-7"] = {"uuid": event["uuid"]}
    image._handle_call_update()
    coordinator.data["CAM-7"] = event
    image._last_attempted_uuid = event["uuid"]
    image._last_attempt_at = time.monotonic()
    image._handle_call_update()
    assert image._load_task is None
    api.async_get_call_preview.assert_not_awaited()


async def test_successful_scheduled_load_clears_task_and_preserves_jpeg_on_same_call(hass):
    event = _call()
    coordinator = MagicMock(data={"CAM-7": event})
    api = MagicMock(async_get_call_preview=AsyncMock(return_value=b"fixture"))
    manager = MagicMock()
    image = UfanetLastCallImage(hass, coordinator, api, manager, _skud())
    image.hass = hass
    image.async_write_ha_state = MagicMock()
    with patch(
        "custom_components.ufanet_intercom.image._async_extract_preview_frame",
        AsyncMock(return_value=b"\xff\xd8image"),
    ):
        image._handle_call_update()
        await image._load_task
        image._handle_call_update()
    assert image._load_task is None
    assert image._loading_uuid is None
    api.async_get_call_preview.assert_awaited_once()
    assert await image.async_image() == b"\xff\xd8image"


@pytest.mark.parametrize(
    ("payload", "message"),
    [(b"not a jpeg", "did not return a JPEG"), (b"\xff\xd8" + b"x" * 10, "size limit")],
)
async def test_ffmpeg_output_validation(payload, message):
    process = MagicMock(returncode=0, communicate=AsyncMock(return_value=(payload, b"")))
    with (
        patch("custom_components.ufanet_intercom.image.asyncio.create_subprocess_exec", AsyncMock(return_value=process)),
        patch("custom_components.ufanet_intercom.image.PREVIEW_FRAME_MAX_BYTES", 8),
        pytest.raises(UfanetPreviewFrameError, match=message),
    ):
        await _async_run_preview_ffmpeg(1, seek_seconds=None)


async def test_ffmpeg_timeout_and_missing_executable_are_reported_safely():
    process = MagicMock(returncode=None)
    process.communicate = AsyncMock(side_effect=[TimeoutError(), (b"", b"")])
    with (
        patch("custom_components.ufanet_intercom.image.asyncio.create_subprocess_exec", AsyncMock(return_value=process)),
        pytest.raises(UfanetPreviewFrameError, match="timed out"),
    ):
        await _async_run_preview_ffmpeg(1, seek_seconds=None)
    process.kill.assert_called_once()
    with (
        patch("custom_components.ufanet_intercom.image.asyncio.create_subprocess_exec", AsyncMock(side_effect=FileNotFoundError())),
        pytest.raises(UfanetFfmpegUnavailableError),
    ):
        await _async_extract_preview_frame(b"fixture")


async def test_preview_fails_gracefully_without_seekable_memory_storage(monkeypatch):
    monkeypatch.delattr(os, "memfd_create")
    with pytest.raises(UfanetPreviewFrameError, match="storage is unavailable"):
        await _async_extract_preview_frame(b"fixture")


def test_failed_preview_write_closes_private_descriptor(monkeypatch):
    # Use a real anonymous fd, then simulate an incomplete filesystem write.
    descriptor = os.memfd_create("fixture")
    monkeypatch.setattr(os, "memfd_create", lambda *_args, **_kwargs: descriptor)
    with patch("custom_components.ufanet_intercom.image.os.write", return_value=0):
        with pytest.raises(OSError, match="unable to populate"):
            _create_preview_memfd_sync(b"fixture")
    with pytest.raises(OSError):
        os.fstat(descriptor)


@pytest.mark.parametrize("value", [None, "invalid", "2026-01-01T00:00:00"])
def test_invalid_call_timestamp_uses_an_aware_clock_value(value):
    before = datetime.now(timezone.utc)
    assert before <= _call_timestamp(value) <= datetime.now(timezone.utc)


async def test_missing_ffmpeg_does_not_permanently_suppress_image_retries(hass):
    event = _call()
    coordinator = MagicMock(data={"CAM-7": event})
    api = MagicMock(async_get_call_preview=AsyncMock(return_value=b"fixture"))
    status = MagicMock()
    entity = UfanetLastCallImage(hass, coordinator, api, status, _skud())
    with patch(
        "custom_components.ufanet_intercom.image._async_extract_preview_frame",
        AsyncMock(side_effect=UfanetFfmpegUnavailableError("fixture")),
    ):
        await entity._async_refresh_image(event["uuid"], event["preview_url"], event["called_at"])
    assert entity._terminal_failure_uuid is None
    status.mark_failure.assert_called_once_with(
        7, "UfanetFfmpegUnavailableError", error_code="ffmpeg_unavailable", ffmpeg_available=False,
    )
