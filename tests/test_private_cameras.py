"""Tests for account-wide UCAMS private camera inventory support."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.ufanet_intercom.api import (
    UfanetApi,
    UfanetApiError,
    UfanetAuthError,
    UfanetResponseError,
)
from custom_components.ufanet_intercom.private_cameras import (
    PRIVATE_CAMERA_FIELDS,
    PRIVATE_CAMERA_PAGE_SIZE,
    UfanetPrivateCameraCoordinator,
    async_get_private_cameras,
    parse_private_camera_page,
)


def _page(results: list[dict], next_page: int | None = None) -> dict:
    return {
        "results": results,
        "page": {
            "current": 1,
            "next": next_page,
            "previous": None,
        },
    }


def test_private_camera_page_drops_tokens_domains_and_unknown_fields() -> None:
    cameras, next_page = parse_private_camera_page(
        _page(
            [
                {
                    "number": "CAM-1",
                    "title": "Parking",
                    "address": "Private address",
                    "timezone": "Asia/Vladivostok",
                    "streams_count": 1,
                    "analytics": ["motion_alarm", "motion_alarm"],
                    "tariff": {"name": "Archive", "dvr_hours": 120},
                    "permission": 10,
                    "is_fav": False,
                    "is_public": False,
                    "token_l": "SECRET-LIVE",
                    "token_r": "SECRET-ARCHIVE",
                    "server": {"domain": "private.invalid"},
                    "unexpected_private_field": "do not retain",
                }
            ]
        )
    )

    assert next_page is None
    assert cameras == [
        {
            "number": "CAM-1",
            "title": "Parking",
            "address": "Private address",
            "timezone": "Asia/Vladivostok",
            "streams_count": 1,
            "analytics": ("motion_alarm",),
            "dvr_hours": 120,
            "permission": 10,
            "is_fav": False,
            "is_public": False,
        }
    ]
    assert "token_l" not in cameras[0]
    assert "token_r" not in cameras[0]
    assert "server" not in cameras[0]


@pytest.mark.asyncio
async def test_private_camera_inventory_uses_official_pagination_and_deduplicates() -> None:
    api = AsyncMock()
    api._async_ucams_json.side_effect = [
        _page(
            [
                {
                    "number": "CAM-A",
                    "title": "A",
                    "analytics": ["motion_alarm"],
                    "streams_count": 1,
                    "tariff": {"dvr_hours": 120},
                    "permission": 10,
                }
            ],
            next_page=2,
        ),
        _page(
            [
                {
                    "number": "CAM-A",
                    "title": "A refreshed",
                    "analytics": ["motion_alarm"],
                    "streams_count": 1,
                    "tariff": {"dvr_hours": 120},
                    "permission": 10,
                },
                {
                    "number": "CAM-B",
                    "title": "B",
                    "analytics": [],
                    "streams_count": 1,
                    "tariff": {"dvr_hours": 0},
                    "permission": 30,
                },
            ]
        ),
    ]

    cameras = await async_get_private_cameras(api)

    assert [camera["number"] for camera in cameras] == ["CAM-A", "CAM-B"]
    assert cameras[0]["title"] == "A refreshed"
    assert cameras[0]["permission"] == 10
    assert api._async_ucams_json.await_count == 2
    api._async_ucams_json.assert_any_await(
        "POST",
        "/api/v0/cameras/my/",
        json_body={
            "page": 1,
            "order_by": "addr_asc",
            "page_size": PRIVATE_CAMERA_PAGE_SIZE,
            "fields": list(PRIVATE_CAMERA_FIELDS),
        },
    )
    api._async_ucams_json.assert_any_await(
        "POST",
        "/api/v0/cameras/my/",
        json_body={
            "page": 2,
            "order_by": "addr_asc",
            "page_size": PRIVATE_CAMERA_PAGE_SIZE,
            "fields": list(PRIVATE_CAMERA_FIELDS),
        },
    )


@pytest.mark.asyncio
async def test_private_camera_inventory_rejects_pagination_loop() -> None:
    api = AsyncMock()
    api._async_ucams_json.return_value = _page([], next_page=1)

    with pytest.raises(UfanetResponseError, match="pagination loop"):
        await async_get_private_cameras(api)


def test_private_camera_page_rejects_invalid_analytics_shape() -> None:
    with pytest.raises(UfanetResponseError, match="analytics"):
        parse_private_camera_page(
            _page(
                [
                    {
                        "number": "CAM-A",
                        "analytics": {"motion_alarm": True},
                    }
                ]
            )
        )


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "response"),
        ({"results": [], "page": []}, "pagination"),
        (_page([None]), "item"),
        (_page([{"number": True}]), "number"),
        (_page([{"number": "  "}]), "number"),
        (_page([], next_page=True), "next page"),
    ],
)
def test_private_camera_page_rejects_malformed_provider_data(payload, message) -> None:
    with pytest.raises(UfanetResponseError, match=message):
        parse_private_camera_page(payload)


@pytest.mark.asyncio
async def test_private_camera_inventory_rejects_page_limit() -> None:
    api = AsyncMock()
    api._async_ucams_json.side_effect = [
        _page([], next_page=2),
        _page([], next_page=3),
    ]
    with pytest.raises(UfanetResponseError, match="pagination limit"):
        await async_get_private_cameras(api, max_pages=2)


@pytest.mark.asyncio
async def test_private_camera_coordinator_translates_errors_and_summarizes(hass) -> None:
    api = MagicMock()
    coordinator = UfanetPrivateCameraCoordinator(hass, api, scan_interval_seconds=30)
    cameras = [
        {
            "number": "A",
            "analytics": ("motion_alarm",),
            "dvr_hours": 120,
            "permission": 10,
        },
        {
            "number": "B",
            "analytics": (),
            "dvr_hours": 0,
            "permission": 30,
        },
    ]
    with patch(
        "custom_components.ufanet_intercom.private_cameras.async_get_private_cameras",
        AsyncMock(return_value=cameras),
    ):
        assert await coordinator._async_update_data() == {"A": cameras[0], "B": cameras[1]}

    coordinator.data = {"A": cameras[0], "B": cameras[1]}
    assert coordinator.diagnostic_summary({"A"}) == {
        "camera_count": 2,
        "intercom_camera_count": 1,
        "standalone_camera_count": 1,
        "archive_camera_count": 1,
        "analytics_camera_count": 1,
        "motion_alarm_camera_count": 1,
    }

    with patch(
        "custom_components.ufanet_intercom.private_cameras.async_get_private_cameras",
        AsyncMock(side_effect=UfanetAuthError("expired")),
    ):
        with pytest.raises(ConfigEntryAuthFailed):
            await coordinator._async_update_data()
    with patch(
        "custom_components.ufanet_intercom.private_cameras.async_get_private_cameras",
        AsyncMock(side_effect=UfanetApiError("offline")),
    ):
        with pytest.raises(UpdateFailed, match="inventory update failed"):
            await coordinator._async_update_data()


def test_private_camera_inventory_preserves_missing_analytics_and_numeric_metadata():
    parsed, _next = parse_private_camera_page({
        "page": {"next": None}, "results": [
            {"number": "fixture", "streams_count": 1, "permission": 10, "tariff": {"dvr_hours": 24}},
            {"number": "bad-metadata", "streams_count": -1, "permission": True, "tariff": {"dvr_hours": "24"}},
        ],
    })
    assert parsed[0]["analytics"] == ()
    assert parsed[0]["streams_count"] == 1
    assert parsed[0]["permission"] == 10
    assert parsed[0]["dvr_hours"] == 24
    assert parsed[1]["streams_count"] is None
    assert parsed[1]["permission"] is None
    assert parsed[1]["dvr_hours"] is None


@pytest.mark.parametrize("status", [401, 403, 503])
async def test_private_camera_exchange_failure_does_not_trigger_account_reauth(
    hass, status
):
    session = MagicMock()
    contracts = MagicMock(status=200)
    contracts.text = AsyncMock(return_value='[{"isp_org":{"cams_server":{"url":"https://ucams.ufanet.ru"}}}]')
    unavailable = MagicMock(status=status)
    unavailable.text = AsyncMock(return_value='{"detail":"media unavailable"}')
    session.request = AsyncMock(side_effect=[contracts, unavailable])
    api = UfanetApi(session, "fixture", "fixture")
    api._access_token = "fresh-ufanet-fixture"
    api._refresh_token = "refresh-fixture"
    coordinator = UfanetPrivateCameraCoordinator(hass, api)
    for _ in range(2):
        with pytest.raises(UpdateFailed, match="inventory update failed"):
            await coordinator._async_update_data()
    assert session.request.await_count == 2
    assert session.request.await_args.args[1] == "https://ucams.ufanet.ru/api/v0/auth/"
    assert api.access_token == "fresh-ufanet-fixture"
    assert api._refresh_token == "refresh-fixture"


async def test_private_camera_discovery_still_reauths_when_ufanet_login_fails(hass):
    session = MagicMock()
    session.request = AsyncMock()
    session.request.return_value = MagicMock(status=401)
    session.request.return_value.text = AsyncMock(return_value='{"detail":"invalid login"}')
    api = UfanetApi(session, "fixture", "fixture")
    coordinator = UfanetPrivateCameraCoordinator(hass, api)
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()
    assert session.request.await_count == 1
    assert session.request.await_args.args[1].endswith("/api/v1/auth/auth_by_contract/")
