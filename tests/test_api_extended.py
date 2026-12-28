"""Extended regression tests for Ufanet/UCAMS auth and media handling."""

from __future__ import annotations

import asyncio
import base64
import json
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp import ClientError
import pytest

from custom_components.ufanet_intercom.api import (
    CALL_PREVIEW_MAX_BYTES,
    UcamsAuthError,
    UfanetApi,
    UfanetAuthError,
    UfanetCallPreviewError,
    UfanetConnectionError,
    UfanetResponseError,
    _response_message,
    _ucams_origin_from_contracts,
    normalize_call_preview_url,
)


def _jwt(exp: int) -> str:
    encoded = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"x.{encoded}.x"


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
async def test_refresh_returns_early_for_valid_access(api: UfanetApi) -> None:
    api._access_token = _jwt(4_000_000_000)  # noqa: SLF001
    api._request_json = AsyncMock()  # type: ignore[method-assign]
    await api._async_refresh_ufanet()  # noqa: SLF001
    api._request_json.assert_not_awaited()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_refresh_without_refresh_token_falls_back_to_login(api: UfanetApi) -> None:
    api._access_token = None  # noqa: SLF001
    api._refresh_token = None  # noqa: SLF001
    api._async_login_unlocked = AsyncMock()  # type: ignore[method-assign]
    await api._async_refresh_ufanet()  # noqa: SLF001
    api._async_login_unlocked.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_refresh_failure_falls_back_to_login(api: UfanetApi) -> None:
    api._access_token = None  # noqa: SLF001
    api._refresh_token = "refresh"  # noqa: SLF001
    api._request_json = AsyncMock(side_effect=UfanetAuthError("expired"))  # type: ignore[method-assign]
    api._async_login_unlocked = AsyncMock()  # type: ignore[method-assign]
    await api._async_refresh_ufanet()  # noqa: SLF001
    api._async_login_unlocked.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_ufanet_request_retries_once_after_auth_failure(api: UfanetApi) -> None:
    api._access_token = "old"  # noqa: SLF001
    api._ensure_ufanet_access = AsyncMock()  # type: ignore[method-assign]
    api._async_refresh_ufanet = AsyncMock()  # type: ignore[method-assign]
    api._request_json = AsyncMock(side_effect=[UfanetAuthError("expired"), {"ok": True}])  # type: ignore[method-assign]

    result = await api._async_ufanet_json("GET", "/resource")  # noqa: SLF001

    assert result == {"ok": True}
    assert api._access_token is None  # noqa: SLF001
    api._async_refresh_ufanet.assert_awaited_once()  # type: ignore[attr-defined]
    assert api._request_json.await_count == 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_ufanet_request_propagates_second_auth_failure(api: UfanetApi) -> None:
    api._ensure_ufanet_access = AsyncMock()  # type: ignore[method-assign]
    api._async_refresh_ufanet = AsyncMock()  # type: ignore[method-assign]
    api._request_json = AsyncMock(side_effect=UfanetAuthError("expired"))  # type: ignore[method-assign]
    with pytest.raises(UfanetAuthError):
        await api._async_ufanet_json("GET", "/resource")  # noqa: SLF001
    assert api._request_json.await_count == 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_door_request_is_not_replayed_after_auth_failure(api: UfanetApi) -> None:
    api._ensure_ufanet_access = AsyncMock()
    api._request_json = AsyncMock(side_effect=UfanetAuthError("expired"))
    with pytest.raises(UfanetAuthError):
        await api.async_open_door(123)
    api._request_json.assert_awaited_once()


@pytest.mark.asyncio
async def test_call_media_requires_object(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(return_value=[])  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError, match="CCTV history"):
        await api.async_get_call_media("uuid")


@pytest.mark.asyncio
async def test_register_fcm_device_uses_confirmed_contract(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(return_value={})  # type: ignore[method-assign]

    await api.async_register_fcm_device(
        token="fcm-token",
        device_id="Home Assistant_uuid",
        title="Home Assistant",
        application="example.android.app",
    )

    api._async_ufanet_json.assert_awaited_once_with(  # type: ignore[attr-defined]
        "POST",
        "/api/v0/fcm/",
        json_body={
            "token": "fcm-token",
            "device_id": "Home Assistant_uuid",
            "title": "Home Assistant",
            "application": "example.android.app",
            "os": 0,
            "token_type": 0,
        },
        retry_auth=False,
    )


@pytest.mark.asyncio
async def test_authorized_fcm_devices_use_confirmed_contract_and_minimize_fields(
    api: UfanetApi,
) -> None:
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={
            "data": {
                "device_list": [
                    {
                        "device_id": "device-one",
                        "title": "Phone",
                        "last_update": "2026-09-03T01:00:00Z",
                        "is_call_access": True,
                        "os": 0,
                        "os_display": "Android",
                        "private_extra": "must-not-leak",
                    }
                ]
            }
        }
    )
    result = await api.async_get_authorized_fcm_devices()
    api._async_ufanet_json.assert_awaited_once_with(  # type: ignore[attr-defined]
        "POST",
        "/api/v4/fcm_device/authorized_devices/",
    )
    assert result == [{
        "device_id": "device-one",
        "title": "Phone",
        "last_update": "2026-09-03T01:00:00Z",
        "is_call_access": True,
        "os": 0,
        "os_display": "Android",
    }]
    assert "must-not-leak" not in str(result)


@pytest.mark.asyncio
async def test_authorized_fcm_devices_reject_duplicate_ids(api: UfanetApi) -> None:
    row = {
        "device_id": "duplicate",
        "title": None,
        "last_update": "2026-09-03T01:00:00Z",
        "is_call_access": True,
    }
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={"data": {"device_list": [row, dict(row)]}}
    )
    with pytest.raises(UfanetResponseError, match="duplicate"):
        await api.async_get_authorized_fcm_devices()


@pytest.mark.asyncio
async def test_logout_fcm_device_uses_live_confirmed_contract(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(return_value={"status": "ok"})  # type: ignore[method-assign]
    await api.async_logout_fcm_device(device_id="private-device")
    api._async_ufanet_json.assert_awaited_once_with(  # type: ignore[attr-defined]
        "POST",
        "/api/v4/fcm_device/logout_device/",
        json_body={"device_id": "private-device"},
        retry_auth=False,
    )


@pytest.mark.asyncio
async def test_unregister_fcm_device_uses_confirmed_contract(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(return_value={})  # type: ignore[method-assign]

    await api.async_unregister_fcm_device(device_id="Home Assistant_uuid")

    api._async_ufanet_json.assert_awaited_once_with(  # type: ignore[attr-defined]
        "DELETE",
        "/api/v0/fcm/",
        json_body={"device_id": "Home Assistant_uuid"},
        retry_auth=False,
    )


@pytest.mark.asyncio
async def test_temporary_guest_list_contract(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(return_value={"result": [{"token": "one"}, None]})  # type: ignore[method-assign]
    assert await api.async_get_temporary_guest_links() == [{"token": "one"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [[], {"result": "not-a-list"}])
async def test_temporary_guest_list_rejects_bad_shapes(api: UfanetApi, payload: object) -> None:
    api._async_ufanet_json = AsyncMock(return_value=payload)  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError, match="guest-link"):
        await api.async_get_temporary_guest_links()


@pytest.mark.asyncio
async def test_shared_access_users_requires_data_list(api: UfanetApi) -> None:
    api._async_ufanet_json = AsyncMock(return_value={"data": {}})  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError, match="data list"):
        await api.async_get_shared_access_users(1)


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [[], {}, {"data": {}}, {"data": {"url": ""}}])
async def test_shared_invite_rejects_bad_shapes(api: UfanetApi, payload: object) -> None:
    api._async_ufanet_json = AsyncMock(return_value=payload)  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError):
        await api.async_create_shared_guest_invite(1)


@pytest.mark.asyncio
async def test_ucams_auth_fetches_token_and_invalidates_camera_cache(api: UfanetApi) -> None:
    api._access_token = _jwt(4_000_000_000)  # noqa: SLF001
    api._camera_cache["CAM"] = {"number": "CAM"}  # noqa: SLF001
    api._request_json = AsyncMock(return_value={"token": "ucams-token"})  # type: ignore[method-assign]

    await api._ensure_ucams_auth()  # noqa: SLF001

    assert api._ucams_token == "ucams-token"  # noqa: SLF001
    assert api._camera_cache == {}  # noqa: SLF001
    api._request_json.assert_awaited_once()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_ucams_auth_rejects_missing_token(api: UfanetApi) -> None:
    api._access_token = _jwt(4_000_000_000)  # noqa: SLF001
    api._request_json = AsyncMock(return_value={})  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError, match="no token"):
        await api._ensure_ucams_auth()  # noqa: SLF001


@pytest.mark.asyncio
async def test_ucams_request_retries_once_after_auth_failure(api: UfanetApi) -> None:
    api._ucams_token = "old"  # noqa: SLF001
    api._camera_cache["CAM"] = {}  # noqa: SLF001
    api._ensure_ucams_auth = AsyncMock()  # type: ignore[method-assign]
    api._request_json = AsyncMock(side_effect=[UfanetAuthError("expired"), {"ok": True}])  # type: ignore[method-assign]

    assert await api._async_ucams_json("GET", "/x") == {"ok": True}  # noqa: SLF001
    assert api._ucams_token is None  # noqa: SLF001
    assert api._camera_cache == {}  # noqa: SLF001
    assert api._request_json.await_count == 2  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_camera_returns_valid_cached_value(api: UfanetApi) -> None:
    cached = {
        "number": "CAM",
        "token_l": _jwt(4_000_000_000),
        "token_r": _jwt(4_000_000_000),
        "server": {"domain": "media.example", "screenshot_domain": "shots.example"},
    }
    api._camera_cache["CAM"] = cached  # noqa: SLF001
    api._async_ucams_json = AsyncMock()  # type: ignore[method-assign]
    assert await api.async_get_camera("CAM") is cached
    api._async_ucams_json.assert_not_awaited()  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_camera_fetches_and_caches_fresh_tokens(api: UfanetApi) -> None:
    camera = {
        "number": "CAM",
        "token_l": "live",
        "token_r": "archive",
        "server": {"domain": "media.example", "screenshot_domain": "shots.example"},
    }
    api._async_ucams_json = AsyncMock(return_value={"results": [camera]})  # type: ignore[method-assign]

    result = await api.async_get_camera("CAM", force=True)

    assert result == camera
    assert api._camera_cache["CAM"] == camera  # noqa: SLF001
    payload = api._async_ucams_json.await_args.kwargs["json_body"]  # type: ignore[attr-defined]
    assert payload["numbers"] == ["CAM"]
    assert payload["token_l_ttl"] == payload["token_r_ttl"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"results": []},
        {"results": [{"token_l": "live", "server": {"domain": "media.example"}}]},
        {},
    ],
)
async def test_camera_rejects_incomplete_responses(api: UfanetApi, payload: object) -> None:
    api._async_ucams_json = AsyncMock(return_value=payload)  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError):
        await api.async_get_camera("CAM", force=True)


@pytest.mark.asyncio
async def test_snapshot_uses_small_suffix(api: UfanetApi) -> None:
    api.async_get_camera = AsyncMock(  # type: ignore[method-assign]
        return_value={"token_l": "live", "server": {"screenshot_domain": "shots.example"}}
    )
    api._request_bytes = AsyncMock(return_value=b"jpeg")  # type: ignore[method-assign]

    assert await api.async_get_snapshot("CAM/1", small=True) == b"jpeg"
    api._request_bytes.assert_awaited_once_with(  # type: ignore[attr-defined]
        "https://shots.example/api/v0/screenshots/CAM%2F1~600.jpg", params={"token": "live"}
    )


@pytest.mark.asyncio
async def test_call_preview_download_upgrades_http_and_limits_size(
    api: UfanetApi,
) -> None:
    api._request_bytes = AsyncMock(return_value=b"mp4")  # type: ignore[method-assign]

    assert await api.async_get_call_preview(
        "https://media.example/preview.mp4?token=private"
    ) == b"mp4"
    api._request_bytes.assert_awaited_once_with(  # type: ignore[attr-defined]
        "https://media.example/preview.mp4?token=private",
        allow_redirects=False,
        max_bytes=CALL_PREVIEW_MAX_BYTES,
    )

    api._request_bytes.reset_mock()  # type: ignore[attr-defined]
    assert await api.async_get_call_preview(
        "http://media.example/preview.mp4?token=private"
    ) == b"mp4"
    api._request_bytes.assert_awaited_once_with(  # type: ignore[attr-defined]
        "https://media.example/preview.mp4?token=private",
        allow_redirects=False,
        max_bytes=CALL_PREVIEW_MAX_BYTES,
    )

    api._request_bytes = AsyncMock(return_value=b"")  # type: ignore[method-assign]
    with pytest.raises(UfanetCallPreviewError, match="empty") as err:
        await api.async_get_call_preview("https://media.example/preview.mp4")
    assert err.value.code == "empty_preview"


@pytest.mark.asyncio
async def test_call_preview_stops_reading_when_chunked_body_exceeds_limit(api: UfanetApi) -> None:
    seen = []

    async def chunks(_chunk_size):
        for chunk in (b"ab", b"cd", b"ef"):
            seen.append(chunk)
            yield chunk

    response = MagicMock(status=200, content_length=None)
    response.content.iter_chunked = chunks
    api._session.get = AsyncMock(return_value=response)
    with (
        patch("custom_components.ufanet_intercom.api.CALL_PREVIEW_MAX_BYTES", 3),
        pytest.raises(UfanetCallPreviewError, match="size limit") as err,
    ):
        await api.async_get_call_preview("https://media.example/preview.mp4")
    assert err.value.code == "size_limit"
    assert seen == [b"ab", b"cd"]
    response.read.assert_not_called()
    response.release.assert_called_once()


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("ftp://media.example/preview.mp4", "unsupported_scheme"),
        ("/relative/preview.mp4", "missing_host"),
        (
            "https://user:password@media.example/preview.mp4",
            "embedded_credentials",
        ),
        ("https://[broken", "invalid_url"),
    ],
)
def test_call_preview_normalizer_returns_only_fixed_safe_errors(
    url: str,
    code: str,
) -> None:
    with pytest.raises(UfanetCallPreviewError) as err:
        normalize_call_preview_url(url)
    assert err.value.code == code


def test_call_preview_normalizer_reports_https_upgrade() -> None:
    url = "http://media.example/preview.mp4?token=PRIVATE"
    normalized, upgraded = normalize_call_preview_url(url)

    assert normalized == "https://media.example/preview.mp4?token=PRIVATE"
    assert upgraded is True
    assert normalize_call_preview_url(normalized) == (normalized, False)


@pytest.mark.asyncio
async def test_snapshot_refreshes_camera_once_after_auth_failure(api: UfanetApi) -> None:
    api.async_get_camera = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            {"token_l": "old", "server": {"screenshot_domain": "old.example"}},
            {"token_l": "new", "server": {"screenshot_domain": "new.example"}},
        ]
    )
    api._request_bytes = AsyncMock(side_effect=[UfanetAuthError("expired"), b"fresh"])  # type: ignore[method-assign]

    assert await api.async_get_snapshot("CAM") == b"fresh"
    assert api.async_get_camera.await_args_list[1].kwargs == {"force": True}  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_archive_ranges_refreshes_token_after_auth_failure(api: UfanetApi) -> None:
    api.async_get_camera = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            {"token_r": "old", "server": {"domain": "media.example"}},
            {"token_r": "new", "server": {"domain": "media.example"}},
        ]
    )
    api._request_json = AsyncMock(  # type: ignore[method-assign]
        side_effect=[UfanetAuthError("expired"), [{"ranges": [{"from": 10, "duration": 30}]}]]
    )

    assert await api.async_get_archive_ranges("CAM") == [{"from": 10, "duration": 30}]
    assert api.async_get_camera.await_args_list[1].kwargs == {"force": True}  # type: ignore[attr-defined]


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{"ranges": {}}, "bad"])
async def test_archive_ranges_rejects_bad_shapes(api: UfanetApi, payload: object) -> None:
    api.async_get_camera = AsyncMock(  # type: ignore[method-assign]
        return_value={"token_r": "archive", "server": {"domain": "media.example"}}
    )
    api._request_json = AsyncMock(return_value=payload)  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError):
        await api.async_get_archive_ranges("CAM")


@pytest.mark.asyncio
async def test_archive_ranges_requires_token_and_domain(api: UfanetApi) -> None:
    api.async_get_camera = AsyncMock(return_value={"server": {}})  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError, match="archive token"):
        await api.async_get_archive_ranges("CAM")


@pytest.mark.asyncio
async def test_archive_url_rejects_non_positive_duration(api: UfanetApi) -> None:
    with pytest.raises(UfanetResponseError, match="greater than zero"):
        await api.async_get_archive_url("CAM", 100, 0)


@pytest.mark.asyncio
async def test_archive_url_requires_camera_archive_fields(api: UfanetApi) -> None:
    api.async_get_archive_ranges = AsyncMock(return_value=[{"from": 100, "duration": 100}])  # type: ignore[method-assign]
    api.async_get_camera = AsyncMock(return_value={"server": {}})  # type: ignore[method-assign]
    with pytest.raises(UfanetResponseError, match="archive token"):
        await api.async_get_archive_url("CAM", 120, 30)


@pytest.mark.asyncio
@pytest.mark.parametrize("auth_kind", ["ufanet", "ucams"])
async def test_request_json_requires_matching_token(api: UfanetApi, auth_kind: str) -> None:
    with pytest.raises(UfanetAuthError, match="token is unavailable"):
        await api._request_json("GET", "https://example.test/x", auth_kind=auth_kind)  # noqa: SLF001


@pytest.mark.asyncio
async def test_request_json_handles_empty_and_invalid_json(api: UfanetApi) -> None:
    empty = MagicMock(status=200)
    empty.text = AsyncMock(return_value="")
    invalid = MagicMock(status=200)
    invalid.text = AsyncMock(return_value="not-json")
    session = MagicMock()
    session.request = AsyncMock(side_effect=[empty, invalid])
    api._session = session  # noqa: SLF001

    assert await api._request_json("GET", "https://example.test/empty", auth_kind=None) == {}  # noqa: SLF001
    with pytest.raises(UfanetResponseError, match="Invalid JSON"):
        await api._request_json("GET", "https://example.test/bad", auth_kind=None)  # noqa: SLF001


@pytest.mark.asyncio
async def test_request_json_maps_client_error(api: UfanetApi) -> None:
    session = MagicMock()
    session.request = AsyncMock(side_effect=ClientError("offline"))
    api._session = session  # noqa: SLF001
    with pytest.raises(UfanetConnectionError, match="offline"):
        await api._request_json("GET", "https://example.test/x", auth_kind=None)  # noqa: SLF001


@pytest.mark.asyncio
async def test_request_bytes_maps_statuses_and_returns_body(api: UfanetApi) -> None:
    ok = MagicMock(status=200)
    ok.read = AsyncMock(return_value=b"jpeg")
    auth = MagicMock(status=403)
    auth.read = AsyncMock(return_value=b"")
    server = MagicMock(status=500)
    server.read = AsyncMock(return_value=b"")
    redirect = MagicMock(status=302)
    redirect.read = AsyncMock(return_value=b"")
    session = MagicMock()
    session.get = AsyncMock(side_effect=[ok, auth, server, redirect])
    api._session = session  # noqa: SLF001

    assert await api._request_bytes("https://shots.test/a") == b"jpeg"  # noqa: SLF001
    with pytest.raises(UfanetAuthError, match="403"):
        await api._request_bytes("https://shots.test/b")  # noqa: SLF001
    with pytest.raises(UfanetConnectionError, match="500"):
        await api._request_bytes("https://shots.test/c")  # noqa: SLF001
    with pytest.raises(UfanetConnectionError, match="redirect blocked"):
        await api._request_bytes(  # noqa: SLF001
            "https://media.test/private",
            allow_redirects=False,
        )


@pytest.mark.asyncio
async def test_request_bytes_maps_client_error(api: UfanetApi) -> None:
    session = MagicMock()
    session.get = AsyncMock(side_effect=ClientError("offline"))
    api._session = session  # noqa: SLF001
    with pytest.raises(UfanetConnectionError, match="offline"):
        await api._request_bytes("https://shots.test/a")  # noqa: SLF001


def test_response_message_prefers_structured_detail() -> None:
    assert _response_message(422, '{"detail":"bad data"}') == "HTTP 422: bad data"
    assert _response_message(400, '{"error":"bad request"}') == "HTTP 400: bad request"
    assert _response_message(500, "line one\nline two") == "HTTP 500: line one line two"
    assert _response_message(503, "") == "HTTP 503"


@pytest.mark.asyncio
async def test_fcm_authorization_status_uses_confirmed_contract_and_minimizes_match(
    api: UfanetApi,
) -> None:
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={
            "data": {
                "device_list": [
                    {
                        "device_id": "other-private-device",
                        "title": "Other private title",
                        "last_update": "2026-01-01T00:00:00Z",
                        "is_call_access": False,
                    },
                    {
                        "device_id": "Home Assistant_target-private",
                        "title": "Private HA title",
                        "last_update": "2026-09-02T12:34:56Z",
                        "is_call_access": True,
                        "os": 0,
                        "os_display": "Android",
                    },
                ],
                "devices_num_permission": False,
            }
        }
    )

    result = await api.async_get_fcm_authorization_status(
        device_id="Home Assistant_target-private"
    )

    assert result == {
        "call_access": True,
        "last_update": "2026-09-02T12:34:56Z",
    }
    assert "device_id" not in result
    assert "title" not in result
    assert "os" not in result
    api._async_ufanet_json.assert_awaited_once_with(  # type: ignore[attr-defined]
        "POST",
        "/api/v4/fcm_device/authorized_devices/",
    )


@pytest.mark.asyncio
async def test_fcm_authorization_status_returns_none_when_owned_device_is_absent(
    api: UfanetApi,
) -> None:
    api._async_ufanet_json = AsyncMock(  # type: ignore[method-assign]
        return_value={
            "data": {
                "device_list": [
                    {
                        "device_id": "different-private-device",
                        "last_update": "2026-09-02T12:34:56Z",
                        "is_call_access": True,
                    }
                ]
            }
        }
    )

    assert (
        await api.async_get_fcm_authorization_status(
            device_id="Home Assistant_missing-private"
        )
        is None
    )


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "Unexpected"),
        ({"result": None}, "Unexpected"),
        ({"result": {}}, "intercom list"),
        ({"result": {"intercoms": [None]}}, "invalid item"),
        ({"result": {"intercoms": [{"id": True, "has_key_recording_support": True}]}}, "invalid fields"),
        ({"result": {"intercoms": [{"id": 7, "has_key_recording_support": "yes"}]}}, "invalid fields"),
        ({"result": {"intercoms": [], "page_info": {"next_page": True}}}, "pagination"),
        ({"result": {"intercoms": [], "page_info": {"next_page": 0}}}, "pagination"),
        ({"result": {"intercoms": [], "page_info": {"next_page": "2"}}}, "pagination"),
    ],
)
async def test_key_capability_inventory_rejects_malformed_pages(api, payload, message):
    api._async_ufanet_json = AsyncMock(return_value=payload)
    with pytest.raises(UfanetResponseError, match=message):
        await api.async_get_key_recording_intercom_ids()


async def test_key_capability_pagination_stops_if_provider_repeats_a_page(api):
    api._async_ufanet_json = AsyncMock(return_value={"result": {
        "intercoms": [
            {"id": 7, "has_key_recording_support": False},
            {"id": 8, "has_key_recording_support": True},
        ],
        "page_info": {"next_page": 1},
    }})
    assert await api.async_get_key_recording_intercom_ids() == {8}
    api._async_ufanet_json.assert_awaited_once()


@pytest.mark.parametrize(
    ("operation", "args", "data", "message"),
    [
        ("async_open_door", (7,), [], "not confirmed"),
        ("async_open_door", (7,), {"result": False}, "not confirmed"),
        ("async_create_temporary_guest_link", (7, 5), [], "Unexpected"),
        ("async_revoke_temporary_guest_link", (7, "fixture"), [], "Unexpected"),
        ("async_get_shared_access_users", (7,), [], "Unexpected"),
        ("async_revoke_shared_access", (42,), [], "Unexpected"),
        ("async_get_authorized_fcm_devices", (), {}, "no device list"),
        ("async_get_authorized_fcm_devices", (), {"data": {"device_list": [None]}}, "invalid item"),
        ("async_get_authorized_fcm_devices", (), {"data": {"device_list": [{"device_id": ""}]}}, "invalid device ID"),
        ("async_get_authorized_fcm_devices", (), {"data": {"device_list": [{"device_id": "id", "title": 1}]}}, "invalid title"),
        ("async_get_authorized_fcm_devices", (), {"data": {"device_list": [{"device_id": "id", "last_update": None}]}}, "invalid status fields"),
        ("async_get_authorized_fcm_devices", (), {"data": {"device_list": [{"device_id": "id", "last_update": " "}]}}, "invalid status fields"),
        ("async_get_authorized_fcm_devices", (), {"data": {"device_list": [{"device_id": "id", "last_update": "2026-01-01T00:00:00Z"}]}}, "invalid status fields"),
        ("async_get_call_history", (), {"results": {}}, "call-history"),
    ],
)
async def test_api_rejects_malformed_provider_responses(api, operation, args, data, message):
    api._async_ufanet_json = AsyncMock(return_value=data)
    with pytest.raises(UfanetResponseError, match=message):
        await getattr(api, operation)(*args)


@pytest.mark.parametrize(
    ("operation", "args", "data", "expected"),
    [
        ("async_revoke_temporary_guest_link", (7, "fixture"), {"ok": True}, {"ok": True}),
        ("async_revoke_shared_access", (42,), {"status": "ok"}, {"status": "ok"}),
        ("async_revoke_shared_access", (42,), {}, {}),
        ("async_get_call_media", ("fixture",), {"preview": "https://example.invalid"}, {"preview": "https://example.invalid"}),
    ],
)
async def test_api_returns_acknowledged_response(api, operation, args, data, expected):
    api._async_ufanet_json = AsyncMock(return_value=data)
    assert await getattr(api, operation)(*args) == expected
    api._async_ufanet_json.assert_awaited_once()


@pytest.mark.parametrize(
    ("method", "args", "response", "message"),
    [
        ("async_get_physical_keys", (), {}, "no key list"),
        ("async_get_physical_keys", (), {"data": {"keys": [None]}}, "invalid item"),
        ("async_get_physical_keys", (), {"data": {"keys": [{"id": True, "devices": []}]}}, "invalid fields"),
        ("async_get_physical_keys", (), {"data": {"keys": [{"id": "7", "devices": []}]}}, "invalid fields"),
        ("async_get_physical_keys", (), {"data": {"keys": [{"id": 7, "devices": 1}]}}, "invalid fields"),
        ("async_get_physical_keys", (), {"data": {"keys": [{"id": 7, "devices": [None]}]}}, "invalid device reference"),
        ("async_get_key_passage_history", (7,), [], "Unexpected"),
        ("async_get_key_passage_history", (7,), {"count": True}, "pagination"),
        ("async_get_key_passage_history", (7,), {"count": -1}, "pagination"),
        ("async_get_key_passage_history", (7,), {"count": "1"}, "pagination"),
        ("async_get_key_passage_history", (7,), {"count": 0, "current_page": 0, "page_count": 0, "page_size": 0}, "no results list"),
        ("async_get_key_passage_history", (7,), {"count": 1, "current_page": 0, "page_count": 0, "page_size": 1, "results": [None]}, "invalid item"),
    ],
)
async def test_base_key_api_rejects_invalid_envelope_and_fields(api, method, args, response, message):
    api._async_ufanet_json = AsyncMock(return_value=response)
    with pytest.raises(UfanetResponseError, match=message):
        await getattr(api, method)(*args)


async def test_skud_inventory_ignores_non_list_when_other_assignment_is_valid(api):
    api._async_ufanet_json = AsyncMock(side_effect=[{}, [{"id": 7}]])
    assert await api.async_get_skuds() == [{"id": 7, "_is_shared": False}]


async def test_ufanet_auth_failure_preserves_a_concurrently_refreshed_token(api):
    api._access_token = "previous"
    api._ensure_ufanet_access = AsyncMock()

    async def rejecting_request(*args, **kwargs):
        api._access_token = "already-refreshed"
        raise UfanetAuthError("fixture")

    api._request_json = AsyncMock(side_effect=rejecting_request)
    with pytest.raises(UfanetAuthError):
        await api._async_ufanet_json("GET", "/fixture", retry_auth=False)
    assert api._access_token == "already-refreshed"


async def test_ufanet_auth_renews_missing_access_before_any_call(api):
    api._async_refresh_ufanet = AsyncMock()
    await api._ensure_ufanet_access()
    api._async_refresh_ufanet.assert_awaited_once()


async def test_ucams_auth_reuses_token_and_rejects_missing_ufanet_session(api):
    api._ensure_ufanet_access = AsyncMock()
    api._request_json = AsyncMock()
    api._ucams_token = _jwt(4_000_000_000)
    await api._ensure_ucams_auth()
    api._request_json.assert_not_awaited()
    api._ucams_token = None
    with pytest.raises(UfanetAuthError, match="unavailable"):
        await api._ensure_ucams_auth()


async def test_ucams_auth_and_camera_loading_share_in_flight_requests(api):
    api._ensure_ufanet_access = AsyncMock()
    api._access_token = _jwt(4_000_000_000)
    api._request_json = AsyncMock(return_value={"token": _jwt(4_000_000_000)})
    await api._ucams_lock.acquire()
    first = asyncio.create_task(api._ensure_ucams_auth())
    second = asyncio.create_task(api._ensure_ucams_auth())
    await asyncio.sleep(0)
    api._ucams_lock.release()
    await asyncio.gather(first, second)
    api._request_json.assert_awaited_once()

    camera = {
        "token_l": _jwt(4_000_000_000), "token_r": _jwt(4_000_000_000),
        "server": {"domain": "media.example", "screenshot_domain": "shots.example"},
    }
    api._async_ucams_json = AsyncMock(return_value={"results": [camera]})
    lock = api._camera_locks.setdefault("fixture", asyncio.Lock())
    await lock.acquire()
    first = asyncio.create_task(api.async_get_camera("fixture"))
    second = asyncio.create_task(api.async_get_camera("fixture"))
    await asyncio.sleep(0)
    lock.release()
    assert await asyncio.gather(first, second) == [camera, camera]
    api._async_ucams_json.assert_awaited_once()


async def test_ucams_auth_fails_after_one_retry(api):
    api._ensure_ucams_auth = AsyncMock()
    api._request_json = AsyncMock(side_effect=UfanetAuthError("expired"))
    with pytest.raises(UcamsAuthError):
        await api._async_ucams_json("GET", "/fixture")
    assert api._request_json.await_count == 2


async def test_archive_range_auth_failure_is_not_retried_twice(api):
    api.async_get_camera = AsyncMock(return_value={"token_r": "fixture", "server": {"domain": "example.invalid"}})
    api._request_json = AsyncMock(side_effect=UfanetAuthError("expired"))
    with pytest.raises(UfanetAuthError):
        await api.async_get_archive_ranges("fixture")
    assert api._request_json.await_count == 2
    assert api.async_get_camera.await_args.kwargs["force"] is True


@pytest.mark.parametrize("data", [[], "not a report"])
async def test_archive_range_envelope_distinguishes_empty_from_invalid(api, data):
    api.async_get_camera = AsyncMock(return_value={"token_r": "fixture", "server": {"domain": "example.invalid"}})
    api._request_json = AsyncMock(return_value=data)
    if data == []:
        assert await api.async_get_archive_ranges("fixture") == []
    else:
        with pytest.raises(UfanetResponseError, match="Unexpected"):
            await api.async_get_archive_ranges("fixture")


@pytest.mark.parametrize("length", [None, 4, 6])
async def test_preview_reads_bounded_body_or_rejects_large_content_length(api, length):
    async def chunks(_chunk_size):
        yield b"abc"
        yield b"d"

    response = MagicMock(status=200, content_length=length)
    response.content.iter_chunked = chunks
    api._session.get = AsyncMock(return_value=response)
    with patch("custom_components.ufanet_intercom.api.CALL_PREVIEW_MAX_BYTES", 4):
        if length == 6:
            with pytest.raises(UfanetCallPreviewError, match="size limit"):
                await api.async_get_call_preview("https://example.invalid/fixture")
        else:
            assert await api.async_get_call_preview("https://example.invalid/fixture") == b"abcd"
    response.release.assert_called_once()


def test_opaque_provider_error_body_is_rendered_without_assuming_detail_object():
    assert _response_message(418, "[]") == "HTTP 418: []"
    assert _response_message(418, "{}") == "HTTP 418: {}"


async def test_confirmed_relay_result_is_accepted_without_retry(api):
    api._async_ufanet_json = AsyncMock(return_value={"result": True})
    assert await api.async_open_door(7) is None
    assert api._async_ufanet_json.await_count == 1
    assert not api._async_ufanet_json.await_args.kwargs["retry_auth"]


@pytest.mark.parametrize("status", [401, 403, 503])
async def test_ucams_exchange_failure_keeps_ufanet_auth_and_shares_cooldown(
    api, monkeypatch, status
):
    # Use real _request_json and mock only HTTP I/O. Both Ufanet JWTs are
    # deliberately fresh; a provider-side UCAMS rejection cannot revoke them.
    access = _jwt(4_000_000_000)
    refresh = "fixture-refresh"
    api._access_token = access
    api._refresh_token = refresh
    now = [100.0]
    monkeypatch.setattr("custom_components.ufanet_intercom.api.monotonic", lambda: now[0])

    def reply(http_status, payload):
        response = MagicMock(status=http_status)
        response.text = AsyncMock(return_value=json.dumps(payload))
        return response

    api._session.request = AsyncMock(side_effect=[
        reply(status, {"detail": "fixture rejection"}),
        reply(200, {"ok": True}),
        reply(200, {"token": "fresh-ucams"}),
        reply(200, {"results": []}),
    ])
    # Concurrent requests share one failed token exchange; none refreshes the
    # valid account JWT or starts a Ufanet password login.
    results = await asyncio.gather(*(
        api._async_ucams_json("POST", "/api/v0/cameras/my/")
        for _ in range(3)
    ), return_exceptions=True)
    assert isinstance(results[0], UcamsAuthError if status in (401, 403) else UfanetConnectionError)
    assert all(isinstance(result, UfanetConnectionError) for result in results[1:])
    assert not any(isinstance(result, UfanetAuthError) for result in results)
    assert api._session.request.await_count == 1
    assert api._session.request.await_args.kwargs["headers"]["Authorization"] == f"JWT {access}"
    assert api._access_token == access
    assert api._refresh_token == refresh
    assert api._ucams_token is None

    # Ordinary Ufanet requests remain usable during UCAMS cooldown.
    assert await api.async_get_billing_contracts() == {"ok": True}
    now[0] += 29
    with pytest.raises(UfanetConnectionError, match="temporarily unavailable"):
        await api._async_ucams_json("POST", "/api/v0/cameras/my/")
    assert api._session.request.await_count == 2

    # A subsequent successful exchange resumes normal media authorization.
    now[0] += 1
    assert await api._async_ucams_json("POST", "/api/v0/cameras/my/") == {"results": []}
    assert api._session.request.await_count == 4
    assert api._session.request.await_args.kwargs["headers"]["Authorization"] == "Bearer fresh-ucams"
    assert api._ucams_token == "fresh-ucams"
    assert api._ucams_auth_retry_at == 0.0


async def test_ucams_retry_preserves_concurrently_refreshed_media_token(api):
    api._ucams_token = "old-token"
    api._ensure_ucams_auth = AsyncMock()

    async def request(*args, **kwargs):
        api._ucams_token = "concurrent-new-token"
        api._camera_cache["fixture"] = {"number": "fixture"}
        raise UfanetAuthError("rejected old media token")

    api._request_json = AsyncMock(side_effect=request)
    with pytest.raises(UcamsAuthError):
        await api._async_ucams_json("GET", "/fixture", retry_auth=False)
    assert api._ucams_token == "concurrent-new-token"
    assert api._camera_cache == {"fixture": {"number": "fixture"}}
    assert api._request_json.await_count == 1


def _contract(url):
    return {"isp_org": {"cams_server": {"url": url}}}


def _http_response(status, payload):
    response = MagicMock(status=status)
    response.text = AsyncMock(return_value=json.dumps(payload))
    return response


@pytest.mark.parametrize("url", [
    "https://ucams.ufanet.ru.evil.invalid", "https://evil.invalid", "http://ucams.ufanet.ru",
    "https://ucams.ufanet.ru:444", "https://user@ucams.ufanet.ru", "https://ucams.ufanet.ru/x",
    "https://ucams.ufanet.ru/?q=1", "https://ucams.ufanet.ru/#fragment",
    "https://ucams.ufanet.ru\\@evil.invalid", " https://ucams.ufanet.ru", "", 42,
])
def test_contract_discovery_rejects_untrusted_ucams_origins(url):
    with pytest.raises(UfanetResponseError, match="Untrusted UCAMS origin"):
        _ucams_origin_from_contracts([_contract(url)])


def test_contract_discovery_handles_missing_duplicates_and_multiple_regions():
    assert _ucams_origin_from_contracts([None, {}, {"isp_org": None}, _contract(None)]) == "https://cloud.ucams.ru"
    assert _ucams_origin_from_contracts([_contract("https://ucams.ufanet.ru/"), _contract("https://UCAMS.UFANET.RU:443")]) == "https://ucams.ufanet.ru"
    assert _ucams_origin_from_contracts([_contract("https://cams.ufanet.ru")]) == "https://cams.ufanet.ru"
    with pytest.raises(UfanetResponseError, match="Multiple UCAMS origins"):
        _ucams_origin_from_contracts([_contract("https://ucams.ufanet.ru"), _contract("https://cloud.ucams.ru")])
    with pytest.raises(UfanetResponseError, match="Unexpected Ufanet contract response"):
        _ucams_origin_from_contracts({"unexpected": []})


async def test_default_api_discovers_regional_ucams_and_disables_redirects():
    session = MagicMock()
    session.request = AsyncMock(side_effect=[
        _http_response(200, [_contract("https://ucams.ufanet.ru/")]),
        _http_response(200, {"token": "media-fixture"}),
        _http_response(200, {"results": []}),
        _http_response(200, {"results": []}),
    ])
    api = UfanetApi(session, "fixture", "fixture")
    api._access_token = "ufanet-fixture"
    assert await api._async_ucams_json("POST", "/api/v0/cameras/my/") == {"results": []}
    assert await api._async_ucams_json("POST", "/api/v0/cameras/this/") == {"results": []}
    assert [call.args for call in session.request.await_args_list] == [
        ("GET", "https://dom.ufanet.ru/api/v0/contract/"),
        ("POST", "https://ucams.ufanet.ru/api/v0/auth/"),
        ("POST", "https://ucams.ufanet.ru/api/v0/cameras/my/"),
        ("POST", "https://ucams.ufanet.ru/api/v0/cameras/this/"),
    ]
    assert [call.kwargs["headers"]["Authorization"] for call in session.request.await_args_list] == [
        "JWT ufanet-fixture", "JWT ufanet-fixture", "Bearer media-fixture", "Bearer media-fixture"
    ]
    assert all(call.kwargs["allow_redirects"] is False for call in session.request.await_args_list)
    assert session.request.await_args_list[1].kwargs["params"] == {"ttl": 20800}


async def test_unsafe_discovered_origin_is_never_contacted():
    session = MagicMock()
    session.request = AsyncMock(return_value=_http_response(200, [_contract("https://evil.invalid")]))
    api = UfanetApi(session, "fixture", "fixture")
    api._access_token = "ufanet-fixture"
    with pytest.raises(UfanetResponseError, match="Untrusted UCAMS origin"):
        await api._ensure_ucams_auth()
    assert session.request.await_count == 1
    assert session.request.await_args.args[1] == "https://dom.ufanet.ru/api/v0/contract/"


async def test_ucams_exchange_refuses_redirect_even_with_token_payload(api):
    api._access_token = "fresh-ufanet-fixture"
    api._session.request = AsyncMock(return_value=_http_response(302, {"token": "not-trusted"}))
    with pytest.raises(UfanetResponseError, match="Unexpected redirect"):
        await api._ensure_ucams_auth()
    assert api._ucams_token is None
    assert api._session.request.await_count == 1
    assert api._session.request.await_args.kwargs["allow_redirects"] is False

async def test_ucams_discovery_propagates_account_authentication_failure(api):
    api._ucams_base_url = None
    api._access_token = "test-token"
    api._async_ufanet_json = AsyncMock(side_effect=UfanetAuthError("Account rejected"))
    with pytest.raises(UfanetAuthError, match="Account rejected"):
        await api._ensure_ucams_auth()
    assert api._ucams_auth_retry_at == 0
