"""Local, account-scoped FCM diagnostic entities (no provider requests)."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import CALL_UPDATE_MODE_FCM, DOMAIN

_LOGGER = logging.getLogger(__name__)


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.utcoffset() is not None else None


def _snapshot(runtime: dict[str, Any]) -> dict[str, Any]:
    manager = runtime.get("fcm_manager")
    requested = runtime.get("call_update_mode") == CALL_UPDATE_MODE_FCM
    status = manager.status() if requested and manager is not None else {}
    fallback = requested and bool(status.get("fallback_polling_active", True))
    healthy = bool(
        status.get("active")
        and status.get("listener_running")
        and status.get("ufanet_registration_succeeded")
        and not fallback
    )
    mode = (
        "polling"
        if not requested
        else "configuration_error"
        if runtime.get("fcm_config_error_type")
        else "healthy"
        if healthy
        else "fallback"
        if fallback
        else "error"
    )
    return {
        "fcm_health": mode,
        "fcm_transport": status.get("transport_state"),
        "fcm_reconnects": status.get("reconnect_count"),
        "fcm_failures": status.get("consecutive_failures"),
        "fcm_pushes": status.get("received_push_count"),
        "fcm_sip_pushes": status.get("received_sip_push_count"),
        "fcm_last_sip_push": _timestamp(status.get("last_sip_push_at")),
        "fcm_last_push": _timestamp(status.get("last_push_at")),
        "fcm_polling_interval": runtime["call_coordinator"].scan_interval_seconds,
        "fcm_fallback": fallback,
    }


class FcmDiagnosticsCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Refresh an in-memory snapshot shared by both diagnostic platforms."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, runtime: dict[str, Any]) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name="Ufanet FCM diagnostics",
            config_entry=entry,
            update_interval=timedelta(seconds=15),
            always_update=False,
        )
        self._entry = entry
        self._runtime = runtime
        self.async_set_updated_data(_snapshot(runtime))

    async def _async_update_data(self) -> dict[str, Any]:
        if self.hass.data.get(DOMAIN, {}).get(self._entry.entry_id) is not self._runtime:
            raise UpdateFailed("Ufanet entry unloaded")
        return _snapshot(self._runtime)


def diagnostics_coordinator(
    hass: HomeAssistant, entry: ConfigEntry
) -> FcmDiagnosticsCoordinator | None:
    runtime = hass.data[DOMAIN][entry.entry_id]
    if "call_update_mode" not in runtime:
        return None
    coordinator = runtime.get("fcm_diagnostics_coordinator")
    if coordinator is None:
        coordinator = FcmDiagnosticsCoordinator(hass, entry, runtime)
        runtime["fcm_diagnostics_coordinator"] = coordinator
    return coordinator


class _FcmEntity(CoordinatorEntity[FcmDiagnosticsCoordinator]):
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: FcmDiagnosticsCoordinator, entry: ConfigEntry, key: str
    ) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_fcm_diagnostics")},
            name="Ufanet FCM",
            manufacturer="Ufanet SmartHome",
            model="Call update diagnostics",
        )


class UfanetFcmSensor(_FcmEntity, SensorEntity):
    """One allowlisted diagnostic metric."""

    def __init__(
        self, coordinator: FcmDiagnosticsCoordinator, entry: ConfigEntry, key: str
    ) -> None:
        super().__init__(coordinator, entry, key)
        if key in {"fcm_last_push", "fcm_last_sip_push"}:
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        elif key == "fcm_polling_interval":
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_state_class = SensorStateClass.MEASUREMENT
        elif key in {"fcm_reconnects", "fcm_pushes", "fcm_sip_pushes"}:
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        elif key == "fcm_health":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ["polling", "configuration_error", "healthy", "fallback", "error"]

    @property
    def native_value(self) -> Any:
        return self.coordinator.data[self._key]


class UfanetFcmFallbackSensor(_FcmEntity, BinarySensorEntity):
    """Indicate actual fallback, not intentionally selected polling mode."""

    def __init__(self, coordinator: FcmDiagnosticsCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry, "fcm_fallback")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data[self._key]


SENSOR_KEYS = (
    "fcm_health",
    "fcm_transport",
    "fcm_reconnects",
    "fcm_failures",
    "fcm_pushes",
    "fcm_sip_pushes",
    "fcm_last_sip_push",
    "fcm_last_push",
    "fcm_polling_interval",
)
