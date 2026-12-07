"""Guest access service contracts using a local store and a simulated provider."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.api import UfanetApi, UfanetConnectionError, UfanetResponseError
from custom_components.ufanet_intercom.const import DOMAIN
from custom_components.ufanet_intercom.guest_store import STORAGE_KEY, STORAGE_VERSION, UfanetGuestInviteStore
from custom_components.ufanet_intercom.services import async_setup_services

TOKEN = "fixture-key"
URL = f"https://example.invalid/guest?token={TOKEN}"
TEMP = {"skud_id": "7", "link": URL, "time_end": "2030-01-01"}
SHARED = {"accessId": "42", "name": "Fixture guest", "dateCreated": "2026-01-01", "expiresAt": "2030-01-01"}


@pytest.fixture
async def guest(hass):
    entry = MockConfigEntry(domain=DOMAIN, title="Fixture account", data={})
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "7")}, name="Fixture"
    )
    api = MagicMock(spec=UfanetApi)
    api.async_get_temporary_guest_links.return_value = []
    api.async_get_shared_access_users.return_value = []
    api.async_create_temporary_guest_link.return_value = {"link": URL}
    api.async_create_shared_guest_invite.return_value = {"url": URL, "access_id": 42}
    api.async_revoke_temporary_guest_link.return_value = {"status": "ok"}
    api.async_revoke_shared_access.return_value = {"status": "ok"}
    hass.data[DOMAIN] = {
        entry.entry_id: {
            "api": api,
            "coordinator": SimpleNamespace(data={7: {"id": 7}}),
        }
    }
    store = UfanetGuestInviteStore(hass)
    await store.async_load()
    async_setup_services(hass, store)

    async def call(service, **data):
        return await hass.services.async_call(
            DOMAIN, service, {"device_id": device.id, **data},
            blocking=True, return_response=True,
        )

    return api, device.id, call


async def test_guest_list_filters_other_intercoms_and_normalizes_users(guest):
    api, _, call = guest
    api.async_get_temporary_guest_links.return_value = [
        {"skud_id": None}, {**TEMP, "skud_id": 8}, TEMP,
        {"skud_id": 7, "link": "https://example.invalid/without-token"},
    ]
    api.async_get_shared_access_users.return_value = [SHARED]
    listed = await call("get_guest_access")
    assert listed["temporary_count"] == 2
    assert [item["token"] for item in listed["temporary_links"]] == [TOKEN, None]
    assert all("skud_id" not in item for item in listed["temporary_links"])
    assert listed["shared_users"][0]["access_id"] == "42"
    assert listed["shared_users"][0]["expires_at"] == "2030-01-01"
    api.async_get_shared_access_users.assert_awaited_once_with(7)


@pytest.mark.parametrize("visible", [True, False])
async def test_added_temporary_link_is_returned_even_when_listing_lags(guest, visible):
    api, _, call = guest
    api.async_get_temporary_guest_links.return_value = [
        {"skud_id": "invalid"}, {**TEMP, "skud_id": 9}, {**TEMP, "link": None},
        *([TEMP] if visible else []),
    ]
    created = await call("create_temporary_guest_link", duration_minutes=120)
    assert created["token"] == TOKEN
    assert created["time_end"] == (TEMP["time_end"] if visible else None)
    api.async_create_temporary_guest_link.assert_awaited_once_with(7, 120)


@pytest.mark.parametrize("still_present", [True, False])
async def test_temporary_link_revoke_requires_read_back(guest, still_present):
    api, _, call = guest
    invalid_and_unrelated = [
        {"skud_id": "invalid"},
        {**TEMP, "skud_id": 8},
        {**TEMP, "link": "https://example.invalid/other?token=other"},
    ]
    api.async_get_temporary_guest_links.side_effect = [
        [*invalid_and_unrelated, TEMP],
        [*invalid_and_unrelated, *([TEMP] if still_present else [])],
    ]
    if still_present:
        with pytest.raises(HomeAssistantError, match="still present"):
            await call("revoke_temporary_guest_link", token=TOKEN)
    else:
        response = await call("revoke_temporary_guest_link", token=TOKEN)
        assert response["revoked"] is True
        assert response["link"] == URL
    api.async_revoke_temporary_guest_link.assert_awaited_once_with(7, TOKEN)
    assert api.async_get_temporary_guest_links.await_count == 2


@pytest.mark.parametrize(("token", "reason"), [(" ", "empty"), (TOKEN, "not present")])
async def test_temporary_revoke_rejects_empty_or_unrelated_selection(guest, token, reason):
    api, _, call = guest
    api.async_get_temporary_guest_links.return_value = [{**TEMP, "skud_id": 8}]
    with pytest.raises(ServiceValidationError, match=reason):
        await call("revoke_temporary_guest_link", token=token)
    api.async_revoke_temporary_guest_link.assert_not_awaited()


async def test_invite_is_deduplicated_persisted_and_only_forgotten_locally(hass, guest):
    api, device_id, call = guest
    invite = await call("create_guest_invite")
    duplicate = await call("create_guest_invite")
    assert duplicate["invite_id"] == invite["invite_id"]
    listed = await call("get_guest_access")
    assert listed["generated_count"] == 1
    assert "skud_id" not in listed["generated_invites"][0]

    loaded = UfanetGuestInviteStore(hass)
    await loaded.async_load()
    assert [item["url"] for item in loaded.list_for(device_id=device_id, skud_id=7)] == [URL]
    assert not loaded.list_for(device_id="another", skud_id=7)
    assert not loaded.list_for(device_id=device_id, skud_id=8)
    assert not await loaded.async_remove(device_id=device_id, skud_id=8, invite_id=invite["invite_id"])

    forgotten = await call("forget_guest_invite", invite_id=invite["invite_id"])
    assert forgotten["removed"] is True
    assert forgotten["revoked_on_server"] is False
    api.async_revoke_shared_access.assert_not_awaited()
    with pytest.raises(ServiceValidationError, match="not found"):
        await call("forget_guest_invite", invite_id=invite["invite_id"])


@pytest.mark.parametrize("state", [[], {"invites": "invalid"}, {"invites": [None, {}, {"id": "missing-url"}]}])
async def test_guest_storage_ignores_invalid_data(hass, state):
    await Store(hass, STORAGE_VERSION, STORAGE_KEY, private=True).async_save(state)
    store = UfanetGuestInviteStore(hass)
    await store.async_load()
    assert not store.list_for(device_id="fixture", skud_id=7)


@pytest.mark.parametrize("still_present", [True, False])
async def test_shared_access_revocation_checks_selected_grant_and_result(guest, still_present):
    api, _, call = guest
    irrelevant = [{"accessId": "invalid"}, {"access_id": 77}]
    api.async_get_shared_access_users.side_effect = [
        [*irrelevant, SHARED], [*irrelevant, *([SHARED] if still_present else [])],
    ]
    if still_present:
        with pytest.raises(HomeAssistantError, match="still present"):
            await call("revoke_shared_access", access_id=42)
    else:
        result = await call("revoke_shared_access", access_id=42)
        assert result["revoked"] is True
        assert result["name"] == SHARED["name"]
    api.async_revoke_shared_access.assert_awaited_once_with(42)
    assert api.async_get_shared_access_users.await_count == 2


async def test_shared_revoke_refuses_unlisted_grant(guest):
    api, _, call = guest
    api.async_get_shared_access_users.return_value = [SHARED]
    with pytest.raises(ServiceValidationError, match="not present"):
        await call("revoke_shared_access", access_id=99)
    api.async_revoke_shared_access.assert_not_awaited()


@pytest.mark.parametrize(
    ("service", "args", "failing_method", "error_type", "expected"),
    [
        ("get_guest_access", {}, "async_get_temporary_guest_links", UfanetConnectionError, HomeAssistantError),
        ("create_temporary_guest_link", {"duration_minutes": 5}, "async_create_temporary_guest_link", UfanetResponseError, ServiceValidationError),
        ("create_temporary_guest_link", {"duration_minutes": 5}, "async_get_temporary_guest_links", UfanetConnectionError, HomeAssistantError),
        ("revoke_temporary_guest_link", {"token": TOKEN}, "async_get_temporary_guest_links", UfanetConnectionError, HomeAssistantError),
        ("revoke_temporary_guest_link", {"token": TOKEN}, "async_revoke_temporary_guest_link", UfanetResponseError, ServiceValidationError),
        ("revoke_temporary_guest_link", {"token": TOKEN}, "async_revoke_temporary_guest_link", UfanetConnectionError, HomeAssistantError),
        ("create_guest_invite", {}, "async_create_shared_guest_invite", UfanetResponseError, ServiceValidationError),
        ("create_guest_invite", {}, "async_create_shared_guest_invite", UfanetConnectionError, HomeAssistantError),
        ("revoke_shared_access", {"access_id": 42}, "async_get_shared_access_users", UfanetConnectionError, HomeAssistantError),
        ("revoke_shared_access", {"access_id": 42}, "async_revoke_shared_access", UfanetResponseError, ServiceValidationError),
        ("revoke_shared_access", {"access_id": 42}, "async_revoke_shared_access", UfanetConnectionError, HomeAssistantError),
    ],
)
async def test_guest_service_maps_provider_failures(guest, service, args, failing_method, error_type, expected):
    api, _, call = guest
    api.async_get_temporary_guest_links.return_value = [TEMP]
    api.async_get_shared_access_users.return_value = [SHARED]
    getattr(api, failing_method).side_effect = error_type("fixture provider failure")
    with pytest.raises(expected, match="fixture provider failure") as error:
        await call(service, **args)
    assert type(error.value) is expected


async def test_second_distinct_invitation_is_kept_alongside_first(guest):
    api, _, call = guest
    first = await call("create_guest_invite")
    api.async_create_shared_guest_invite.return_value = {"url": "https://example.invalid/another"}
    second = await call("create_guest_invite")
    assert first["invite_id"] != second["invite_id"]
    result = await call("get_guest_access")
    assert [invite["id"] for invite in result["generated_invites"]] == [
        second["invite_id"], first["invite_id"],
    ]
