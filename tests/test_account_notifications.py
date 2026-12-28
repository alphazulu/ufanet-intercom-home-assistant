"""Verify authenticated, read-only access to the provider notification journal."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized

from custom_components.ufanet_intercom.account_services import async_setup_notification_service
from custom_components.ufanet_intercom.api import UfanetApi
from custom_components.ufanet_intercom.const import DOMAIN
from custom_components.ufanet_intercom.entity import device_entry_ids


@pytest.fixture
def api(hass):
    api = UfanetApi(SimpleNamespace(request=AsyncMock()), "contract", "password")
    api._access_token = "test-jwt"
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_notification_service(hass)
    return api


async def _call(hass, user, **data):
    return await hass.services.async_call(
        DOMAIN, "get_notifications", data, blocking=True, return_response=True,
        context=Context(user_id=user.id),
    )


async def test_journal_returns_one_page_of_safe_fields(hass, api):
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    api._session.request.return_value = SimpleNamespace(
        status=200, text=AsyncMock(return_value=json.dumps({
            "next": "https://example.invalid/do-not-follow",
            "results": [
                {"title": "Notice", "body": "<b>Text</b>", "created_at": "2026-10-02 12:31:10+0300", "link": "private"},
                {"title": None, "body": {"secret": 1}, "created_at": "malformed"},
                None,
            ],
        })),
    )
    assert await _call(hass, admin, page=2) == {
        "notifications": [
            {"title": "Notice", "body": "<b>Text</b>", "created_at": "2026-10-02T12:31:10+03:00"},
            {"title": None, "body": None, "created_at": None},
        ],
        "page": 2,
        "has_more": True,
    }
    api._session.request.assert_awaited_once_with(
        "GET", "https://dom.ufanet.ru/api/v1/notifications/",
        headers={"Accept": "application/json", "Authorization": "JWT test-jwt"},
        params={"page": 2}, json=None,
    )


@pytest.mark.parametrize("response", [{}, [], {"results": None}])
async def test_journal_rejects_malformed_provider_data(hass, api, response):
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    api._session.request.return_value = SimpleNamespace(
        status=200, text=AsyncMock(return_value=json.dumps(response)),
    )
    with pytest.raises(HomeAssistantError, match="Unable to load Ufanet notifications"):
        await _call(hass, admin)


async def test_journal_is_private_to_admins(hass, api):
    await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    user = await hass.auth.async_create_user("User", group_ids=[GROUP_ID_USER])
    with pytest.raises(Unauthorized):
        await _call(hass, user)
    api._session.request.assert_not_awaited()

@pytest.mark.parametrize(("device", "expected"), [
    (SimpleNamespace(config_entry_id="current"), {"current"}),
    (SimpleNamespace(config_entry_id=None), set()),
    (SimpleNamespace(config_entries={"legacy"}), {"legacy"}),
    (SimpleNamespace(config_entry_id=None, is_composite_device=True, config_entries={"a", "b"}), {"a", "b"}),
])
def test_device_ownership_uses_supported_registry_fields(device, expected):
    assert device_entry_ids(device) == expected
