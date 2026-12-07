"""Offline checks for the experimental UCAMS MP4 export."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from aiohttp import ClientPayloadError
import av
import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom import archive_download
from custom_components.ufanet_intercom.api import UfanetApi, UfanetResponseError
from custom_components.ufanet_intercom.const import (
    CONF_EXPORT_DIRECT_MP4,
    DOMAIN,
    SERVICE_GET_ARCHIVE_DOWNLOAD_URL,
)
from custom_components.ufanet_intercom.private_runtime import UfanetPrivateCameraRuntime, private_camera_ref
from custom_components.ufanet_intercom.private_services import (
    SERVICE_PRIVATE_GET_ARCHIVE_DOWNLOAD_URL,
    async_setup_private_camera_services,
)
from custom_components.ufanet_intercom.services import async_setup_services

CAMERA = "fixture/camera"
TOKEN = "fixture&download"
ARCHIVE = {
    "start": 1_767_225_600,
    "duration": 30,
    "url": "https://media.example.invalid/fixture/playlist.m3u8?token=fixture-playback",
}


@pytest.fixture
def api():
    return UfanetApi(MagicMock(), "fixture", "fixture")


@pytest.fixture(scope="module")
def video_bytes():
    """Create a playable two-frame MP4 without external programs or media files."""
    output = BytesIO()
    with av.open(output, mode="w", format="mp4") as container:
        stream = container.add_stream("mpeg4", rate=2)
        stream.width = stream.height = 16
        stream.pix_fmt = "yuv420p"
        for _ in range(2):
            frame = av.VideoFrame(16, 16, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            container.mux(stream.encode(frame))
        container.mux(stream.encode())
    return output.getvalue()


def _box(name: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), name) + payload


class _Body:
    """A stream reader that can fail after yielding part of the response."""

    def __init__(self, data: bytes, failure=None):
        self.data = data
        self.failure = failure

    async def readexactly(self, count):
        prefix, self.data = self.data[:count], self.data[count:]
        if len(prefix) < count:
            raise asyncio.IncompleteReadError(prefix, count)
        return prefix

    async def iter_chunked(self, count):
        for offset in range(0, len(self.data), count):
            yield self.data[offset : offset + count]
        if self.failure:
            raise self.failure


def _session(body: bytes, *, status=200, length=None, failure=None):
    session = MagicMock()
    session.get.return_value.__aenter__.return_value = SimpleNamespace(
        status=status, content_length=length, content=_Body(body, failure)
    )
    return session


@pytest.mark.parametrize(
    "archive_url", [
        "http://media.example.invalid/archive.m3u8",
        "https:///archive.m3u8",
        "https://unexpected@media.example.invalid/archive.m3u8",
        "https://[invalid/archive.m3u8",
    ],
)
async def test_download_token_requires_a_valid_https_media_origin(api, archive_url):
    api._async_ucams_json = AsyncMock()
    with pytest.raises(UfanetResponseError, match="origin is invalid"):
        await api.async_get_direct_mp4_url(CAMERA, start=1, duration=30, archive_url=archive_url)
    api._async_ucams_json.assert_not_awaited()


@pytest.mark.parametrize(
    "result", [
        {}, {"results": []}, {"results": None},
        {"results": [{"number": "another", "token_d": "fixture"}]},
        {"results": [{"number": CAMERA, "token_d": None}]},
        {"results": [{"number": CAMERA, "token_d": " "}]},
    ],
)
async def test_download_token_is_required_for_the_selected_camera(api, result):
    api._async_ucams_json = AsyncMock(return_value=result)
    with pytest.raises(UfanetResponseError, match="download token"):
        await api.async_get_direct_mp4_url(
            CAMERA, start=ARCHIVE["start"], duration=30, archive_url=ARCHIVE["url"]
        )


@pytest.mark.parametrize("with_length", [True, False])
async def test_direct_mp4_stream_saves_playable_file_without_exposing_token(
    hass, api, tmp_path, video_bytes, with_length,
):
    api._async_ucams_json = AsyncMock(return_value={"results": [{"number": CAMERA, "token_d": TOKEN}]})
    session = _session(video_bytes, length=len(video_bytes) if with_length else None)
    destination = tmp_path / "output.mp4"
    with patch.object(archive_download, "async_get_clientsession", return_value=session):
        assert await archive_download.async_try_direct_mp4(hass, api, CAMERA, ARCHIVE, destination)

    api._async_ucams_json.assert_awaited_once_with(
        "POST", "/api/v0/cameras/this/",
        json_body={
            "fields": ["number", "token_d"], "numbers": [CAMERA], "token_d_ttl": 20800,
            "token_d_start": ARCHIVE["start"], "token_d_duration": ARCHIVE["duration"],
        },
    )
    requested = urlsplit(session.get.call_args.args[0])
    assert requested.scheme == "https"
    assert requested.path == "/fixture%2Fcamera/archive-1767225600-30.mp4"
    assert parse_qs(requested.query) == {"token": [TOKEN]}
    assert session.get.call_args.kwargs["allow_redirects"] is False
    assert destination.read_bytes() == video_bytes
    with av.open(str(destination)) as mp4:
        assert len(list(mp4.decode(video=0))) == 2
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.parametrize(
    "failure", [
        "redirect", "denied", "large declared", "large chunked", "too short",
        "wrong signature", "size mismatch", "payload interrupted", "missing movie",
        "timeout", "missing token",
    ],
)
async def test_provider_failure_preserves_existing_export_and_removes_partial(
    hass, api, tmp_path, video_bytes, caplog, failure, monkeypatch,
):
    api._async_ucams_json = AsyncMock(return_value={"results": [{"number": CAMERA, "token_d": TOKEN}]})
    destination = tmp_path / "output.mp4"
    destination.write_bytes(b"existing file")
    session = _session(video_bytes)
    if failure == "redirect":
        session = _session(video_bytes, status=302)
    elif failure == "denied":
        session = _session(video_bytes, status=403)
    elif failure in {"large declared", "large chunked"}:
        monkeypatch.setattr(archive_download, "_DOWNLOAD_MAX_BYTES", 64)
        session = _session(video_bytes, length=len(video_bytes) if failure == "large declared" else None)
    elif failure == "too short":
        session = _session(b"short")
    elif failure == "wrong signature":
        session = _session(b"an HTML page")
    elif failure == "size mismatch":
        session = _session(video_bytes, length=len(video_bytes) + 1)
    elif failure == "payload interrupted":
        session = _session(video_bytes[:96], failure=ClientPayloadError(TOKEN))
    elif failure == "missing movie":
        session = _session(_box(b"ftyp", b"isom" + bytes(4)) + _box(b"mdat", b"fixture"))
    elif failure == "timeout":
        session.get.return_value.__aenter__.side_effect = TimeoutError(TOKEN)
    else:
        api._async_ucams_json.return_value = {"results": [{"number": CAMERA, "token_d": None}]}

    caplog.set_level("DEBUG", logger=archive_download.__name__)
    with patch.object(archive_download, "async_get_clientsession", return_value=session):
        assert not await archive_download.async_try_direct_mp4(hass, api, CAMERA, ARCHIVE, destination)
    assert destination.read_bytes() == b"existing file"
    assert list(tmp_path.iterdir()) == [destination]
    assert TOKEN not in caplog.text
    expected_stage = {
        "redirect": "media_request",
        "denied": "media_request",
        "large declared": "media_request",
        "large chunked": "media_transfer",
        "too short": "media_signature",
        "wrong signature": "media_signature",
        "size mismatch": "media_transfer",
        "payload interrupted": "media_transfer",
        "missing movie": "mp4_validation",
        "timeout": "media_request",
        "missing token": "download_token",
    }
    expected_status = {"redirect": 302, "denied": 403, "timeout": None, "missing token": None}
    assert f"stage={expected_stage[failure]}; http_status={expected_status.get(failure, 200)}" in caplog.text
    if failure == "missing token":
        session.get.assert_not_called()


async def test_disk_error_is_not_treated_as_unsupported_provider(hass, api, tmp_path, video_bytes):
    api._async_ucams_json = AsyncMock(return_value={"results": [{"number": CAMERA, "token_d": TOKEN}]})
    with (
        patch.object(archive_download, "async_get_clientsession", return_value=_session(video_bytes)),
        patch.object(archive_download, "_append", side_effect=OSError("disk detail")),
        pytest.raises(HomeAssistantError, match="Unable to save the Ufanet archive"),
    ):
        await archive_download.async_try_direct_mp4(hass, api, CAMERA, ARCHIVE, tmp_path / "output.mp4")
    assert not list(tmp_path.iterdir())


async def test_cancellation_drains_disk_write_before_partial_cleanup(hass, api, tmp_path, video_bytes):
    api._async_ucams_json = AsyncMock(return_value={"results": [{"number": CAMERA, "token_d": TOKEN}]})
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = asyncio.Event()
    original = hass.async_add_executor_job

    def executor(target, *args):
        if target is not archive_download._append:
            return original(target, *args)

        async def write():
            started.set()
            await release.wait()
            await loop.run_in_executor(None, target, *args)

        return loop.create_task(write())

    with (
        patch.object(hass, "async_add_executor_job", side_effect=executor),
        patch.object(archive_download, "async_get_clientsession", return_value=_session(video_bytes)),
    ):
        task = asyncio.create_task(
            archive_download.async_try_direct_mp4(hass, api, CAMERA, ARCHIVE, tmp_path / "output.mp4")
        )
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"\x00\x00\x00", "truncated MP4 header"),
        (struct.pack(">I4s", 1, b"ftyp") + b"\x00", "truncated MP4 box"),
        (struct.pack(">I4s", 6, b"ftyp"), "invalid MP4 box size"),
        (struct.pack(">I4s", 128, b"ftyp"), "invalid MP4 box size"),
    ],
)
def test_incomplete_mp4_boxes_are_not_committed(tmp_path, payload, message):
    path = tmp_path / "candidate.mp4"
    path.write_bytes(payload)
    with pytest.raises(UfanetResponseError, match=message):
        archive_download._validate_mp4(path, len(payload))


def test_mp4_with_extended_size_and_final_eof_box_is_accepted(tmp_path):
    payload = (
        struct.pack(">I4sQ", 1, b"ftyp", 24) + b"isom" + bytes(4)
        + _box(b"moov", b"fixture")
        + struct.pack(">I4s", 0, b"mdat") + b"data"
    )
    path = tmp_path / "candidate.mp4"
    path.write_bytes(payload)
    archive_download._validate_mp4(path, len(payload))


@pytest.mark.parametrize("standalone", [False, True])
@pytest.mark.parametrize(
    "case",
    ["clip at minimum", "ends at gap above minimum", "ends at gap below minimum", "starts in gap", "provider disabled"],
)
async def test_archive_services_keep_range_validation_and_ffmpeg_fallback(
    hass, api, tmp_path, video_bytes, standalone, case,
):
    entry = MockConfigEntry(domain=DOMAIN, title="Fixture export", data={})
    entry.add_to_hass(hass)
    hass.config.media_dirs = {"local": str(tmp_path)}
    api.async_get_camera = AsyncMock(return_value={
        "timezone": "UTC", "server": {"domain": "media.example.invalid"}, "token_r": "fixture-playback",
    })
    api.async_get_archive_ranges = AsyncMock(return_value=[
        {"from": ARCHIVE["start"], "duration": 45},
        {"from": ARCHIVE["start"] + 75, "duration": 60},
    ])
    api._async_ucams_json = AsyncMock(return_value={"results": [{"number": CAMERA, "token_d": TOKEN}]})
    coordinator = SimpleNamespace(data={} if standalone else {7: {"id": 7, "cctv_number": CAMERA}})
    runtime = {"api": api, "coordinator": coordinator, "options": {CONF_EXPORT_DIRECT_MP4: True}}
    if standalone:
        ref = private_camera_ref(CAMERA)
        manager = UfanetPrivateCameraRuntime(hass, entry, runtime)
        manager.coordinator.data = {CAMERA: {"number": CAMERA, "dvr_hours": 24, "permission": 10}}
        manager.archive_controllers[ref] = MagicMock()
        runtime["private_camera_runtime"] = manager
        async_setup_private_camera_services(hass)
        service = SERVICE_PRIVATE_GET_ARCHIVE_DOWNLOAD_URL
    else:
        ref = "7"
        async_setup_services(hass, MagicMock())
        service = SERVICE_GET_ARCHIVE_DOWNLOAD_URL
    hass.data[DOMAIN] = {entry.entry_id: runtime}
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, ref)}, name="Fixture"
    )
    session = _session(video_bytes, status=403 if case == "provider disabled" else 200)
    start = ARCHIVE["start"] + ({
        "ends at gap above minimum": 23,
        "ends at gap below minimum": 26,
        "starts in gap": 50,
    }.get(case, 0))
    requested_duration = 20 if case == "clip at minimum" else 30

    async def call():
        return await hass.services.async_call(
            DOMAIN, service,
            {
                "device_id": device.id,
                "start": datetime.fromtimestamp(start, timezone.utc),
                "duration": requested_duration,
            },
            blocking=True, return_response=True,
        )

    async def spawn(*command, **kwargs):
        Path(command[-1]).write_bytes(video_bytes)
        return MagicMock(returncode=0, communicate=AsyncMock(return_value=(b"", b"")))

    with (
        patch.object(archive_download, "async_get_clientsession", return_value=session),
        patch("asyncio.create_subprocess_exec", side_effect=spawn) as ffmpeg,
    ):
        if case == "starts in gap":
            with pytest.raises(ServiceValidationError):
                await call()
            api._async_ucams_json.assert_not_awaited()
            ffmpeg.assert_not_awaited()
            session.get.assert_not_called()
            return
        result = await call()

    expected_duration = {
        "ends at gap above minimum": 22,
        "ends at gap below minimum": 19,
    }.get(case, requested_duration)
    if case == "ends at gap below minimum":
        api._async_ucams_json.assert_not_awaited()
        session.get.assert_not_called()
    else:
        request = api._async_ucams_json.await_args.kwargs["json_body"]
        assert request["token_d_start"] == start
        assert request["token_d_duration"] == expected_duration
    assert result["duration"] == expected_duration
    assert TOKEN not in repr(result)
    assert (tmp_path / result["relative_path"]).read_bytes() == video_bytes
    assert not list((tmp_path / "ufanet_intercom").glob(".*.part.mp4"))
    if case in {"provider disabled", "ends at gap below minimum"}:
        ffmpeg.assert_awaited_once()
        assert result["export_method"] == "ffmpeg"
    else:
        ffmpeg.assert_not_awaited()
        assert result["export_method"] == "direct"
