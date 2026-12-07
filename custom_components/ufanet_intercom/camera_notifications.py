"""Map UCAMS push payloads to authorized Home Assistant camera devices."""

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN, EVENT_CAMERA_NOTIFICATION
from .private_runtime import UfanetPrivateCameraRuntime, private_camera_ref

CAMERA_PUSH_REASONS = frozenset({"online", "archive"})
_MAX_EPOCH = 253_402_300_799


def _event_epoch(value: Any) -> int | None:
    if isinstance(value, str) and len(value) <= 12 and value.isdecimal():
        value = int(value)
    if type(value) is int and 0 < value <= _MAX_EPOCH:
        return value
    return None


def async_publish_camera_notification(
    hass: HomeAssistant,
    entry_id: str,
    skuds: dict[int, dict[str, Any]],
    private_runtime: UfanetPrivateCameraRuntime | None,
    data: dict[str, Any],
) -> None:
    """Publish a camera destination without provider identifiers or message text."""
    reason = data.get("reason")
    if not isinstance(reason, str) or reason not in CAMERA_PUSH_REASONS:
        return
    timestamp = _event_epoch(data.get("time"))
    if reason == "archive" and timestamp is None:
        return
    camera = data.get("camera_number")
    if type(camera) not in (str, int) or not (number := str(camera).strip()):
        return

    intercoms = [
        str(skud_id)
        for skud_id, skud in skuds.items()
        if str(skud.get("cctv_number") or "") == number
    ]
    if len(intercoms) > 1:
        return
    if intercoms:
        identifier = intercoms[0]
    else:
        identifier = private_camera_ref(number)
        if private_runtime is None or not private_runtime.camera_available(identifier):
            return
        if reason == "archive" and not private_runtime.archive_available(identifier):
            return

    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, identifier), entry_id)
    if device is None:
        return
    hass.bus.async_fire(
        EVENT_CAMERA_NOTIFICATION,
        {
            "device_id": device.id,
            "view": "archive" if reason == "archive" else "live",
            "event_epoch": timestamp,
        },
    )
