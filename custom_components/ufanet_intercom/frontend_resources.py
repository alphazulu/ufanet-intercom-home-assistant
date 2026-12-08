"""Register packaged Ufanet cards in Home Assistant's Lovelace resources."""

import logging

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


async def async_ensure_lovelace_module(
    hass: HomeAssistant, url: str, *, legacy_urls: tuple[str, ...] = ()
) -> bool:
    """Keep one current Lovelace resource when the collection is writable."""
    base_url = url.partition("?")[0]
    try:
        lovelace = hass.data.get("lovelace")
        resources = getattr(lovelace, "resources", None)
        if resources is None and isinstance(lovelace, dict):
            resources = lovelace.get("resources")
        if resources is None:
            return False

        get_info = getattr(resources, "async_get_info", None)
        if callable(get_info):
            await get_info()
        items = getattr(resources, "async_items", None)
        if not callable(items):
            return False

        paths = {base_url, *legacy_urls}
        matches = [
            item for item in items()
            if str(item.get("url") or "").partition("?")[0] in paths
        ]
        data = {"res_type": "module", "url": url}
        if not matches:
            create = getattr(resources, "async_create_item", None)
            if not callable(create):
                return False
            await create(data)
            return True

        # Prefer an exact current module, then an entry at the canonical path.
        current = next(
            (
                item for item in matches
                if item["url"] == url
                and (item.get("res_type") or item.get("type") or "module") == "module"
            ),
            None,
        )
        if current is None:
            current = next(
                (item for item in matches if item["url"].partition("?")[0] == base_url),
                matches[0],
            )
            update = getattr(resources, "async_update_item", None)
            if not callable(update) or current.get("id") is None:
                return False
            await update(current["id"], data)
    except Exception as err:  # noqa: BLE001 - frontend fallback must stay available
        _LOGGER.warning(
            "Could not register Lovelace module %s; using frontend fallback: %s",
            base_url, type(err).__name__,
        )
        return False

    delete = getattr(resources, "async_delete_item", None)
    if callable(delete):
        for item in matches:
            resource_id = item.get("id")
            if resource_id is None or resource_id == current.get("id"):
                continue
            try:
                await delete(resource_id)
            except Exception as err:  # noqa: BLE001 - the current module is already registered
                _LOGGER.warning(
                    "Could not remove duplicate Lovelace resource %s: %s",
                    base_url, type(err).__name__,
                )
    return True
