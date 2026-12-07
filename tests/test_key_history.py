"""Tests for privacy-safe per-key physical-key passage history."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.api import UfanetConnectionError
from custom_components.ufanet_intercom.const import DOMAIN
from custom_components.ufanet_intercom.key_history import (
    SERVICE_GET_PHYSICAL_KEY_PASSAGES,
    _async_fetch_filtered_passages,
    _parse_passage_response,
    async_setup_key_history,
)
from custom_components.ufanet_intercom.key_management import physical_key_ref

SKUD_ID = 424242
KEY_ID = 41
EXTERNAL_ID = "7898795"


def _install_runtime(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Physical key history",
        data={"username": "ACCOUNT"},
        unique_id="physical-key-history",
    )
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, str(SKUD_ID))},
        name="Door",
    )

    api = MagicMock()
    api._async_ufanet_json = AsyncMock()
    api.physical_key_inventory = (
        {
            "key_id": KEY_ID,
            "external_id": EXTERNAL_ID,
            "name": "Visible key name",
            "created_at": 1_700_000_000,
            "devices": (SKUD_ID,),
        },
    )
    coordinator = SimpleNamespace(
        data={SKUD_ID: {"key_count": 1, "history_healthy": False}},
        last_update_success=True,
        async_request_refresh=AsyncMock(),
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "api": api,
        "entry": entry,
        "coordinator": SimpleNamespace(
            data={SKUD_ID: {"id": SKUD_ID, "cctv_number": "CAM"}}
        ),
        "key_passage_coordinator": coordinator,
        "options": {},
    }

    async_setup_key_history(hass)
    return entry, device, api, coordinator


def test_filtered_passage_parser_accepts_live_string_key_and_hides_raw_fields() -> None:
    payload = {
        "count": "1",
        "current_page": "0",
        "page_count": "0",
        "page_size": "25",
        "results": [
            {
                "key": EXTERNAL_ID,
                "key_name": "PRIVATE-PASSAGE-NAME",
                "time_passage": "1700000100",
                "future_field": {"secret": "ignored"},
            }
        ],
    }

    result = _parse_passage_response(
        payload,
        expected_external_id=EXTERNAL_ID,
        requested_page=0,
    )

    assert result == {
        "page": 0,
        "page_size": 25,
        "total": 1,
        "has_more": False,
        "passages": [{"occurred_at": "2023-11-14T22:15:00+00:00"}],
    }
    serialized = json.dumps(result)
    assert "PRIVATE-PASSAGE-NAME" not in serialized
    assert "future_field" not in serialized
    assert EXTERNAL_ID not in serialized


def test_filtered_passage_parser_accepts_int_equivalent_of_external_id() -> None:
    result = _parse_passage_response(
        {
            "count": 1,
            "current_page": 0,
            "page_count": 0,
            "page_size": 25,
            "results": [
                {
                    "key": int(EXTERNAL_ID),
                    "key_name": "ignored",
                    "time_passage": 1_700_000_100,
                }
            ],
        },
        expected_external_id=EXTERNAL_ID,
        requested_page=0,
    )
    assert len(result["passages"]) == 1


def test_filtered_passage_parser_rejects_result_for_another_key() -> None:
    with pytest.raises(ValueError, match="filter was not respected"):
        _parse_passage_response(
            {
                "count": 1,
                "current_page": 0,
                "page_count": 0,
                "page_size": 25,
                "results": [
                    {
                        "key": "7898796",
                        "key_name": "Wrong key",
                        "time_passage": 1_700_000_100,
                    }
                ],
            },
            expected_external_id=EXTERNAL_ID,
            requested_page=0,
        )


@pytest.mark.asyncio
async def test_service_resolves_opaque_ref_and_uses_android_external_id_filter(hass) -> None:
    entry, device, api, coordinator = _install_runtime(hass)
    key_ref = physical_key_ref(entry.entry_id, SKUD_ID, KEY_ID)
    api._async_ufanet_json.return_value = {
        "count": 1,
        "current_page": 0,
        "page_count": 0,
        "page_size": 25,
        "results": [
            {
                "key": EXTERNAL_ID,
                "key_name": "PRIVATE-PASSAGE-NAME",
                "time_passage": 1_700_000_100,
            }
        ],
    }

    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_PHYSICAL_KEY_PASSAGES,
        {
            "device_id": device.id,
            "key_ref": key_ref,
            "page": 0,
        },
        blocking=True,
        return_response=True,
    )

    coordinator.async_request_refresh.assert_awaited_once()
    api._async_ufanet_json.assert_awaited_once_with(
        "POST",
        f"/api/v4/key/skud/{SKUD_ID}/key/pass_history/",
        json_body={
            "page": 0,
            "page_size": 25,
            "filters": {"key": EXTERNAL_ID},
        },
    )
    assert result["device_id"] == device.id
    assert result["key_ref"] == key_ref
    assert result["name"] == "Visible key name"
    assert result["passages"] == [
        {"occurred_at": "2023-11-14T22:15:00+00:00"}
    ]
    serialized = json.dumps(result)
    assert "PRIVATE-PASSAGE-NAME" not in serialized
    assert EXTERNAL_ID not in serialized
    assert '"key_id"' not in serialized
    assert '"external_id"' not in serialized


@pytest.mark.asyncio
async def test_service_fails_closed_if_provider_filter_returns_another_key(hass) -> None:
    entry, device, api, _coordinator = _install_runtime(hass)
    key_ref = physical_key_ref(entry.entry_id, SKUD_ID, KEY_ID)
    api._async_ufanet_json.return_value = {
        "count": 1,
        "current_page": 0,
        "page_count": 0,
        "page_size": 25,
        "results": [
            {
                "key": "7898796",
                "key_name": "Another key",
                "time_passage": 1_700_000_100,
            }
        ],
    }

    with pytest.raises(HomeAssistantError, match="unexpected schema"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_GET_PHYSICAL_KEY_PASSAGES,
            {
                "device_id": device.id,
                "key_ref": key_ref,
                "page": 0,
            },
            blocking=True,
            return_response=True,
        )


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "unexpected response envelope"),
        ({"results": None}, "no results list"),
        ({"results": [None]}, "invalid passage item"),
        ({"results": [{"key": True}]}, "filter was not respected"),
        ({"results": [{"key": []}]}, "filter was not respected"),
        ({"results": [{"key": "other"}]}, "filter was not respected"),
        ({"results": [{"key": "fixture", "time_passage": False}]}, "invalid timestamp"),
        ({"results": [{"key": "fixture", "time_passage": "invalid"}]}, "invalid timestamp"),
        ({"results": [{"key": "fixture", "time_passage": 0}]}, "invalid timestamp"),
        ({"results": [{"key": "fixture", "time_passage": 10**20}]}, "invalid timestamp"),
    ],
)
def test_malformed_filtered_history_cannot_be_published(payload, message):
    with pytest.raises(ValueError, match=message):
        _parse_passage_response(payload, expected_external_id="fixture", requested_page=0)


def test_filtered_history_uses_requested_page_when_provider_omits_pagination():
    data = _parse_passage_response(
        {"results": [{"key": "fixture", "time_passage": " 1000 "}], "page_size": 0, "count": -1},
        expected_external_id="fixture", requested_page=4, page_size=1,
    )
    assert data == {
        "page": 4, "page_size": 1, "total": None, "has_more": True,
        "passages": [{"occurred_at": "1970-01-01T00:16:40+00:00"}],
    }


async def test_filtered_fetch_requires_private_reference():
    api = MagicMock(_async_ufanet_json=AsyncMock())
    with pytest.raises(ValueError, match="no private external identifier"):
        await _async_fetch_filtered_passages(api, skud_id=7, external_id="", page=0)
    api._async_ufanet_json.assert_not_awaited()


@pytest.mark.parametrize("case", ["missing", "ambiguous", "offline"])
async def test_history_ref_and_provider_failures_are_reported_without_private_fields(hass, case):
    entry, device, api, _coordinator = _install_runtime(hass)
    ref = physical_key_ref(entry.entry_id, SKUD_ID, KEY_ID)
    if case == "missing":
        ref = "0" * 24
        error, message = ServiceValidationError, "no longer present"
    elif case == "ambiguous":
        api.physical_key_inventory *= 2
        error, message = ServiceValidationError, "reference is invalid"
    else:
        api._async_ufanet_json.side_effect = UfanetConnectionError("private fixture response")
        error, message = HomeAssistantError, "passage request failed"
    with pytest.raises(error, match=message) as result:
        await hass.services.async_call(
            DOMAIN, SERVICE_GET_PHYSICAL_KEY_PASSAGES, {"device_id": device.id, "key_ref": ref},
            blocking=True, return_response=True,
        )
    assert "private fixture response" not in str(result.value)
    assert api._async_ufanet_json.await_count == int(case == "offline")


def test_filtered_history_ignores_non_decimal_numeric_characters():
    result = _parse_passage_response(
        {"results": [], "page_size": "²", "count": -1},
        expected_external_id="fixture", requested_page=3,
    )
    assert result["total"] is None
    assert result["page"] == 3


@pytest.mark.parametrize(("total", "has_more"), [(47, False), (None, True)])
def test_passage_pagination_uses_total_before_page_count(total, has_more):
    result = _parse_passage_response(
        {"results": [], "count": total, "current_page": 1, "page_count": 2, "page_size": 25},
        expected_external_id=None, requested_page=1,
    )
    assert result["has_more"] is has_more


@pytest.mark.parametrize("with_key_filter", [False, True])
async def test_history_can_be_read_without_recording_capability(hass, with_key_filter):
    entry, device, api, coordinator = _install_runtime(hass)
    coordinator.capability_known = True
    coordinator.supports_skud = lambda _: False
    other_device_key = {
        **api.physical_key_inventory[0],
        "external_id": "7898796",
        "devices": (SKUD_ID + 1,),
        "name": "Other intercom key",
    }
    api.async_get_physical_keys = AsyncMock(
        return_value=[*api.physical_key_inventory, other_device_key]
    )
    matching = {"key": int(EXTERNAL_ID), "key_name": "Provider text", "time_passage": 1_700_000_100}
    other = {"key": "7898796", "key_name": "Other intercom text", "time_passage": 1_700_000_200}
    api._async_ufanet_json.return_value = {
        "count": 51, "current_page": 1, "page_count": 2, "page_size": 25,
        "results": [matching] if with_key_filter else [matching, other],
    }
    request = {"device_id": device.id, "page": 1}
    expected_body = {"page": 1, "page_size": 25}
    if with_key_filter:
        request["key_ref"] = physical_key_ref(entry.entry_id, SKUD_ID, KEY_ID)
        expected_body["filters"] = {"key": EXTERNAL_ID}

    result = await hass.services.async_call(
        DOMAIN, SERVICE_GET_PHYSICAL_KEY_PASSAGES, request,
        blocking=True, return_response=True,
    )

    assert result["key_ref"] == request.get("key_ref")
    assert result["has_more"]
    expected_passage = {"occurred_at": "2023-11-14T22:15:00+00:00"}
    if not with_key_filter:
        expected_passage["name"] = "Visible key name"
    assert result["passages"] == [expected_passage]
    api.async_get_physical_keys.assert_awaited_once()
    api._async_ufanet_json.assert_awaited_once_with(
        "POST", f"/api/v4/key/skud/{SKUD_ID}/key/pass_history/", json_body=expected_body,
    )
