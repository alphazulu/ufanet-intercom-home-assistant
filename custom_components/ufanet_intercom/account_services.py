"""On-demand services that read private Ufanet account data."""

from datetime import datetime
from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_register_admin_service

from .api import UfanetApi, UfanetApiError, UfanetResponseError
from .const import DOMAIN
from .entity import device_entry_ids

SERVICE_GET_NOTIFICATIONS = "get_notifications"
ACCOUNT_PAGE_SCHEMA = vol.Schema(
    {
        vol.Optional("config_entry_id"): cv.string,
        vol.Optional("device_id"): cv.string,
        vol.Optional("page", default=1): vol.All(vol.Coerce(int), vol.Range(min=1)),
    }
)


def resolve_account(hass: HomeAssistant, call: ServiceCall) -> tuple[str, UfanetApi]:
    """Resolve the loaded account selected explicitly or by its device."""
    entry_id = call.data.get("config_entry_id")
    device_id = call.data.get("device_id")
    device_entries = None
    if device_id is not None:
        device = dr.async_get(hass).async_get(device_id)
        if device is None:
            raise ServiceValidationError("Selected Ufanet device was not found")
        device_entries = device_entry_ids(device)
    runtimes = hass.data.get(DOMAIN, {})
    accounts = [
        (key, runtime["api"])
        for key, runtime in runtimes.items()
        if (entry_id is None or key == entry_id)
        and (device_entries is None or key in device_entries)
        and isinstance(runtime, dict)
        and isinstance(runtime.get("api"), UfanetApi)
    ]
    if not accounts:
        raise ServiceValidationError("No matching Ufanet account is loaded")
    if len(accounts) > 1:
        raise ServiceValidationError("Select a Ufanet account with config_entry_id")
    return accounts[0]


def optional_account_date(value: Any) -> str | None:
    """Normalize an optional timestamp in an account response."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _notification_page(payload: Any) -> tuple[list[dict[str, Any]], bool]:
    if not isinstance(payload, dict) or not isinstance(rows := payload.get("results"), list):
        raise UfanetResponseError("Unexpected Ufanet notifications response")
    notifications = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = row.get("title")
        body = row.get("body")
        notifications.append(
            {
                "title": title if isinstance(title, str) else None,
                "body": body if isinstance(body, str) else None,
                "created_at": optional_account_date(row.get("created_at")),
            }
        )
    return notifications, bool(payload.get("next"))


def async_setup_notification_service(hass: HomeAssistant) -> None:
    """Register the administrator-only notification inbox."""
    async def async_get_notifications(call: ServiceCall) -> ServiceResponse:
        _, api = resolve_account(hass, call)
        page = call.data["page"]
        try:
            notifications, has_more = _notification_page(await api.async_get_notifications(page))
        except UfanetApiError as err:
            raise HomeAssistantError("Unable to load Ufanet notifications") from err
        return {"notifications": notifications, "page": page, "has_more": has_more}

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_GET_NOTIFICATIONS,
        async_get_notifications,
        schema=ACCOUNT_PAGE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
