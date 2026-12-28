"""Shared entity helpers for Ufanet Intercom."""

from __future__ import annotations

import hashlib
from typing import Any

from homeassistant.helpers.device_registry import DeviceEntry, DeviceInfo

from .const import DOMAIN


def device_entry_ids(device: DeviceEntry) -> set[str]:
    """Resolve ownership for current, legacy and composite HA devices."""
    if getattr(device, "is_composite_device", False) or not hasattr(device, "config_entry_id"):
        return device.config_entries
    return {device.config_entry_id} if device.config_entry_id else set()


def device_name(skud: dict[str, Any]) -> str:
    """Return the best human-readable device name from the API object."""
    return (
        skud.get("custom_name")
        or skud.get("string_view")
        or f"Ufanet intercom {skud.get('id', 'unknown')}"
    )


def intercom_ref(skud_id: int, entry_id: str = "") -> str:
    """Return the opaque reference used in public intercom event payloads."""
    return "intercom_" + hashlib.sha256(f"{entry_id}\0{skud_id}".encode()).hexdigest()[:20]


def device_info(skud: dict[str, Any]) -> DeviceInfo:
    """Build Home Assistant device information."""
    role = skud.get("role") or {}
    role_name = role.get("name") or "Intercom"
    model_number = skud.get("model")
    model = f"{role_name} (model {model_number})" if model_number is not None else role_name
    return DeviceInfo(
        identifiers={(DOMAIN, str(skud["id"]))},
        name=device_name(skud),
        manufacturer="Ufanet SmartHome",
        model=model,
    )
