"""Home Assistant permissions for services that target a device."""

from collections.abc import Awaitable, Callable

import voluptuous as vol

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import Unauthorized, UnknownUser
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN


def register_device_service(
    hass: HomeAssistant,
    service: str,
    handler: Callable[[ServiceCall], Awaitable[ServiceResponse]],
    schema: vol.Schema,
    *,
    permission: str = POLICY_READ,
    entity_domains: tuple[str, ...] = ("camera",),
) -> None:
    """Check user permissions before an action reaches the provider."""

    async def checked_handler(call: ServiceCall) -> ServiceResponse:
        if (user_id := call.context.user_id) is not None:
            user = await hass.auth.async_get_user(user_id)
            if user is None:
                raise UnknownUser(context=call.context)
            if not user.is_admin:
                entities = er.async_entries_for_device(
                    er.async_get(hass), call.data[ATTR_DEVICE_ID]
                )
                if not any(
                    entity.platform == DOMAIN
                    and entity.domain in entity_domains
                    and not entity.disabled
                    and user.permissions.check_entity(entity.entity_id, permission)
                    for entity in entities
                ):
                    raise Unauthorized(context=call.context, permission=permission)
        return await handler(call)

    hass.services.async_register(
        DOMAIN,
        service,
        checked_handler,
        schema=schema,
        supports_response=SupportsResponse.ONLY,
    )
