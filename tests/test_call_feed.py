"""Unified call feed provider limits, permissions, and coordinator reuse."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.core import Context
from homeassistant.exceptions import ServiceValidationError, Unauthorized

from custom_components.ufanet_intercom.api import UfanetApiError
from custom_components.ufanet_intercom.call_feed import async_setup_call_feed_service, call_feed_row, merge_feed
from custom_components.ufanet_intercom.const import DOMAIN
from custom_components.ufanet_intercom.coordinator import UfanetCallCoordinator


def raw(uuid="test-uuid", camera="A", when="2026-07-01T10:00:00+05:00"):
    return {"uuid": uuid, "camera_number": camera, "called_at": when,
            "flat": "private-flat", "preview_url": "private-token", "archive_url": "private-url"}


def runtime(rows, history, name="Door A", camera="A"):
    api = SimpleNamespace(async_get_call_history=AsyncMock(return_value=history))
    return {"api": api, "call_coordinator": SimpleNamespace(data={}, recent_call_feed=[call_feed_row(row) for row in rows]),
            "coordinator": SimpleNamespace(data={1:{"id": 1,"cctv_number":camera,"custom_name":name}})}


async def call(hass, user, **data):
    return await hass.services.async_call(DOMAIN,"get_call_feed",data,blocking=True,return_response=True,context=Context(user_id=user.id))


async def test_single_cached_only_and_privacy(hass):
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    rt = runtime([raw()], [])
    hass.data[DOMAIN] = {"one":rt}
    async_setup_call_feed_service(hass)
    result=await call(hass,admin)
    assert result["partial"] is True
    assert len(result["events"])==1
    assert result["events"][0]["called_at"]=="2026-07-01T05:00:00+00:00"
    assert set(result["events"][0])=={"id","intercom","called_at"}
    assert "private" not in repr(result) and "test-uuid" not in repr(result)
    rt["api"].async_get_call_history.assert_not_awaited()
    rt["call_coordinator"].recent_call_feed.append(call_feed_row(raw("new", when="2026-07-01T06:00:00Z")))
    refreshed = await call(hass,admin)
    assert len(refreshed["events"]) == 2
    assert refreshed["events"][0]["called_at"] == "2026-07-01T06:00:00+00:00"
    rt["api"].async_get_call_history.assert_not_awaited()
    user=await hass.auth.async_create_user("User",group_ids=[GROUP_ID_USER])
    with pytest.raises(Unauthorized):
        await call(hass,user,load_history=True)
    rt["api"].async_get_call_history.assert_not_awaited()


async def test_multiple_accounts_dedupe_cache_and_partial_failure(hass):
    admin=await hass.auth.async_create_user("Admin",group_ids=[GROUP_ID_ADMIN])
    a=runtime([raw()], [raw(),raw("older",when="2026-07-01T04:30:00Z"),raw("removed","OTHER")])
    b=runtime([raw("recent","B","2026-07-01T06:00:00Z")], [],name="Door B",camera="B")
    hass.data[DOMAIN]={"one":a,"two":b}
    async_setup_call_feed_service(hass)
    b["api"].async_get_call_history.side_effect=UfanetApiError("private error")
    result=await call(hass,admin,load_history=True)
    assert result["partial"] is True
    assert [row["intercom"] for row in result["events"]]==["Door B","Door A","Door A"]
    assert "private error" not in repr(result)
    assert len(await call(hass,admin,load_history=True))==2
    a["api"].async_get_call_history.assert_awaited_once_with(page=1,page_size=25)
    b["api"].async_get_call_history.assert_awaited_once()
    result=await call(hass,admin,config_entry_id="one",limit=1)
    assert result=={"partial":False,"events":[result["events"][0]]}
    assert result["events"][0]["intercom"]=="Door A"
    with pytest.raises(ServiceValidationError):
        await call(hass,admin,config_entry_id="unknown")


async def test_history_max_four_pages_and_100_rows(hass):
    admin=await hass.auth.async_create_user("Admin",group_ids=[GROUP_ID_ADMIN])
    rt=runtime([],[])
    rt["api"].async_get_call_history.side_effect=lambda page,page_size: [raw(f"{page}-{n}") for n in range(page_size)]
    hass.data[DOMAIN]={"one":rt}
    async_setup_call_feed_service(hass)
    result=await call(hass,admin,load_history=True,limit=100)
    assert len(result["events"])==100
    assert rt["api"].async_get_call_history.await_count==4


async def test_existing_coordinator_retains_recent_rows_without_extra_polling(hass):
    api=SimpleNamespace(async_get_call_history=AsyncMock(side_effect=[[raw("first"),raw("older")],[raw("second"),raw("first")]]),async_get_call_media=AsyncMock(return_value={}))
    coordinator=UfanetCallCoordinator(hass,api)
    await coordinator.async_refresh()
    assert len(coordinator.recent_call_feed)==2
    await coordinator.async_refresh()
    assert len(coordinator.recent_call_feed)==3
    assert api.async_get_call_history.await_count==2
    assert all(set(row)=={"id","camera_number","called_at"} for row in coordinator.recent_call_feed)
    await coordinator.async_shutdown()


def test_invalid_timestamp_and_cross_account_identity():
    assert call_feed_row(raw(when="2026-07-01T10:00:00")) is None
    assert call_feed_row(raw(when="bad")) is None
    a=call_feed_row(raw(when="2026-07-01T10:00:00+05:00"))
    b=call_feed_row(raw(when="2026-07-01T05:00:00Z"))
    assert a==b
    assert merge_feed([a],[b])==[a]


async def test_unnamed_intercom_does_not_expose_provider_id(hass):
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    rt = runtime([raw()], [], name=None)
    rt["coordinator"].data[1]["id"] = 987654321
    rt["call_coordinator"].recent_call_feed = None
    rt["call_coordinator"].data = {"A": raw()}
    hass.data[DOMAIN] = {"one": rt}
    async_setup_call_feed_service(hass)
    result = await call(hass, admin)
    assert result["events"][0]["intercom"] == "Ufanet"
    assert "987654321" not in repr(result)
    assert call_feed_row(raw(when="2026-01-01T10:00:00")) is None
    assert call_feed_row(raw(when=None)) is None


async def test_unloaded_account_cannot_finish_call_history_request(hass):
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    rt = runtime([raw()], [])
    hass.data[DOMAIN] = {"one": rt}
    async_setup_call_feed_service(hass)

    async def unload(**_kwargs):
        hass.data[DOMAIN].pop("one")
        return [raw()]

    rt["api"].async_get_call_history.side_effect = unload
    assert await call(hass, admin, load_history=True) == {"events": [], "partial": True}
