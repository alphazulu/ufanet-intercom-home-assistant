"""Read-only history and shared-cache contracts (synthetic provider data only)."""
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo
import asyncio
import json

import pytest

from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized

from custom_components.ufanet_intercom import balance_cache, billing_history, contract_details
from custom_components.ufanet_intercom.api import UfanetApi, UfanetResponseError
from custom_components.ufanet_intercom.billing import async_setup_billing_service
from custom_components.ufanet_intercom.const import DOMAIN

REF = {"title": "Synthetic account", "address": "Example address", "contract_id": 11, "billing_id": "test"}
NOW = datetime(2026, 12, 27, tzinfo=ZoneInfo("UTC"))
MONTH = "2026-12"


def operation(kind, amount):
    return {"type": kind, "date": 1798329600000, "sum": amount, "typeTitle": "Internet",
            "cashCheckUrl": "https://example.invalid/private", "comment": "private", "contractId": 11}


def history_payload(*rows):
    return {"status": "ok", "detail": {"code": 200, "balance_detail": {MONTH: list(rows)}}}


def test_history_normalizes_money_and_omits_private_fields():
    result = billing_history._normalize(history_payload(
        operation("start_month", -5), operation("charge", 12.34), operation("account", 2),
        operation("payment", 15), operation("payback", 1), operation("end_month", -3.34)
    ), REF, ["2026-11", MONTH])
    assert result["charges"] == "14.34" and result["payments"] == "15.00" and result["refunds"] == "1.00"
    assert list(result["months"]) == [MONTH]
    assert len(result["months"][MONTH]["operations"]) == 4
    assert "private" not in repr(result) and "contractId" not in repr(result)
    assert result["months"][MONTH]["opening"] == "-5"


@pytest.mark.parametrize("row", [operation("unknown", 1), operation("payment", -1),
                                  operation("account", "NaN"), operation("charge", "1.001")])
def test_history_rejects_malformed_operations(row):
    with pytest.raises(billing_history.HistoryError):
        billing_history._normalize(history_payload(row), REF, [MONTH])


def test_month_window_across_year():
    keys, start, end = billing_history._range(datetime(2026, 1, 15, tzinfo=ZoneInfo("UTC")), 12)
    assert keys[0] == "2025-02" and keys[-1] == "2026-01"
    assert start < end


async def test_shared_balance_cache_refresh_on_change_and_expiry(monkeypatch):
    clock = [1000.0]
    for module in (balance_cache, contract_details, billing_history):
        monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    api = UfanetApi(SimpleNamespace(request=AsyncMock()), "synthetic", "example")
    value = ["10.00"]
    async def probe():
        await asyncio.sleep(0)
        return [{"title": REF["title"], "balance": value[0]}]
    get_balance = AsyncMock(side_effect=probe)
    monkeypatch.setattr(api, "async_get_billing_contracts", get_balance)
    fetch_detail = AsyncMock(return_value={"complete": True, "contracts": []})
    fetch_history = AsyncMock(return_value={"complete": True, "contracts": [], "months": {}, "total": {}})
    monkeypatch.setattr(contract_details, "_fetch", fetch_detail)
    monkeypatch.setattr(billing_history, "_fetch", fetch_history)
    async def load():
        return await asyncio.gather(contract_details._details(api, ZoneInfo("UTC")),
                                    billing_history._history(api, NOW, 12))
    await load()
    assert get_balance.await_count == fetch_detail.await_count == fetch_history.await_count == 1
    clock[0] += 60
    assert all(x["cached"] for x in await load())
    clock[0] += 1800
    value[0] = "10.0"
    assert all(x["cached"] for x in await load())
    assert get_balance.await_count == 2 and fetch_detail.await_count == fetch_history.await_count == 1
    clock[0] += 1800
    value[0] = "11"
    assert not any(x["cached"] for x in await load())
    assert get_balance.await_count == 3 and fetch_detail.await_count == fetch_history.await_count == 2
    clock[0] += 86400
    assert not any(x["cached"] for x in await load())
    clock[0] += 60
    forced = await contract_details._details(api, ZoneInfo("UTC"), True)
    assert forced["cached"] is False
    assert (await billing_history._history(api, NOW, 12))["cached"] is False


async def test_balance_empty_and_unavailable_preserve_semantics():
    api = UfanetApi(SimpleNamespace(request=AsyncMock()), "synthetic", "example")
    api.async_get_billing_contracts = AsyncMock(return_value=[])
    snapshot = await balance_cache.balance_snapshot(api)
    assert snapshot["contracts"] == []
    with pytest.raises(UfanetResponseError):
        balance_cache._normalize({})


async def test_history_admin_guard_and_month_schema(hass, monkeypatch):
    api = UfanetApi(SimpleNamespace(request=AsyncMock()), "synthetic", "example")
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    user = await hass.auth.async_create_user("User", group_ids=[GROUP_ID_USER])
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    history = AsyncMock(return_value={"complete": True, "contracts": []})
    monkeypatch.setattr(billing_history, "_history", history)
    async def call(who, **data):
        return await hass.services.async_call(DOMAIN, "get_billing_history", data, blocking=True,
                                              return_response=True, context=Context(user_id=who.id))
    with pytest.raises(Unauthorized):
        await call(user)
    history.assert_not_awaited()
    assert (await call(admin, months=12, force=True))["complete"]
    assert history.await_args.args[0] is api and history.await_args.args[2:] == (12, True)


class _Response:
    def __init__(self, status, payload):
        self.status = status
        self.payload = payload
        self.content_length = 100
        self.content = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def json(self):
        return self.payload

    async def iter_chunked(self, size):
        yield json.dumps(self.payload).encode()


class _WebSession:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return next(self.responses)

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)


async def test_history_web_session_origin_and_partial_results(monkeypatch):
    other = {**REF, "title": "Another example", "contract_id": 12}
    session = _WebSession([
        _Response(307, None),
        _Response(200, {"status": "ok", "detail": {"access": "JWT example-token"}}),
        _Response(200, {"status": "ok", "detail": {"contracts": [REF], "add_contracts": [other]}}),
        _Response(200, history_payload(operation("charge", 10), operation("payment", 20))),
        _Response(404, {}),
    ])
    monkeypatch.setattr(billing_history.aiohttp, "ClientSession", lambda **kwargs: session)
    api = UfanetApi(SimpleNamespace(), "example", "synthetic")
    result = await billing_history._fetch(api, ["2026-11", MONTH], 0, 100)
    assert result["complete"] is False
    assert result["total"]["charges"] == "10.00"
    assert result["months"]["2026-11"]["charges"] is None
    assert result["months"][MONTH]["contracts"] == 1
    assert not result["contracts"][1]["available"]
    assert session.calls[1][2]["json"] == {"login": "EXAMPLE", "password": "synthetic"}
    assert all(url.startswith("https://my.ufanet.ru/api/v0/") for _, url, _ in session.calls)
    assert all(kwargs["allow_redirects"] is False for _, _, kwargs in session.calls)
    assert "Authorization" not in session.calls[1][2]
    assert session.calls[3][2]["headers"] == {"Authorization": "JWT example-token"}
    assert session.calls[3][2]["params"]["contract_id"] == 11
    assert "example-token" not in repr(result)
    assert "synthetic" not in repr(result)


async def test_history_never_follows_login_redirect(monkeypatch):
    session = _WebSession([_Response(307, None), _Response(302, None)])
    monkeypatch.setattr(billing_history.aiohttp, "ClientSession", lambda **kwargs: session)
    with pytest.raises(UfanetResponseError):
        await billing_history._fetch(UfanetApi(SimpleNamespace(), "example", "synthetic"), [MONTH], 0, 100)
    assert len(session.calls) == 2
    assert session.calls[1][2]["allow_redirects"] is False


async def test_configurable_cache_limits_are_per_account(monkeypatch):
    from custom_components.ufanet_intercom.const import CONF_BILLING_CACHE_HOURS, CONF_BILLING_PROBE_MINUTES
    clock = [1000.0]
    for module in (balance_cache, contract_details, billing_history):
        monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    api = UfanetApi(SimpleNamespace(request=AsyncMock()), "synthetic", "example")
    other = UfanetApi(SimpleNamespace(request=AsyncMock()), "other", "example")
    probe = AsyncMock(return_value=[{"title": REF["title"], "balance": 10}])
    monkeypatch.setattr(api, "async_get_billing_contracts", probe)
    balance_cache.configure_billing_cache(api, {CONF_BILLING_PROBE_MINUTES: 5, CONF_BILLING_CACHE_HOURS: 1})
    assert balance_cache.cache_limits(api) == (300, 3600)
    assert balance_cache.cache_limits(other) == (1800, 86400)
    fetch_detail = AsyncMock(return_value={"complete": True, "contracts": []})
    fetch_history = AsyncMock(return_value={"complete": True})
    monkeypatch.setattr(contract_details, "_fetch", fetch_detail)
    monkeypatch.setattr(billing_history, "_fetch", fetch_history)
    async def load():
        return await asyncio.gather(contract_details._details(api, ZoneInfo("UTC")),
                                    billing_history._history(api, NOW, 12))
    await load()
    clock[0] += 299
    assert all(x["cached"] for x in await load())
    assert probe.await_count == 1
    clock[0] += 1
    assert all(x["cached"] for x in await load())
    assert probe.await_count == 2
    clock[0] += 3300
    assert not any(x["cached"] for x in await load())
    assert fetch_detail.await_count == fetch_history.await_count == 2
    balance_cache.configure_billing_cache(other, {CONF_BILLING_PROBE_MINUTES: 1440, CONF_BILLING_CACHE_HOURS: 1})
    assert balance_cache.cache_limits(other) == (3600, 3600)

@pytest.mark.parametrize("payload", [
    {},
    {"status": "ok", "detail": {}},
    {"status": "ok", "detail": {"code": 200, "balance_detail": {MONTH: {}}}},
    history_payload(None),
    history_payload(operation("charge", True)),
    history_payload(operation("account", "bad amount")),
    history_payload(operation("start_month", 1), operation("start_month", 2)),
    history_payload({**operation("payment", 1), "date": 12}),
])
def test_malformed_history_rejected(payload):
    with pytest.raises(billing_history.HistoryError):
        billing_history._normalize(payload, REF, [MONTH])


def test_history_filters_identifying_operation_label():
    row = {**operation("charge", 1), "typeTitle": "https://private.invalid/receipt"}
    data = billing_history._normalize(history_payload(row), REF, [MONTH])
    assert data["months"][MONTH]["operations"][0]["title"] == "Списание"


@pytest.mark.parametrize("known_size", [True, False])
async def test_history_limits_chunked_and_fixed_responses(monkeypatch, known_size):
    monkeypatch.setattr(billing_history, "_MAX_RESPONSE_BYTES", 8)
    response = _Response(200, {"private": "large"})
    if not known_size:
        response.content_length = None
    with pytest.raises(billing_history.HistoryError, match="too large"):
        await billing_history._json(_WebSession([response]), "GET", "/fixture/")


@pytest.mark.parametrize("payload", [
    {"status": "failed"},
    {"status": "ok", "detail": None},
    {"status": "ok", "detail": {"access": "JWT "}},
    {"status": "ok", "detail": {"access": "JWT invalid token"}},
])
async def test_portal_rejects_malformed_authentication(payload):
    api = UfanetApi(SimpleNamespace(), "fixture", "synthetic")
    with pytest.raises(UfanetResponseError):
        await api.async_login_billing_portal(_WebSession([_Response(200, payload)]))


async def test_failed_cookie_setup_is_sanitized(hass, monkeypatch):
    api = UfanetApi(SimpleNamespace(), "fixture", "synthetic")
    api.async_get_billing_contracts = AsyncMock(return_value=[])
    session = _WebSession([_Response(503, {})])
    monkeypatch.setattr(billing_history.aiohttp, "ClientSession", lambda **kwargs: session)
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    with pytest.raises(HomeAssistantError, match="Unable to load Ufanet balance history"):
        await hass.services.async_call(
            DOMAIN, "get_billing_history", {}, blocking=True, return_response=True
        )
    assert len(session.calls) == 1


async def test_partial_history_is_retried_and_not_cached(monkeypatch):
    api = UfanetApi(SimpleNamespace(), "fixture", "synthetic")
    balance_cache.configure_billing_cache(api, {})
    assert balance_cache.cache_limits(api) == (1800, 86400)
    api.async_get_billing_contracts = AsyncMock(return_value=[])
    fetch = AsyncMock(side_effect=[{"complete": False}, {"complete": True}])
    monkeypatch.setattr(billing_history, "_fetch", fetch)
    assert not (await billing_history._history(api, NOW, 1))["complete"]
    assert (await billing_history._history(api, NOW, 1))["complete"]
    assert fetch.await_count == 2


async def test_parallel_forced_requests_share_one_inflight_read():
    api = UfanetApi(SimpleNamespace(), "fixture", "synthetic")
    async def probe():
        await asyncio.sleep(0)
        return [{"title": "Test", "balance": 0}]

    api.async_get_billing_contracts = AsyncMock(side_effect=probe)
    snapshots = await asyncio.gather(*(balance_cache.balance_snapshot(api, True) for _ in range(3)))
    api.async_get_billing_contracts.assert_awaited_once()
    assert all(snapshot["generation"] == 1 for snapshot in snapshots)


@pytest.mark.parametrize("status", [200, 403])
async def test_history_portal_denial_is_separate_from_account_authentication(hass, monkeypatch, status):
    api = UfanetApi(SimpleNamespace(), "fixture", "synthetic")
    api._access_token = "test-token"
    api.async_get_billing_contracts = AsyncMock(return_value=[])
    session = _WebSession([_Response(307, {}), _Response(status, {"status": "error"})])
    monkeypatch.setattr(billing_history.aiohttp, "ClientSession", lambda **kwargs: session)
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    response = await hass.services.async_call(
        DOMAIN, "get_billing_history", {}, blocking=True, return_response=True
    )
    assert response == {"complete": False, "unavailable_reason": "portal_login"}
    assert api.access_token == "test-token"
    assert len(session.calls) == 2
