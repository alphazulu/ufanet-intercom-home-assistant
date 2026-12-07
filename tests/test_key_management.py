"""Tests for privacy-safe physical-key listing and rename services."""

from __future__ import annotations

import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom import key_management
from custom_components.ufanet_intercom.api import UfanetConnectionError
from custom_components.ufanet_intercom.const import (
    DOMAIN,
    SERVICE_LIST_PHYSICAL_KEYS,
    SERVICE_RENAME_PHYSICAL_KEY,
)
from custom_components.ufanet_intercom.key_management import (
    async_setup_key_services,
    physical_key_ref,
)

SKUD_ID = 424242


def _key(
    key_id: int,
    name: str,
    devices=(SKUD_ID,),
    created_at: int = 1_700_000_000,
    external_id: str | None = None,
):
    return {
        "key_id": key_id,
        "external_id": external_id or str(key_id),
        "name": name,
        "created_at": created_at,
        "devices": tuple(devices),
    }


def _install_runtime(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Physical keys",
        data={"username": "ACCOUNT"},
        unique_id="physical-keys",
    )
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, str(SKUD_ID))},
        name="Door",
    )

    api = MagicMock()
    api._async_ufanet_json = AsyncMock()
    api.physical_key_inventory = ()

    key_coordinator = SimpleNamespace(
        data={SKUD_ID: {"key_count": 0, "last_passage_at": None}},
        last_update_success=True,
        async_request_refresh=AsyncMock(),
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "api": api,
        "entry": entry,
        "coordinator": SimpleNamespace(
            data={SKUD_ID: {"id": SKUD_ID, "cctv_number": "CAM"}}
        ),
        "key_passage_coordinator": key_coordinator,
        "options": {},
    }
    async_setup_key_services(hass)
    return entry, device, api, key_coordinator


def test_physical_key_ref_is_stable_scoped_and_opaque() -> None:
    first = physical_key_ref("entry-a", SKUD_ID, 41)
    assert first == physical_key_ref("entry-a", SKUD_ID, 41)
    assert re.fullmatch(r"[0-9a-f]{24}", first)
    assert first != physical_key_ref("entry-b", SKUD_ID, 41)
    assert first != physical_key_ref("entry-a", SKUD_ID + 1, 41)
    assert first != physical_key_ref("entry-a", SKUD_ID, 42)
    # An opaque hexadecimal ref may contain the same digit sequence as a raw
    # provider ID by chance. Privacy means the raw ID is not the ref or a
    # separately exposed field; substring exclusion would be probabilistic.
    assert first != "41"


@pytest.mark.asyncio
async def test_list_physical_keys_hides_all_provider_identifiers(hass) -> None:
    _entry, device, api, coordinator = _install_runtime(hass)
    api.physical_key_inventory = (
        _key(
            41,
            "Front door",
            created_at=1_700_000_100,
            external_id="001234567890",
        ),
        _key(
            42,
            "Other door",
            devices=(999999,),
            created_at=1_700_000_200,
            external_id="009999999999",
        ),
    )

    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_LIST_PHYSICAL_KEYS,
        {"device_id": device.id},
        blocking=True,
        return_response=True,
    )

    assert result["count"] == 1
    assert result["keys"][0]["name"] == "Front door"
    assert result["keys"][0]["created_at"] == "2023-11-14T22:15:00+00:00"
    key_ref = result["keys"][0]["key_ref"]
    assert re.fullmatch(r"[0-9a-f]{24}", key_ref)
    assert "number" not in result["keys"][0]
    assert "key_id" not in str(result)
    assert "external_id" not in str(result)
    assert "001234567890" not in str(result)
    assert key_ref != "41"
    coordinator.async_request_refresh.assert_awaited_once()


@pytest.mark.asyncio
async def test_rename_physical_key_uses_native_contract_and_verifies_refresh(hass) -> None:
    entry, device, api, coordinator = _install_runtime(hass)
    api._async_ufanet_json.return_value = {"status": "ok", "detail": "Имя обновлено"}
    before = _key(41, "Old name")
    after = _key(41, "New name")
    api.physical_key_inventory = (before,)
    calls = 0

    async def refresh():
        nonlocal calls
        calls += 1
        if calls == 2:
            api.physical_key_inventory = (after,)

    coordinator.async_request_refresh.side_effect = refresh
    key_ref = physical_key_ref(entry.entry_id, SKUD_ID, 41)

    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_RENAME_PHYSICAL_KEY,
        {
            "device_id": device.id,
            "key_ref": key_ref,
            "new_name": "  New name  ",
        },
        blocking=True,
        return_response=True,
    )

    api._async_ufanet_json.assert_awaited_once_with(
        "POST",
        "/api/v4/key/edit/",
        json_body={"key_id": 41, "name": "New name"},
        retry_auth=False,
    )
    assert coordinator.async_request_refresh.await_count == 2
    assert result == {
        "device_id": device.id,
        "key_ref": key_ref,
        "name": "New name",
        "renamed": True,
        "verified": True,
        "unchanged": False,
    }
    assert "key_id" not in str(result)


@pytest.mark.asyncio
async def test_rename_retries_inventory_readback_without_reposting(
    hass,
    monkeypatch,
) -> None:
    """Provider propagation lag retries reads but never repeats the rename POST."""
    entry, device, api, coordinator = _install_runtime(hass)
    before = _key(41, "Old name")
    after = _key(41, "New name")
    api.physical_key_inventory = (before,)
    calls = 0

    # Keep the regression test fast while preserving the production retry count.
    monkeypatch.setattr(
        key_management,
        "RENAME_VERIFY_DELAYS",
        tuple(0.0 for _ in key_management.RENAME_VERIFY_DELAYS),
    )

    async def refresh():
        nonlocal calls
        calls += 1
        # Call 1 is the pre-write ownership refresh. The first two post-write
        # read-backs are stale; the third finally observes the renamed key.
        if calls == 4:
            api.physical_key_inventory = (after,)

    coordinator.async_request_refresh.side_effect = refresh
    key_ref = physical_key_ref(entry.entry_id, SKUD_ID, 41)

    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_RENAME_PHYSICAL_KEY,
        {
            "device_id": device.id,
            "key_ref": key_ref,
            "new_name": "New name",
        },
        blocking=True,
        return_response=True,
    )

    api._async_ufanet_json.assert_awaited_once_with(
        "POST",
        "/api/v4/key/edit/",
        json_body={"key_id": 41, "name": "New name"},
        retry_auth=False,
    )
    assert coordinator.async_request_refresh.await_count == 4
    assert result["renamed"] is True
    assert result["verified"] is True
    assert result["name"] == "New name"


@pytest.mark.asyncio
async def test_rename_rejects_stale_or_wrong_intercom_ref_without_post(hass) -> None:
    entry, device, api, _coordinator = _install_runtime(hass)
    api.physical_key_inventory = (_key(41, "Old name"),)
    wrong_ref = physical_key_ref(entry.entry_id, 999999, 41)

    with pytest.raises(ServiceValidationError, match="no longer present"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RENAME_PHYSICAL_KEY,
            {
                "device_id": device.id,
                "key_ref": wrong_ref,
                "new_name": "New name",
            },
            blocking=True,
            return_response=True,
        )
    api._async_ufanet_json.assert_not_awaited()


@pytest.mark.asyncio
async def test_rename_rejects_blank_name_without_provider_call(hass) -> None:
    entry, device, api, _coordinator = _install_runtime(hass)
    api.physical_key_inventory = (_key(41, "Old name"),)
    key_ref = physical_key_ref(entry.entry_id, SKUD_ID, 41)

    with pytest.raises(ServiceValidationError, match="must not be blank"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RENAME_PHYSICAL_KEY,
            {
                "device_id": device.id,
                "key_ref": key_ref,
                "new_name": "   ",
            },
            blocking=True,
            return_response=True,
        )
    api._async_ufanet_json.assert_not_awaited()


@pytest.mark.asyncio
async def test_rename_same_name_is_noop(hass) -> None:
    entry, device, api, coordinator = _install_runtime(hass)
    api.physical_key_inventory = (_key(41, "Same name"),)
    key_ref = physical_key_ref(entry.entry_id, SKUD_ID, 41)

    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_RENAME_PHYSICAL_KEY,
        {
            "device_id": device.id,
            "key_ref": key_ref,
            "new_name": "Same name",
        },
        blocking=True,
        return_response=True,
    )

    api._async_ufanet_json.assert_not_awaited()
    coordinator.async_request_refresh.assert_awaited_once()
    assert result["renamed"] is False
    assert result["verified"] is True
    assert result["unchanged"] is True


@pytest.mark.asyncio
async def test_rename_requires_post_write_inventory_confirmation(
    hass,
    monkeypatch,
) -> None:
    entry, device, api, coordinator = _install_runtime(hass)
    api.physical_key_inventory = (_key(41, "Old name"),)
    key_ref = physical_key_ref(entry.entry_id, SKUD_ID, 41)

    monkeypatch.setattr(
        key_management,
        "RENAME_VERIFY_DELAYS",
        tuple(0.0 for _ in key_management.RENAME_VERIFY_DELAYS),
    )

    with pytest.raises(HomeAssistantError, match="did not confirm"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RENAME_PHYSICAL_KEY,
            {
                "device_id": device.id,
                "key_ref": key_ref,
                "new_name": "New name",
            },
            blocking=True,
            return_response=True,
        )

    api._async_ufanet_json.assert_awaited_once()
    assert coordinator.async_request_refresh.await_count == (
        1 + len(key_management.RENAME_VERIFY_DELAYS)
    )


@pytest.mark.parametrize(
    ("name", "message"),
    [(42, "must be text"), ("a" * 1000, "must not exceed"), ("A\nB", "control characters")],
)
def test_key_name_validation_rejects_bad_names(name, message):
    with pytest.raises(ServiceValidationError, match=message):
        key_management._normalize_new_name(name)


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("missing entry", "config entry"),
        ("missing coordinator", "coordinator"),
        ("refresh exception", "refresh"),
        ("failed refresh", "refresh"),
        ("unknown capability", "capability is unavailable"),
        ("missing inventory", "inventory is unavailable"),
        ("duplicate inventory", "inventory is invalid"),
    ],
)
async def test_key_inventory_service_rejects_unreliable_state(hass, failure, message):
    entry, device, api, coordinator = _install_runtime(hass)
    runtime = hass.data[DOMAIN][entry.entry_id]
    if failure == "missing entry":
        runtime.pop("entry")
    elif failure == "missing coordinator":
        runtime.pop("key_passage_coordinator")
    elif failure == "refresh exception":
        coordinator.async_request_refresh.side_effect = OSError("fixture disk")
    elif failure == "failed refresh":
        coordinator.last_update_success = False
    elif failure == "unknown capability":
        coordinator.capability_known = False
        coordinator.supports_skud = lambda _: False
    elif failure == "missing inventory":
        coordinator.capability_known = True
        coordinator.supports_skud = lambda _: True
        api.physical_key_inventory = None
    else:
        api.physical_key_inventory = [_key(7, "One"), _key(7, "Two")]

    with pytest.raises(HomeAssistantError, match=message):
        await hass.services.async_call(
            DOMAIN, SERVICE_LIST_PHYSICAL_KEYS, {"device_id": device.id},
            blocking=True, return_response=True,
        )


@pytest.mark.parametrize("legacy_coordinator", [False, True])
async def test_key_list_recovers_when_intercom_does_not_advertise_recording(
    hass, legacy_coordinator
):
    entry, device, api, coordinator = _install_runtime(hass)
    if legacy_coordinator:
        coordinator.data = {}
    else:
        coordinator.capability_known = True
        coordinator.supports_skud = lambda _: False
    api.async_get_physical_keys = AsyncMock(return_value=[
        _key(41, "Assigned"),
        _key(42, "Different intercom", devices=(SKUD_ID + 1,)),
    ])

    result = await hass.services.async_call(
        DOMAIN, SERVICE_LIST_PHYSICAL_KEYS, {"device_id": device.id},
        blocking=True, return_response=True,
    )
    assert result["count"] == 1
    assert result["keys"][0]["name"] == "Assigned"
    assert result["recording_supported"] is False
    api.async_get_physical_keys.assert_awaited_once()

    with pytest.raises(ServiceValidationError, match="no longer present"):
        await hass.services.async_call(
            DOMAIN, SERVICE_RENAME_PHYSICAL_KEY,
            {"device_id": device.id, "key_ref": physical_key_ref(entry.entry_id, SKUD_ID, 42), "new_name": "Changed"},
            blocking=True, return_response=True,
        )
    api._async_ufanet_json.assert_not_awaited()


async def test_key_rename_uses_inventory_directly_without_recording(hass):
    entry, device, api, coordinator = _install_runtime(hass)
    coordinator.capability_known = True
    coordinator.supports_skud = lambda _: False
    before = _key(41, "Old")
    after = _key(41, "Changed")
    api.async_get_physical_keys = AsyncMock(side_effect=[[before], [after]])

    result = await hass.services.async_call(
        DOMAIN, SERVICE_RENAME_PHYSICAL_KEY,
        {"device_id": device.id, "key_ref": physical_key_ref(entry.entry_id, SKUD_ID, 41), "new_name": "Changed"},
        blocking=True, return_response=True,
    )

    assert result["verified"] and result["renamed"] and result["name"] == "Changed"
    coordinator.async_request_refresh.assert_awaited_once()
    assert api.async_get_physical_keys.await_count == 2
    api._async_ufanet_json.assert_awaited_once_with(
        "POST", "/api/v4/key/edit/", json_body={"key_id": 41, "name": "Changed"},
        retry_auth=False,
    )


async def test_key_list_reports_fallback_failure_without_showing_stale_keys(hass):
    _entry, device, api, coordinator = _install_runtime(hass)
    coordinator.capability_known = True
    coordinator.supports_skud = lambda _: False
    api.physical_key_inventory = (_key(41, "Stale"),)
    api.async_get_physical_keys = AsyncMock(side_effect=UfanetConnectionError("offline"))
    with pytest.raises(HomeAssistantError, match="Unable to refresh"):
        await hass.services.async_call(
            DOMAIN, SERVICE_LIST_PHYSICAL_KEYS, {"device_id": device.id},
            blocking=True, return_response=True,
        )


@pytest.mark.parametrize("failure", ["ambiguous", "provider failure"])
async def test_key_rename_never_writes_ambiguous_targets_or_retries_provider_failure(hass, failure):
    entry, device, api, coordinator = _install_runtime(hass)
    original = _key(41, "Old")
    api.physical_key_inventory = [original, original] if failure == "ambiguous" else [original]
    api._async_ufanet_json.side_effect = UfanetConnectionError("fixture")
    with pytest.raises(HomeAssistantError, match="reference is invalid|rename request failed"):
        await hass.services.async_call(
            DOMAIN, SERVICE_RENAME_PHYSICAL_KEY,
            {"device_id": device.id, "key_ref": physical_key_ref(entry.entry_id, SKUD_ID, 41), "new_name": "New"},
            blocking=True, return_response=True,
        )
    assert api._async_ufanet_json.await_count == int(failure == "provider failure")
    coordinator.async_request_refresh.assert_awaited_once()


async def test_key_rename_handles_provider_refusal_inside_http_success(hass):
    entry, device, api, coordinator = _install_runtime(hass)
    api.physical_key_inventory = (_key(41, "Old"),)
    api._async_ufanet_json.return_value = {
        "status": "ok", "detail": "Данный функционал не доступен, необходимо обновить приложение",
    }

    with pytest.raises(ServiceValidationError, match="функция недоступна"):
        await hass.services.async_call(
            DOMAIN, SERVICE_RENAME_PHYSICAL_KEY,
            {"device_id": device.id, "key_ref": physical_key_ref(entry.entry_id, SKUD_ID, 41), "new_name": "Changed"},
            blocking=True, return_response=True,
        )

    api._async_ufanet_json.assert_awaited_once_with(
        "POST", "/api/v4/key/edit/", json_body={"key_id": 41, "name": "Changed"},
        retry_auth=False,
    )
    coordinator.async_request_refresh.assert_awaited_once()


async def test_key_verification_ignores_transient_bad_readbacks(hass, monkeypatch):
    entry, device, api, coordinator = _install_runtime(hass)
    api.physical_key_inventory = [_key(41, "Old")]
    monkeypatch.setattr(key_management, "RENAME_VERIFY_DELAYS", [0, 0.001, 0, 0, 0])
    attempts = 0

    async def refresh():
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            raise OSError("fixture transient failure")
        if attempts == 3:
            coordinator.last_update_success = False
        else:
            coordinator.last_update_success = True
            if attempts == 4:
                api.physical_key_inventory = None
            elif attempts == 5:
                api.physical_key_inventory = [{"devices": [SKUD_ID]}]
            elif attempts == 6:
                api.physical_key_inventory = [_key(41, "New")]

    coordinator.async_request_refresh.side_effect = refresh
    response = await hass.services.async_call(
        DOMAIN, SERVICE_RENAME_PHYSICAL_KEY,
        {"device_id": device.id, "key_ref": physical_key_ref(entry.entry_id, SKUD_ID, 41), "new_name": "New"},
        blocking=True, return_response=True,
    )
    assert response["verified"] is True
    assert attempts == 6
    api._async_ufanet_json.assert_awaited_once()


async def test_registering_key_services_twice_keeps_existing_handlers(hass):
    _entry, _device, _api, _coordinator = _install_runtime(hass)
    services_before = hass.services.async_services()[DOMAIN]
    async_setup_key_services(hass)
    assert hass.services.async_services()[DOMAIN] == services_before
