"""Detailed billing boundaries, provider wire shapes and warning logic."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized

from custom_components.ufanet_intercom import contract_details as details
from custom_components.ufanet_intercom.api import UfanetApi, UfanetResponseError
from custom_components.ufanet_intercom.billing import async_setup_billing_service
from custom_components.ufanet_intercom.const import DOMAIN

_NOW = 1800000000
_REF = {"title": "Synthetic account", "address": "Example address", "contract_id": 11, "billing_id": "test"}
_OTHER = {"title": "Other synthetic account", "address": "Example apartment", "contract_id": 12, "billing_id": "test"}


def _index(*items):
    return {"status": "ok", "detail": {"contracts": list(items), "add_contracts": []}}


def _contract(ref=_REF, *, balance=10, cost=75, end=_NOW + 86400, status=0, recommended=0):
    return {"status": "ok", "detail": [{
        "contract_title": ref["title"],
        "balance": {"output_saldo": balance, "current": 999, "recommended": recommended},
        "services": [{
            "service_title_name": "Internet", "cost": cost,
            "date_from": "2026-01-01", "period_end": end,
            "service_status_code": status, "service_status": "Active",
            "tariff": {"title": "Synthetic plan", "speed": "100M"},
            "sim_phone": "private", "service_id": 99,
        }],
        "customer_id": "private", "phone": "private",
    }]}


def _http_response(payload, status=200):
    return SimpleNamespace(status=status, text=AsyncMock(return_value=json.dumps(payload)))


@pytest.fixture
def api():
    session = SimpleNamespace(request=AsyncMock())
    api = UfanetApi(session, "contract", "password")
    api._access_token = "test-jwt"
    return api


async def _call(hass, user=None, **data):
    return await hass.services.async_call(
        DOMAIN, "get_contract_details", data, blocking=True, return_response=True,
        context=Context(user_id=user.id) if user else Context(),
    )


async def test_real_wire_shape_admin_only_and_cached(hass, api, monkeypatch):
    monkeypatch.setattr(details, "time", lambda: _NOW)
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    user = await hass.auth.async_create_user("User", group_ids=[GROUP_ID_USER])
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    with pytest.raises(Unauthorized):
        await _call(hass, user)
    api._session.request.assert_not_awaited()

    api._session.request.side_effect = [
        _http_response([{"title": _REF["title"], "balance": 10}]),
        _http_response(_index(_REF)),
        _http_response(_contract()),
    ]
    first = await _call(hass, admin)
    second = await _call(hass, admin)
    assert {**first, "cached": True} == second
    assert first["cached"] is False and second["cached"] is True
    assert first["complete"] is True
    assert len(first["signature"]) == 64
    row = first["contracts"][0]
    assert row == {
        "title": _REF["title"], "address": _REF["address"], "available": True,
        "balance": "10", "recommended": "0",
        "services": [{
            "name": "Internet", "tariff": "Synthetic plan", "speed": "100M", "cost": "75",
            "status": "Active", "status_code": 0, "started": "2026-01-01T00:00:00",
            "period_end": _NOW + 86400,
        }],
    }
    assert first["alerts"][0]["estimated_shortage"] == "65"
    assert "private" not in repr(first)
    assert "contract_id" not in repr(first)
    balance_call, index_call, contract_call = api._session.request.await_args_list
    assert balance_call.args == ("GET", "https://dom.ufanet.ru/api/v0/contract/")
    assert index_call.args == ("GET", "https://dom.ufanet.ru/api/v0/contract_info/get_all_contract/")
    assert contract_call.args == ("POST", "https://dom.ufanet.ru/api/v0/contract_info/get_contract_info/")
    assert contract_call.kwargs["json"] == {"contracts": [{"contract_id": 11, "billing_id": "test"}]}
    assert all(call.kwargs["allow_redirects"] is False for call in (index_call, contract_call))


async def test_partial_result_never_caches_or_raises_payment_alert(hass, api, monkeypatch):
    monkeypatch.setattr(details, "time", lambda: _NOW)
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    api._session.request.side_effect = [
        _http_response([{"title": _REF["title"], "balance": 10}, {"title": _OTHER["title"], "balance": 10}]),
        _http_response(_index(_REF, _OTHER)), _http_response(_contract()),
        _http_response(_contract()),  # mismatched response for other authorized contract
        _http_response(_index(_REF, _OTHER)), _http_response(_contract()),
        _http_response(_contract(_OTHER)),
    ]
    first = await _call(hass)
    assert first["complete"] is False and first["alerts"] == [] and first["signature"] == ""
    assert first["contracts"][1]["available"] is False
    second = await _call(hass)
    assert second["complete"] is True and len(second["alerts"]) == 2
    assert api._session.request.await_count == 7


def test_index_rejects_conflicting_provider_reference():
    with pytest.raises(UfanetResponseError, match="Ambiguous"):
        details._index(_index(_REF, {**_REF, "contract_id": 99}))
    with pytest.raises(UfanetResponseError):
        details._index({"status": "ok", "detail": {"contracts": []}})


@pytest.mark.parametrize(("kwargs", "state"), [
    ({}, "soon"),
    ({"end": _NOW - 30}, "overdue"),
    ({"status": 2, "end": _NOW - 30, "recommended": 75}, "disabled"),
    ({"status": 2, "end": _NOW - 30 * 86400, "recommended": 75}, None),
    ({"status": 2, "end": _NOW - 30, "recommended": 0}, None),
    ({"end": _NOW + 4 * 86400}, None),
    ({"balance": 80}, None),
    ({"cost": 0}, None),
    ({"end": 0}, None),
    ({"balance": None}, None),
    ({"cost": "NaN"}, None),
])
def test_payment_window(kwargs, state):
    row = details._normalize(_contract(**kwargs), _REF)
    alerts = details._alerts([row], _NOW)
    if state is None:
        assert not alerts
    else:
        assert alerts[0]["services"][0]["state"] == state


def test_signature_uses_local_day_and_state():
    zone = ZoneInfo("Asia/Yekaterinburg")
    start = _NOW + 86400
    first = details._alerts([details._normalize(_contract(end=start), _REF)], _NOW)
    second = details._alerts([details._normalize(_contract(end=start+17), _REF)], _NOW)
    assert details._signature(first, zone) == details._signature(second, zone)
    second[0]["services"][0]["state"] = "overdue"
    assert details._signature(first, zone) != details._signature(second, zone)
    assert details._signature([], zone) == ""

@pytest.mark.parametrize("payload", [
    {},
    {"status": "ok", "detail": None},
    _index(None),
    _index({**_REF, "contract_id": False}),
    _index(*[{**_REF, "title": f"Contract {i}"} for i in range(51)]),
])
def test_invalid_index_entries_are_not_requested(payload):
    with pytest.raises(UfanetResponseError):
        details._index(payload)


@pytest.mark.parametrize("row", [
    {"services": {}}, {"services": [None]}, {"services": [{}]},
])
def test_unusable_details_raise_sanitized_errors(row):
    payload = _contract()
    payload["detail"][0].update(row)
    with pytest.raises(UfanetResponseError):
        details._normalize(payload, _REF)


def test_provider_failure_and_missing_service_expiration():
    with pytest.raises(UfanetResponseError):
        details._normalize({"status": "failed"}, _REF)
    assert details._normalize(_contract(end=None), _REF)["services"][0]["period_end"] is None


async def test_contract_403_preserves_account_session(hass, api):
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    api._session.request.side_effect = [
        _http_response([{"title": "Test", "balance": 10}]),
        _http_response({}, status=403),
    ]
    data = await _call(hass)
    assert data["contracts"] == [
        {"title": "Test", "balance": "10", "available": False, "services": []}
    ]
    assert data["unavailable_reason"] == "contract_access"
    assert not data["complete"] and not data["alerts"]
    assert api.access_token == "test-jwt"
    assert api._session.request.await_count == 2

async def test_contract_http_failure_does_not_expose_provider_body(hass, api):
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    api._session.request.side_effect = [
        _http_response([]),
        _http_response({"detail": "private"}, status=503),
    ]
    with pytest.raises(HomeAssistantError, match="Unable to load Ufanet contract details") as error:
        await _call(hass)
    assert "private" not in str(error.value)
