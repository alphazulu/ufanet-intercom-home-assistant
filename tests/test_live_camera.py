"""Verify protocol selection at the live camera entity and service boundaries."""

import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from homeassistant.components.camera import Camera
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.restore_state import RestoredExtraData

from custom_components.ufanet_intercom.api import UfanetApi, UfanetApiError
from custom_components.ufanet_intercom.const import DOMAIN
from custom_components.ufanet_intercom.live_camera import (
    SERVICE_SET_LIVE_PROTOCOL,
    UfanetLiveCamera,
    async_setup_live_camera_service,
)

HLS_URL = "https://media.example.test/camera/index.m3u8"
RTSP_URL = "rtsp://media.example.test/camera"


def _camera() -> UfanetLiveCamera:
    api = Mock(
        async_get_hls_url=AsyncMock(return_value=HLS_URL),
        async_get_rtsp_url=AsyncMock(return_value=RTSP_URL),
    )
    camera = UfanetLiveCamera(api)
    camera.camera_number = "camera"
    camera.async_write_ha_state = Mock()
    return camera


@pytest.mark.asyncio
@pytest.mark.parametrize(("saved", "expected"), [(None, "hls"), ("legacy", "hls"), ("rtsp", "rtsp")])
async def test_live_protocol_restores_only_supported_values(saved, expected) -> None:
    camera = _camera()
    restore = None if saved is None else RestoredExtraData({"live_protocol": saved})
    camera.async_get_last_extra_data = AsyncMock(return_value=restore)

    await camera.async_added_to_hass()

    assert camera.extra_state_attributes == {"live_protocol": expected}
    assert camera.extra_restore_state_data.as_dict() == {"live_protocol": expected}
    assert await camera.stream_source() == (RTSP_URL if expected == "rtsp" else HLS_URL)


@pytest.mark.asyncio
async def test_live_protocol_updates_active_stream_and_preserves_choice_on_error() -> None:
    camera = _camera()
    await camera.async_set_live_protocol("hls")
    camera.async_write_ha_state.assert_not_called()

    await camera.async_set_live_protocol("rtsp")
    camera.api.async_get_rtsp_url.assert_not_called()
    assert camera.extra_state_attributes == {"live_protocol": "rtsp"}

    camera.stream = Mock()
    await camera.async_set_live_protocol("hls")
    camera.stream.update_source.assert_called_once_with(HLS_URL)
    assert camera.extra_state_attributes == {"live_protocol": "hls"}

    camera.api.async_get_rtsp_url.side_effect = UfanetApiError("unavailable")
    with pytest.raises(HomeAssistantError, match="Unable to switch"):
        await camera.async_set_live_protocol("rtsp")
    camera.stream.update_source.assert_called_once_with(HLS_URL)
    assert camera.extra_state_attributes == {"live_protocol": "hls"}


@pytest.mark.asyncio
async def test_live_protocol_switch_waits_for_stream_creation() -> None:
    camera = _camera()
    creating = asyncio.Event()
    complete = asyncio.Event()
    stream = Mock()

    async def create(camera_entity):
        assert await camera_entity.stream_source() == HLS_URL
        creating.set()
        await complete.wait()
        camera_entity.stream = stream
        return stream

    with patch.object(Camera, "async_create_stream", create):
        creating_stream = asyncio.create_task(camera.async_create_stream())
        await creating.wait()
        switching = asyncio.create_task(camera.async_set_live_protocol("rtsp"))
        await asyncio.sleep(0)
        assert camera.extra_state_attributes == {"live_protocol": "hls"}
        complete.set()
        await asyncio.gather(creating_stream, switching)

    stream.update_source.assert_called_once_with(RTSP_URL)
    assert camera.extra_state_attributes == {"live_protocol": "rtsp"}


@pytest.mark.asyncio
async def test_live_protocol_service_targets_only_live_cameras(hass) -> None:
    live = _camera()
    archive = Camera()
    live.entity_id = "camera.live"
    archive.entity_id = "camera.archive"
    live.hass = archive.hass = hass
    with patch(
        "homeassistant.helpers.service._get_platform_entities",
        return_value={live.entity_id: live, archive.entity_id: archive},
    ):
        async_setup_live_camera_service(hass)
        await hass.services.async_call(
            DOMAIN, SERVICE_SET_LIVE_PROTOCOL,
            {"entity_id": live.entity_id, "protocol": "rtsp"}, blocking=True,
        )
        with pytest.raises(ServiceValidationError, match="Select a live Ufanet camera"):
            await hass.services.async_call(
                DOMAIN, SERVICE_SET_LIVE_PROTOCOL,
                {"entity_id": archive.entity_id, "protocol": "rtsp"}, blocking=True,
            )
    assert live.extra_state_attributes == {"live_protocol": "rtsp"}


@pytest.mark.asyncio
async def test_rtsp_url_uses_same_track_and_signed_token() -> None:
    api = UfanetApi(Mock(), "fixture", "fixture")
    api.async_get_camera = AsyncMock(return_value={
        "server": {"domain": "media.example.test"},
        "token_l": "token+/=",
    })

    assert await api.async_get_rtsp_url("CAM/1", stream_number=2) == (
        "rtsp://media.example.test/CAM%2F1?token=token%2B%2F%3D&tracks=v2a1"
    )
