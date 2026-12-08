"""Live camera transport shared by intercom and standalone cameras."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

import voluptuous as vol

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity
from homeassistant.helpers.service import async_register_platform_entity_service

from .api import UfanetApi, UfanetApiError
from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.components.stream import Stream

_LOGGER = logging.getLogger(__name__)
_PROTOCOLS = ("hls", "rtsp")
_PROTOCOL_ATTRIBUTE = "live_protocol"
SERVICE_SET_LIVE_PROTOCOL = "set_live_protocol"


class UfanetLiveCamera(Camera, RestoreEntity):
    """Keep the live protocol independently for each Home Assistant camera."""

    _attr_has_entity_name = True
    _attr_translation_key = "camera"
    _attr_supported_features = CameraEntityFeature.STREAM
    camera_number: str

    def __init__(self, api: UfanetApi) -> None:
        super().__init__()
        self.api = api
        self._protocol = "hls"
        self._protocol_lock = asyncio.Lock()

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        """Expose the selected protocol without publishing a media URL."""
        return {_PROTOCOL_ATTRIBUTE: self._protocol}

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        """Store the selection when the camera is unavailable."""
        return RestoredExtraData(self.extra_state_attributes)

    async def async_added_to_hass(self) -> None:
        """Restore the live protocol stored with this camera's state."""
        await super().async_added_to_hass()
        data = await self.async_get_last_extra_data()
        if data is not None and (saved := data.as_dict().get(_PROTOCOL_ATTRIBUTE)) in _PROTOCOLS:
            self._protocol = saved

    async def _async_live_source(self, protocol: str) -> str:
        if protocol == "rtsp":
            return await self.api.async_get_rtsp_url(self.camera_number, stream_number=1)
        return await self.api.async_get_hls_url(self.camera_number, stream_number=1)

    async def stream_source(self) -> str | None:
        """Return a fresh signed URL for the selected live protocol."""
        try:
            return await self._async_live_source(self._protocol)
        except UfanetApiError as err:
            _LOGGER.warning("Unable to obtain Ufanet live stream (%s)", type(err).__name__)
            return None

    async def async_create_stream(self) -> Stream | None:
        """Coordinate stream creation with changes to the protocol."""
        async with self._protocol_lock:
            return await super().async_create_stream()

    async def async_set_live_protocol(self, protocol: str) -> None:
        """Switch an open Home Assistant stream and remember the choice."""
        async with self._protocol_lock:
            if self._protocol == protocol:
                return
            if self.stream is not None:
                try:
                    source = await self._async_live_source(protocol)
                except UfanetApiError:
                    raise HomeAssistantError("Unable to switch the Ufanet live stream") from None
                self.stream.update_source(source)
            self._protocol = protocol
            self.async_update_token()
            self.async_write_ha_state()


async def _async_set_live_protocol(entity: Entity, call: ServiceCall) -> None:
    if not isinstance(entity, UfanetLiveCamera):
        raise ServiceValidationError("Select a live Ufanet camera")
    await entity.async_set_live_protocol(call.data["protocol"])


def async_setup_live_camera_service(hass: HomeAssistant) -> None:
    """Register protocol selection with Home Assistant's entity control checks."""
    async_register_platform_entity_service(
        hass,
        DOMAIN,
        SERVICE_SET_LIVE_PROTOCOL,
        entity_domain="camera",
        func=_async_set_live_protocol,
        schema={vol.Required("protocol"): vol.In(_PROTOCOLS)},
    )
