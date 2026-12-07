"""Integration-style tests for FCM authorized-session security services."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.api import UfanetConnectionError
from custom_components.ufanet_intercom.authorized_devices import async_setup_authorized_device_services
from custom_components.ufanet_intercom.fcm import UfanetFcmManager
from custom_components.ufanet_intercom.fcm_sessions import authorized_session_ref

from custom_components.ufanet_intercom.const import (
    CONF_USERNAME,
    DOMAIN,
    SERVICE_LIST_FCM_SESSIONS,
    SERVICE_REVOKE_FCM_SESSION,
    SERVICE_REVOKE_OTHER_FCM_SESSIONS,
)
from custom_components.ufanet_intercom.services import async_setup_services


def _device_row(device_id: str, title: str, when: str, platform: str = "Android"):
    return {
        "device_id": device_id,
        "title": title,
        "last_update": when,
        "is_call_access": True,
        "os": 0,
        "os_display": platform,
    }


def _install_runtime(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="FCM security",
        data={CONF_USERNAME: "ACCOUNT"},
        unique_id="fcm-security",
    )
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "7")},
        name="Door",
    )
    api = MagicMock()
    api.async_get_authorized_fcm_devices = AsyncMock()
    api.async_logout_fcm_device = AsyncMock()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "api": api,
        "entry": entry,
        "coordinator": SimpleNamespace(data={7: {"id": 7, "cctv_number": "CAM"}}),
        "options": {},
    }
    async_setup_services(hass, MagicMock())
    return device, api


@pytest.mark.asyncio
async def test_list_fcm_sessions_hides_provider_ids_and_marks_ha_owned(hass) -> None:
    device, api = _install_runtime(hass)
    api.async_get_authorized_fcm_devices.return_value = [
        _device_row("ha-private", "Home Assistant", "2026-09-03T01:00:00Z"),
        _device_row("phone-private", "Unknown Phone", "2026-09-02T01:00:00Z", "iOS"),
    ]
    with patch(
        "custom_components.ufanet_intercom.services.async_owned_fcm_device_ids_for_account",
        AsyncMock(return_value={"ha-private"}),
    ):
        result = await hass.services.async_call(
            DOMAIN,
            SERVICE_LIST_FCM_SESSIONS,
            {"device_id": device.id},
            blocking=True,
            return_response=True,
        )
    assert result["count"] == 2
    assert result["protected_count"] == 1
    assert result["revocable_count"] == 1
    assert "ha-private" not in str(result)
    assert "phone-private" not in str(result)


@pytest.mark.asyncio
async def test_revoke_fcm_session_rejects_protected_ha_registration(hass) -> None:
    device, api = _install_runtime(hass)
    api.async_get_authorized_fcm_devices.return_value = [
        _device_row("ha-private", "Home Assistant", "2026-09-03T01:00:00Z")
    ]
    with patch(
        "custom_components.ufanet_intercom.services.async_owned_fcm_device_ids_for_account",
        AsyncMock(return_value={"ha-private"}),
    ):
        listed = await hass.services.async_call(
            DOMAIN,
            SERVICE_LIST_FCM_SESSIONS,
            {"device_id": device.id},
            blocking=True,
            return_response=True,
        )
        with pytest.raises(ServiceValidationError, match="protected"):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_REVOKE_FCM_SESSION,
                {
                    "device_id": device.id,
                    "session_ref": listed["sessions"][0]["session_ref"],
                    "confirm": True,
                },
                blocking=True,
                return_response=True,
            )
    api.async_logout_fcm_device.assert_not_awaited()


@pytest.mark.asyncio
async def test_revoke_fcm_session_refetches_and_verifies_disappearance(hass) -> None:
    device, api = _install_runtime(hass)
    target = _device_row("phone-private", "Phone", "2026-09-03T01:00:00Z")
    api.async_get_authorized_fcm_devices.return_value = [target]
    with patch(
        "custom_components.ufanet_intercom.services.async_owned_fcm_device_ids_for_account",
        AsyncMock(return_value=set()),
    ):
        listed = await hass.services.async_call(
            DOMAIN,
            SERVICE_LIST_FCM_SESSIONS,
            {"device_id": device.id},
            blocking=True,
            return_response=True,
        )
        api.async_get_authorized_fcm_devices.side_effect = [[target], []]
        result = await hass.services.async_call(
            DOMAIN,
            SERVICE_REVOKE_FCM_SESSION,
            {
                "device_id": device.id,
                "session_ref": listed["sessions"][0]["session_ref"],
                "confirm": True,
            },
            blocking=True,
            return_response=True,
        )
    assert result["revoked"] is True
    assert "phone-private" not in str(result)
    api.async_logout_fcm_device.assert_awaited_once_with(device_id="phone-private")


@pytest.mark.asyncio
async def test_bulk_revoke_aborts_when_devices_change_but_count_matches(hass) -> None:
    device, api = _install_runtime(hass)
    api.async_get_authorized_fcm_devices.return_value = [
        _device_row("one", "One", "2026-09-03T01:00:00Z"),
        _device_row("two", "Two", "2026-09-03T00:00:00Z"),
    ]
    with patch(
        "custom_components.ufanet_intercom.services.async_owned_fcm_device_ids_for_account",
        AsyncMock(return_value=set()),
    ):
        with pytest.raises(ServiceValidationError, match="eligible Ufanet devices changed"):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_REVOKE_OTHER_FCM_SESSIONS,
                {
                    "device_id": device.id,
                    "expected_refs": ["1" * 24, "2" * 24],
                    "confirm": True,
                },
                blocking=True,
                return_response=True,
            )
    api.async_logout_fcm_device.assert_not_awaited()


def _registered_session_services(hass):
    device, api = _install_runtime(hass)
    async_setup_authorized_device_services(hass)
    api.async_unregister_fcm_device = AsyncMock()
    entry_id = next(iter(device.config_entries))

    async def call(service, **data):
        return await hass.services.async_call(
            DOMAIN, service, {"device_id": device.id, **data},
            blocking=True, return_response=True,
        )

    return api, entry_id, call


_BULK_SERVICES = (
    ("revoke_other_fcm_sessions", "async_logout_fcm_device", "revoked_count"),
    ("revoke_other_authorized_devices", "async_logout_fcm_device", "revoked_count"),
    ("unregister_other_fcm_registrations", "async_unregister_fcm_device", "unregistered_count"),
)


@pytest.mark.parametrize(("service", "method", "count_key"), _BULK_SERVICES)
@pytest.mark.parametrize("outcome", ["removed", "provider failure", "still listed"])
async def test_bulk_session_actions_validate_read_back(hass, service, method, count_key, outcome):
    api, entry_id, call = _registered_session_services(hass)
    target = _device_row("fixture-1", "Phone", "2026-09-04T00:00:00Z")
    other = _device_row("fixture-2", "Tablet", "2026-09-04T00:00:00Z")
    api.async_get_authorized_fcm_devices.side_effect = [
        [target, other], [target] if outcome == "still listed" else [],
    ]
    write = getattr(api, method)
    fields = {
        "expected_refs": [authorized_session_ref(entry_id, item["device_id"]) for item in (target, other)],
        "confirm": True,
    }
    if outcome == "provider failure":
        write.side_effect = [None, UfanetConnectionError("fixture failure")]
        with pytest.raises(HomeAssistantError, match="failed after 1 successful"):
            await call(service, **fields)
        api.async_get_authorized_fcm_devices.assert_awaited_once()
    elif outcome == "still listed" and count_key == "revoked_count":
        with pytest.raises(HomeAssistantError, match="verification failed"):
            await call(service, **fields)
    else:
        response = await call(service, **fields)
        assert response[count_key] == 2
        if outcome == "still listed":
            assert response["authorized_device_still_visible_count"] == 1
        elif count_key == "revoked_count":
            assert response["protected_count"] == 0
    assert {write_call.kwargs["device_id"] for write_call in write.await_args_list} == {
        "fixture-1", "fixture-2",
    }
    assert write.await_count == 2


@pytest.mark.parametrize("service", ["revoke_other_fcm_sessions", "revoke_other_authorized_devices"])
@pytest.mark.parametrize("outcome", ["ownership unavailable", "invalid list"])
async def test_bulk_logout_reports_failed_confirmation_after_single_write(hass, service, outcome):
    api, entry_id, call = _registered_session_services(hass)
    target = _device_row("fixture", "Phone", "2026-09-04T00:00:00Z")
    after = [] if outcome == "ownership unavailable" else [{"device_id": "unrelated"}]
    api.async_get_authorized_fcm_devices.side_effect = [[target], after]
    with (
        patch(
            "custom_components.ufanet_intercom.fcm_sessions._fcm_store",
            return_value=SimpleNamespace(async_load=AsyncMock(side_effect=[
                None,
                OSError("fixture disk error") if outcome == "ownership unavailable" else None,
            ])),
        ),
        pytest.raises(HomeAssistantError, match="(?:revoked, but|refreshed session list is invalid)"),
    ):
        await call(service, expected_refs=[authorized_session_ref(entry_id, "fixture")], confirm=True)
    api.async_logout_fcm_device.assert_awaited_once_with(device_id="fixture")


_SINGLE_SERVICES = (
    ("revoke_fcm_session", "session_ref", "async_logout_fcm_device"),
    ("revoke_authorized_device", "authorization_ref", "async_logout_fcm_device"),
    ("unregister_fcm_registration", "fcm_ref", "async_unregister_fcm_device"),
)


@pytest.mark.parametrize(("service", "field", "method"), _SINGLE_SERVICES)
@pytest.mark.parametrize("outcome", ["missing", "provider failure", "still listed"])
async def test_single_session_actions_reject_stale_targets_and_report_provider_failures(
    hass, service, field, method, outcome,
):
    api, entry_id, call = _registered_session_services(hass)
    target = _device_row("fixture", "Phone", "2026-09-04T00:00:00Z")
    api.async_get_authorized_fcm_devices.return_value = [target]
    write = getattr(api, method)
    selected_ref = authorized_session_ref(entry_id, "fixture")
    if outcome == "missing":
        with pytest.raises(ServiceValidationError, match="no longer present"):
            await call(service, **{field: "0" * 24, "confirm": True})
        write.assert_not_awaited()
        return
    if outcome == "provider failure":
        write.side_effect = UfanetConnectionError("fixture failure")
        with pytest.raises(HomeAssistantError, match="request failed"):
            await call(service, **{field: selected_ref, "confirm": True})
    elif method == "async_logout_fcm_device":
        with pytest.raises(HomeAssistantError, match="still present"):
            await call(service, **{field: selected_ref, "confirm": True})
    else:
        result = await call(service, **{field: selected_ref, "confirm": True})
        assert result["authorized_device_still_visible"] is True
    write.assert_awaited_once_with(device_id="fixture")


@pytest.mark.parametrize("service", ["list_fcm_sessions", "list_authorized_devices"])
@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("missing entry", "config entry"),
        ("blank account", "account identity"),
        ("ownership error", "verify Home Assistant"),
        ("malformed device", "invalid"),
    ],
)
async def test_device_management_refuses_untrusted_inventory(hass, service, case, message):
    api, entry_id, call = _registered_session_services(hass)
    runtime = hass.data[DOMAIN][entry_id]
    api.async_get_authorized_fcm_devices.return_value = [{"device_id": ""}]
    store = SimpleNamespace(async_load=AsyncMock())
    if case == "missing entry":
        runtime.pop("entry")
    elif case == "blank account":
        runtime["entry"] = SimpleNamespace(data={CONF_USERNAME: " "})
    elif case == "ownership error":
        store.async_load.side_effect = OSError("fixture disk")
    with (
        patch("custom_components.ufanet_intercom.fcm_sessions._fcm_store", return_value=store),
        pytest.raises(HomeAssistantError, match=message),
    ):
        await call(service)
    if case == "malformed device":
        api.async_get_authorized_fcm_devices.assert_awaited_once()
    else:
        api.async_get_authorized_fcm_devices.assert_not_awaited()


async def test_inventory_action_requires_matching_loaded_device(hass):
    _api, _entry_id, _call = _registered_session_services(hass)

    with pytest.raises(ServiceValidationError, match="was not found"):
        await hass.services.async_call(
            DOMAIN, "list_authorized_devices", {"device_id": "missing"},
            blocking=True, return_response=True,
        )
    other_entry = MockConfigEntry(domain=DOMAIN, title="Not configured", data={})
    other_entry.add_to_hass(hass)
    other_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=other_entry.entry_id, identifiers={(DOMAIN, "8")}
    )
    with pytest.raises(ServiceValidationError, match="exactly one"):
        await hass.services.async_call(
            DOMAIN, "list_authorized_devices", {"device_id": other_device.id},
            blocking=True, return_response=True,
        )
    hass.data[DOMAIN] = None
    with pytest.raises(ServiceValidationError, match="runtime is unavailable"):
        await hass.services.async_call(
            DOMAIN, "list_authorized_devices", {"device_id": other_device.id},
            blocking=True, return_response=True,
        )


async def test_single_authorization_cannot_revoke_home_assistant_registration(hass):
    api, entry_id, call = _registered_session_services(hass)
    protected = UfanetFcmManager._default_state()["ufanet_device_id"]
    hass.data[DOMAIN][entry_id]["fcm_manager"] = SimpleNamespace(owned_device_id=protected)
    api.async_get_authorized_fcm_devices.return_value = [_device_row(protected, "HA", "2026-01-01T00:00:00Z")]
    with pytest.raises(ServiceValidationError, match="protected"):
        await call(
            "revoke_authorized_device",
            authorization_ref=authorized_session_ref(entry_id, protected),
            confirm=True,
        )
    api.async_logout_fcm_device.assert_not_awaited()


@pytest.mark.parametrize(("service", "field", "_write"), _SINGLE_SERVICES)
async def test_ambiguous_authorized_ref_is_a_validation_error(hass, service, field, _write):
    api, entry_id, call = _registered_session_services(hass)
    api.async_get_authorized_fcm_devices.return_value = [
        _device_row("fixture", "Phone", "2026-01-01T00:00:00Z")
    ]
    module = "services" if service == "revoke_fcm_session" else "authorized_devices"
    with (
        patch(
            f"custom_components.ufanet_intercom.{module}.resolve_authorized_session",
            side_effect=ValueError("ambiguous device ref"),
        ),
        pytest.raises(ServiceValidationError, match="ambiguous"),
    ):
        await call(service, **{field: authorized_session_ref(entry_id, "fixture"), "confirm": True})
    getattr(api, _write).assert_not_awaited()


async def test_authorized_services_remain_registered_once(hass):
    _device, _api = _install_runtime(hass)
    async_setup_authorized_device_services(hass)
    original = hass.services.async_services()[DOMAIN]
    async_setup_authorized_device_services(hass)
    assert hass.services.async_services()[DOMAIN] == original
