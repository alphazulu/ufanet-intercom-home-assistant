"""Tests for private physical-key inventory and live passage parsing."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.ufanet_intercom.api import UfanetConnectionError, UfanetResponseError
from custom_components.ufanet_intercom.key_inventory import UfanetApi


@pytest.fixture
def api() -> UfanetApi:
    return UfanetApi(
        MagicMock(),
        "AB123",
        "secret",
        ufanet_base_url="https://ufanet.test",
        ucams_base_url="https://ucams.test",
    )


@pytest.mark.asyncio
async def test_inventory_keeps_external_id_private_for_android_history_filter(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={
            "data": {
                "keys": [
                    {
                        "id": 3321992,
                        "external_id": "7898795-ACCESS-SECRET",
                        "name": "Папа",
                        "create_date": 1_751_011_416,
                        "devices": ["128549", "7"],
                    }
                ]
            }
        }
    )

    result = await api.async_get_physical_keys()

    api._async_ufanet_json.assert_awaited_once_with(  # type: ignore[attr-defined]
        "POST",
        "/api/v4/key/list/",
    )
    assert result == [
        {
            "key_id": 3321992,
            "external_id": "7898795-ACCESS-SECRET",
            "name": "Папа",
            "created_at": 1_751_011_416,
            "devices": (128549, 7),
        }
    ]
    assert api.physical_key_inventory == tuple(result)


@pytest.mark.asyncio
async def test_live_passage_parser_accepts_numeric_string_key_like_android_gson(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={
            "count": 2,
            "current_page": 0,
            "page_count": 0,
            "page_size": 25,
            "results": [
                {"key": "7898795", "key_name": "Key", "time_passage": 1_700_000_100},
                {"key": 7898796, "key_name": "Key 2", "time_passage": 1_700_000_200},
            ],
        }
    )

    result = await api.async_get_key_passage_history(424242)

    api._async_ufanet_json.assert_awaited_once_with(  # type: ignore[attr-defined]
        "POST",
        "/api/v4/key/skud/424242/key/pass_history/",
        json_body={"page": 0, "page_size": 25},
    )
    assert [item["key_id"] for item in result["results"]] == [7898795, 7898796]


@pytest.mark.asyncio
async def test_live_passage_parser_rejects_non_numeric_string_key(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={
            "count": 1,
            "current_page": 0,
            "page_count": 0,
            "page_size": 25,
            "results": [
                {"key": "not-numeric", "key_name": "Key", "time_passage": 1_700_000_100}
            ],
        }
    )

    with pytest.raises(UfanetResponseError, match="invalid fields"):
        await api.async_get_key_passage_history(424242)


@pytest.mark.asyncio
async def test_inventory_rejects_duplicate_key_ids(api: UfanetApi) -> None:
    row = {
        "id": 10,
        "external_id": "private",
        "name": "Key",
        "create_date": 1_700_000_000,
        "devices": ["7"],
    }
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={"data": {"keys": [row, dict(row)]}}
    )

    with pytest.raises(UfanetResponseError, match="duplicate key ID"):
        await api.async_get_physical_keys()

    assert api.physical_key_inventory == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "row",
    [
        {"id": True, "external_id": "x", "name": "Key", "create_date": 1, "devices": ["7"]},
        {"id": 1, "external_id": None, "name": "Key", "create_date": 1, "devices": ["7"]},
        {"id": 1, "external_id": "", "name": "Key", "create_date": 1, "devices": ["7"]},
        {"id": 1, "external_id": "x", "name": None, "create_date": 1, "devices": ["7"]},
        {"id": 1, "external_id": "x", "name": "Key", "create_date": True, "devices": ["7"]},
        {"id": 1, "external_id": "x", "name": "Key", "create_date": -1, "devices": ["7"]},
        {"id": 1, "external_id": "x", "name": "Key", "create_date": 1, "devices": [False]},
    ],
)
async def test_inventory_rejects_invalid_native_fields(
    api: UfanetApi,
    row: dict,
) -> None:
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={"data": {"keys": [row]}}
    )

    with pytest.raises(UfanetResponseError, match="Physical-key response"):
        await api.async_get_physical_keys()

    assert api.physical_key_inventory == ()


@pytest.mark.asyncio
async def test_failed_inventory_refresh_does_not_retain_previous_metadata(
    api: UfanetApi,
) -> None:
    api._physical_key_inventory = (  # noqa: SLF001
        {
            "key_id": 99,
            "external_id": "private-old-external",
            "name": "Old private name",
            "created_at": 1_700_000_000,
            "devices": (7,),
        },
    )
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        side_effect=UfanetConnectionError("offline")
    )

    with pytest.raises(UfanetConnectionError):
        await api.async_get_physical_keys()

    assert api.physical_key_inventory == ()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "no key list"),
        ({"data": {"keys": [None]}}, "invalid item"),
        ({"data": {"keys": [{"id": 7, "name": "Fixture", "external_id": "1", "create_date": 0, "devices": [0]}]}}, "invalid device"),
    ],
)
async def test_key_inventory_rejects_malformed_results(api, payload, message):
    api._async_ufanet_json = AsyncMock(return_value=payload)
    with pytest.raises(UfanetResponseError, match=message):
        await api.async_get_physical_keys()
    assert api.physical_key_inventory == ()


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "Unexpected"),
        ({"count": True}, "invalid pagination"),
        ({"count": -1}, "invalid pagination"),
        ({"count": "1"}, "invalid pagination"),
        ({"count": 0, "current_page": 0, "page_count": 0, "page_size": 0}, "no results"),
        ({"count": 1, "current_page": 0, "page_count": 1, "page_size": 1, "results": [None]}, "invalid item"),
    ],
)
async def test_key_passage_history_rejects_invalid_report(api, payload, message):
    api._async_ufanet_json = AsyncMock(return_value=payload)
    with pytest.raises(UfanetResponseError, match=message):
        await api.async_get_key_passage_history(7)


@pytest.mark.parametrize(("key", "time_passage"), [(True, 1), (None, 1), (7, False), (7, 0), (7, 10**20), (7, "1")])
async def test_key_passage_history_rejects_invalid_key_and_timestamp(api, key, time_passage):
    api._async_ufanet_json = AsyncMock(return_value={
        "count": 1, "current_page": 0, "page_count": 1, "page_size": 1,
        "results": [{"key": key, "key_name": "Fixture", "time_passage": time_passage}],
    })
    with pytest.raises(UfanetResponseError, match="invalid fields"):
        await api.async_get_key_passage_history(7)


async def test_key_passage_history_retains_integer_key(api):
    api._async_ufanet_json = AsyncMock(return_value={
        "count": 1, "current_page": 0, "page_count": 1, "page_size": 1,
        "results": [{"key": 7, "key_name": "Fixture", "time_passage": 1}],
    })
    result = await api.async_get_key_passage_history(7)
    assert result["results"][0]["key_id"] == 7


@pytest.mark.parametrize("device", [None, "not a device"])
async def test_key_inventory_invalid_device_reference_is_a_provider_schema_error(api, device):
    api._async_ufanet_json = AsyncMock(return_value={
        "data": {"keys": [{
            "id": 7, "name": "Fixture", "external_id": "1", "create_date": 0, "devices": [device],
        }]}
    })
    with pytest.raises(UfanetResponseError, match="invalid device reference"):
        await api.async_get_physical_keys()


async def test_key_passage_rejects_numeric_looking_non_decimal_character(api):
    api._async_ufanet_json = AsyncMock(return_value={
        "count": 1, "current_page": 0, "page_count": 1, "page_size": 1,
        "results": [{"key": "²", "key_name": "Fixture", "time_passage": 1}],
    })
    with pytest.raises(UfanetResponseError, match="invalid fields"):
        await api.async_get_key_passage_history(7)
