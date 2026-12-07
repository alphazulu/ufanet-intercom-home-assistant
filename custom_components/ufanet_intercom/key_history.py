"""Privacy-safe physical-key passage history service."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import voluptuous as vol

from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .api import UfanetApiError
from .service_permissions import register_device_service

from .const import DOMAIN

SERVICE_GET_PHYSICAL_KEY_PASSAGES = "get_physical_key_passages"
KEY_HISTORY_PAGE_SIZE = 25
MAX_KEY_HISTORY_PAGE = 1000
KEY_REF_PATTERN = r"^[0-9a-f]{24}$"

GET_PHYSICAL_KEY_PASSAGES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_DEVICE_ID): cv.string,
        vol.Optional("key_ref"): vol.All(cv.string, vol.Match(KEY_REF_PATTERN)),
        vol.Optional("page", default=0): vol.All(
            vol.Coerce(int),
            vol.Range(min=0, max=MAX_KEY_HISTORY_PAGE),
        ),
    }
)


def _coerce_nonnegative_int(value: Any) -> int | None:
    """Return a non-negative integer without accepting booleans."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdecimal():
        return int(value.strip())
    return None


def _coerce_positive_timestamp(value: Any) -> int | None:
    """Return a provider Unix timestamp in seconds when safely parseable."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and value.strip().isdecimal():
        parsed = int(value.strip())
    else:
        return None
    if parsed <= 0 or parsed > 253_402_300_799:
        return None
    return parsed


def _same_external_key(value: Any, expected_external_id: str) -> bool:
    """Compare a live passage ``key`` with the selected private external ID.

    The live server currently emits ``key`` as a JSON string, while the Android
    DTO declares an integer and Gson coerces numeric strings. Compare exact text
    first and then canonical decimal form for the same compatibility behavior.
    """
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (str, int)):
        observed = str(value).strip()
    else:
        return False

    expected = expected_external_id.strip()
    if observed == expected:
        return True
    if observed.isdecimal() and expected.isdecimal():
        return int(observed) == int(expected)
    return False


def _parse_passage_response(
    payload: Any,
    *,
    expected_external_id: str | None,
    requested_page: int,
    page_size: int = KEY_HISTORY_PAGE_SIZE,
    assigned_names: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Normalize a page and expose names only from the current key inventory."""
    if not isinstance(payload, dict):
        raise ValueError("unexpected response envelope")

    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise ValueError("response has no results list")

    passages: list[dict[str, str]] = []
    for item in raw_results:
        if not isinstance(item, dict):
            raise ValueError("response contains an invalid passage item")

        observed_key = item.get("key")
        if expected_external_id is not None:
            if not _same_external_key(observed_key, expected_external_id):
                raise ValueError("provider key filter was not respected")
            passage = {}
        else:
            name = next(
                (name for key, name in (assigned_names or {}).items() if _same_external_key(observed_key, key)),
                None,
            )
            if name is None:
                continue
            passage = {"name": name}

        timestamp = _coerce_positive_timestamp(item.get("time_passage"))
        if timestamp is None:
            raise ValueError("passage contains an invalid timestamp")

        passage["occurred_at"] = datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()
        passages.append(passage)

    current_page = _coerce_nonnegative_int(payload.get("current_page"))
    if current_page is None:
        current_page = int(requested_page)

    returned_page_size = _coerce_nonnegative_int(payload.get("page_size"))
    if returned_page_size is None or returned_page_size < 1:
        returned_page_size = int(page_size)

    total = _coerce_nonnegative_int(payload.get("count"))
    page_count = _coerce_nonnegative_int(payload.get("page_count"))
    if total is not None:
        # Live page_count includes the first (zero-indexed) page.
        has_more = (current_page + 1) * returned_page_size < total
    elif page_count is not None:
        has_more = current_page < page_count
    else:
        has_more = len(raw_results) >= int(page_size)

    return {
        "page": current_page,
        "page_size": returned_page_size,
        "total": total,
        "has_more": bool(has_more),
        "passages": passages,
    }


async def _async_fetch_filtered_passages(
    api: Any,
    *,
    skud_id: int,
    external_id: str,
    page: int,
) -> dict[str, Any]:
    """Fetch one page using the Android-observed ``external_id`` filter."""
    if not isinstance(external_id, str) or not external_id:
        raise ValueError("physical key has no private external identifier")

    payload = await api._async_ufanet_json(  # noqa: SLF001 - package-internal transport
        "POST",
        f"/api/v4/key/skud/{int(skud_id)}/key/pass_history/",
        json_body={
            "page": int(page),
            "page_size": KEY_HISTORY_PAGE_SIZE,
            "filters": {"key": external_id},
        },
    )
    return _parse_passage_response(
        payload,
        expected_external_id=external_id,
        requested_page=int(page),
    )


async def _async_fetch_intercom_passages(
    api: Any, *, skud_id: int, assigned_names: dict[str, str], page: int
) -> dict[str, Any]:
    """Fetch one unfiltered Android-style page for keys assigned to this intercom."""
    payload = await api._async_ufanet_json(  # noqa: SLF001 - package-internal transport
        "POST",
        f"/api/v4/key/skud/{skud_id}/key/pass_history/",
        json_body={"page": page, "page_size": KEY_HISTORY_PAGE_SIZE},
    )
    return _parse_passage_response(
        payload,
        expected_external_id=None,
        requested_page=page,
        assigned_names=assigned_names,
    )


def async_setup_key_history(hass: HomeAssistant) -> None:
    """Register the read-only history response service."""
    # Import locally because key_management calls this function after its own
    # helpers are defined. This preserves a single key_ref implementation.
    from .key_management import (  # noqa: PLC0415
        _async_fresh_key_inventory,
        resolve_physical_key,
    )

    async def async_get_physical_key_passages(
        call: ServiceCall,
    ) -> ServiceResponse:
        requested_ref = call.data.get("key_ref")
        requested_page = int(call.data["page"])

        _runtime, entry, skud_id, api, _coordinator, inventory, _recording_supported = (
            await _async_fresh_key_inventory(hass, call.data[ATTR_DEVICE_ID])
        )
        name = None
        try:
            if requested_ref is None:
                assigned_names = {
                    item["external_id"]: item["name"]
                    for item in inventory
                    if skud_id in item["devices"]
                }
                normalized = await _async_fetch_intercom_passages(
                    api, skud_id=skud_id, assigned_names=assigned_names, page=requested_page
                )
            else:
                try:
                    target = resolve_physical_key(entry.entry_id, skud_id, inventory, requested_ref)
                except (KeyError, TypeError, ValueError) as err:
                    raise ServiceValidationError("Physical-key reference is invalid") from err
                if target is None:
                    raise ServiceValidationError(
                        "Physical key is no longer present for the selected intercom; refresh the key list"
                    )
                name = target["name"]
                normalized = await _async_fetch_filtered_passages(
                    api, skud_id=skud_id, external_id=target["external_id"], page=requested_page
                )
        except UfanetApiError as err:
            raise HomeAssistantError("Ufanet physical-key passage request failed") from err
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as err:
            raise HomeAssistantError(
                "Ufanet physical-key passage response has an unexpected schema"
            ) from err

        return {
            "device_id": call.data[ATTR_DEVICE_ID],
            "key_ref": requested_ref,
            "name": name,
            **normalized,
        }

    if not hass.services.has_service(DOMAIN, SERVICE_GET_PHYSICAL_KEY_PASSAGES):
        register_device_service(
            hass, SERVICE_GET_PHYSICAL_KEY_PASSAGES, async_get_physical_key_passages,
            GET_PHYSICAL_KEY_PASSAGES_SCHEMA, entity_domains=("sensor", "event"),
        )
