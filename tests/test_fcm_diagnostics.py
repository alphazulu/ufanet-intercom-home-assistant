"""FCM diagnostics: memory-only data and account-level platform wiring."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.binary_sensor import async_setup_entry as setup_binary
from custom_components.ufanet_intercom.const import CALL_UPDATE_MODE_FCM, DOMAIN
from custom_components.ufanet_intercom.fcm_diagnostics import (
    SENSOR_KEYS,
    UfanetFcmFallbackSensor,
    UfanetFcmSensor,
    _snapshot,
)
from custom_components.ufanet_intercom.sensor import async_setup_entry as setup_sensor


def _runtime(mode=CALL_UPDATE_MODE_FCM):
    passage = MagicMock()
    passage.capability_known = False
    passage.data = {}
    passage.async_add_listener.return_value = lambda: None
    return {
        "call_update_mode": mode,
        "coordinator": SimpleNamespace(data={}),
        "call_coordinator": SimpleNamespace(scan_interval_seconds=10),
        "key_passage_coordinator": passage,
        "fcm_manager": None,
    }


def test_polling_vs_missing_fcm():
    runtime = _runtime("polling")
    snapshot = _snapshot(runtime)
    assert snapshot["fcm_health"] == "polling"
    assert snapshot["fcm_fallback"] is False
    assert snapshot["fcm_pushes"] is None
    assert snapshot["fcm_polling_interval"] == 10
    runtime["call_update_mode"] = CALL_UPDATE_MODE_FCM
    assert _snapshot(runtime)["fcm_health"] == "fallback"
    assert _snapshot(runtime)["fcm_fallback"] is True
    runtime["fcm_config_error_type"] = "ValueError"
    assert _snapshot(runtime)["fcm_health"] == "configuration_error"


def test_healthy_snapshot_is_privacy_minimized_and_timestamp_aware():
    runtime = _runtime()
    runtime["call_coordinator"].scan_interval_seconds = 300
    manager = runtime["fcm_manager"] = MagicMock()
    manager.status.return_value = {
        "active": True, "listener_running": True, "fallback_polling_active": False,
        "ufanet_registration_succeeded": True,
        "transport_state": "RUNNING", "reconnect_count": 2,
        "consecutive_failures": 0, "received_push_count": 5,
        "received_sip_push_count": 2, "last_push_at": "2026-07-01T10:30:00Z",
        "last_sip_push_at": "2026-07-01T10:29:00", "token": "not-exposed",
    }
    snapshot = _snapshot(runtime)
    assert set(snapshot) == set(SENSOR_KEYS) | {"fcm_fallback"}
    assert snapshot["fcm_health"] == "healthy"
    assert snapshot["fcm_transport"] == "RUNNING"
    assert snapshot["fcm_fallback"] is False
    assert snapshot["fcm_last_push"] == datetime(2026, 7, 1, 10, 30, tzinfo=timezone.utc)
    assert snapshot["fcm_last_sip_push"] is None
    manager.status.return_value["last_sip_push_at"] = "not-a-date"
    assert "not-exposed" not in repr(snapshot)
    manager.status.assert_called_once_with()
    manager.status.return_value["ufanet_registration_succeeded"] = False
    assert _snapshot(runtime)["fcm_health"] == "error"
    assert _snapshot(runtime)["fcm_last_sip_push"] is None
    manager.status.return_value["fallback_polling_active"] = True
    assert _snapshot(runtime)["fcm_health"] == "fallback"


@pytest.mark.asyncio
async def test_platforms_share_coordinator_and_track_reconnect_and_unload(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    runtime = _runtime()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = runtime
    sensors, binary = [], []
    await setup_sensor(hass, entry, sensors.extend)
    await setup_binary(hass, entry, binary.extend)
    assert len(sensors) == 9
    assert len(binary) == 1
    assert all(isinstance(s, UfanetFcmSensor) for s in sensors)
    assert isinstance(binary[0], UfanetFcmFallbackSensor)
    entities = sensors + binary
    coordinator = sensors[0].coordinator
    assert all(s.coordinator is coordinator for s in entities)
    assert len({s.unique_id for s in entities}) == 10
    assert all(s.entity_category == EntityCategory.DIAGNOSTIC for s in entities)
    assert all(s.device_info == entities[0].device_info for s in entities)
    assert binary[0].is_on is True
    assert sensors[0].native_value == "fallback"
    manager = runtime["fcm_manager"] = MagicMock()
    manager.status.return_value = {
        "active": True, "listener_running": True, "fallback_polling_active": False,
        "ufanet_registration_succeeded": True,
        "transport_state": "RUNNING", "received_push_count": 3,
    }
    runtime["call_coordinator"].scan_interval_seconds = 300
    await coordinator.async_refresh()
    assert sensors[0].native_value == "healthy"
    assert binary[0].is_on is False
    manager.status.return_value.update(active=False, listener_running=False, fallback_polling_active=True)
    await coordinator.async_refresh()
    assert sensors[0].native_value == "fallback"
    assert binary[0].is_on is True
    hass.data[DOMAIN].pop(entry.entry_id)
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    await coordinator.async_shutdown()
