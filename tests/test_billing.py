"""Verify the account and invoice response, including the admin boundary."""

import json
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from homeassistant.auth.const import GROUP_ID_ADMIN, GROUP_ID_USER
from homeassistant.core import Context
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom import billing
from custom_components.ufanet_intercom.api import UfanetApi, UfanetConnectionError, UfanetResponseError
from custom_components.ufanet_intercom.billing import _checkout_url, async_setup_billing_service
from custom_components.ufanet_intercom.const import DOMAIN

_PORTAL = "https://my.ufanet.ru/login"
_CHECKOUT = "https://pay.tbank.ru/test-checkout"


@pytest.fixture
def api():
    session = SimpleNamespace(request=AsyncMock())
    api = UfanetApi(session, "contract", "password")
    api._access_token = "test-jwt"
    return api


def _http_response(payload, status=200):
    return SimpleNamespace(status=status, text=AsyncMock(return_value=json.dumps(payload)))


async def _call(hass, user=None, **data):
    return await hass.services.async_call(
        DOMAIN, "get_billing", data, blocking=True, return_response=True,
        context=Context(user_id=user.id) if user else Context(),
    )


async def test_real_wire_shape_is_filtered_for_admin(hass, api):
    admin = await hass.auth.async_create_user("Admin", group_ids=[GROUP_ID_ADMIN])
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    api._session.request.side_effect = [
        _http_response([
            {"title": "Account", "balance": "-20.07", "phone": "private", "id": 123},
            {"title": "Other account", "balance": 0},
            {"title": "Unavailable", "balance": None},
            {"title": "Unknown value", "balance": "NaN"},
            {"title": "Incomplete value", "balance": "unknown"},
            {"title": "", "balance": True},
            {"title": 14, "balance": True},
            None,
        ]),
        _http_response({
            "next": "https://example.invalid/do-not-follow",
            "results": [
                {
                    "id": 1001, "name": "Third party services", "amount": "125.50",
                    "status": "executed", "created_at": "2026-10-02 12:31:10+0300",
                    "payed_at": "2026-10-03 14:31:10+0300",
                    "block_date": "2026-11-02", "payment_url": _CHECKOUT,
                    "address": "private", "payer": "private", "transaction_id": "private",
                },
                {"name": "Pending", "amount": 36.5, "status": "IN_PROGRESS", "payment_url": _CHECKOUT},
                {"amount": True, "status": None, "created_at": "invalid"},
                None,
            ],
        }),
    ]

    result = await _call(hass, admin, config_entry_id="entry", page=2)
    assert result == {
        "contracts": [
            {"title": "Account", "balance": "-20.07"},
            {"title": "Other account", "balance": "0"},
            {"title": "Unavailable", "balance": None},
            {"title": "Unknown value", "balance": None},
            {"title": "Incomplete value", "balance": None},
        ],
        "invoices": [
            {
                "name": "Third party services", "amount": "125.50", "status": "executed",
                "created_at": "2026-10-02T12:31:10+03:00",
                "paid_at": "2026-10-03T14:31:10+03:00",
                "block_date": "2026-11-02T00:00:00", "checkout_url": None,
            },
            {
                "name": "Pending", "amount": "36.5", "status": "in_progress",
                "created_at": None, "paid_at": None, "block_date": None, "checkout_url": _CHECKOUT,
            },
            {
                "name": None, "amount": None, "status": "unknown",
                "created_at": None, "paid_at": None, "block_date": None, "checkout_url": None,
            },
        ],
        "page": 2, "has_more": True, "payment_portal": _PORTAL,
    }

    contract_call, invoice_call = api._session.request.await_args_list
    assert contract_call.args == ("GET", "https://dom.ufanet.ru/api/v0/contract/")
    assert invoice_call.args == ("GET", "https://smartmoney.ufanet.ru/api/v1/invoices/")
    assert invoice_call.kwargs["params"] == {"page": 2}
    assert all(call.kwargs["headers"]["Authorization"] == "JWT test-jwt"
               for call in (contract_call, invoice_call))


async def test_non_admin_cannot_fetch_billing(hass, api):
    await hass.auth.async_create_user("Owner", group_ids=[GROUP_ID_ADMIN])
    normal_user = await hass.auth.async_create_user("User", group_ids=[GROUP_ID_USER])
    assert not normal_user.is_admin
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    with pytest.raises(Unauthorized):
        await _call(hass, normal_user)
    api._session.request.assert_not_awaited()


async def test_ambiguous_or_missing_account_never_makes_provider_calls(hass, api):
    async_setup_billing_service(hass)
    with pytest.raises(ServiceValidationError, match="No matching"):
        await _call(hass)
    hass.data[DOMAIN] = {"a": {"api": api}, "b": {"api": api}, "other": None, "empty": {}}
    with pytest.raises(ServiceValidationError, match="Select a Ufanet account"):
        await _call(hass)
    with pytest.raises(ServiceValidationError, match="No matching"):
        await _call(hass, config_entry_id="unknown")
    api._session.request.assert_not_awaited()


@pytest.mark.parametrize(("contracts", "bills", "expected"), [
    ({}, {"results": []}, (None, [])),
    ([], {"results": None}, ([], None)),
    ([], [], ([], None)),
])
async def test_empty_and_unavailable_sections_are_distinct(hass, api, contracts, bills, expected):
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    api._session.request.side_effect = [_http_response(contracts), _http_response(bills)]
    result = await _call(hass)
    assert (result["contracts"], result["invoices"]) == expected
    assert result["page"] == 1
    assert not result["has_more"]
    assert result["payment_portal"] == _PORTAL


async def test_billing_from_intercom_card_uses_that_devices_account(hass, api):
    entry = MockConfigEntry(domain=DOMAIN, title="Selected Ufanet account")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "fixture-intercom")},
    )
    other_api = UfanetApi(SimpleNamespace(request=AsyncMock()), "other", "password")
    hass.data[DOMAIN] = {
        entry.entry_id: {"api": api},
        "other-entry": {"api": other_api},
    }
    async_setup_billing_service(hass)
    api._session.request.side_effect = [
        _http_response([{"title": "Account", "balance": "34"}]),
        _http_response({"results": []}),
    ]
    assert (await _call(hass, device_id=device.id))["contracts"] == [
        {"title": "Account", "balance": "34"}
    ]
    with pytest.raises(ServiceValidationError, match="No matching"):
        await _call(hass, device_id=device.id, config_entry_id="other-entry")
    with pytest.raises(ServiceValidationError, match="not found"):
        await _call(hass, device_id="missing")
    other_api._session.request.assert_not_awaited()


async def test_invoice_forbidden_keeps_existing_access_token(api):
    api._session.request.return_value = _http_response({}, status=403)
    with pytest.raises(UfanetConnectionError):
        await api.async_get_billing_invoices(1)
    assert api.access_token == "test-jwt"
    api._session.request.assert_awaited_once()


@pytest.mark.parametrize("value", [
    None, "https://[bad", "http://pay.tbank.ru/a", "https://pay.tbank.ru",
    "https://pay.tbank.ru@other.invalid/a", "https://pay.tbank.ru\\@other.invalid/a",
    "https://pay.tbank.ru.other.invalid/a", " javascript:alert(1)",
])
def test_unknown_checkout_destinations_are_ignored(value):
    assert _checkout_url(value) is None


async def test_daily_check_scans_pages_and_uses_one_reminder(hass, monkeypatch):
    clock = 1_000_000.0
    waits = []
    saved = []

    async def sleep(seconds):
        nonlocal clock
        waits.append(seconds)
        if len(waits) == 4:
            raise asyncio.CancelledError
        clock += seconds

    async def save(state):
        saved.append(state.copy())

    store = Mock(async_load=AsyncMock(return_value=None), async_save=AsyncMock(side_effect=save))
    api = Mock(async_get_billing_invoices=AsyncMock(side_effect=[
        {"results": [None, {"status": "executed"}], "next": "page2"},
        {"results": [{"status": "FAILED"}], "next": None},
        UfanetConnectionError("private response"),
        {"results": [{"status": "executed"}], "next": None},
    ]))
    create, dismiss = Mock(), Mock()
    monkeypatch.setattr(billing, "_billing_store", Mock(return_value=store))
    monkeypatch.setattr(billing, "time", lambda: clock)
    monkeypatch.setattr(billing, "sleep", sleep)
    monkeypatch.setattr(billing.persistent_notification, "async_create", create)
    monkeypatch.setattr(billing.persistent_notification, "async_dismiss", dismiss)

    with pytest.raises(asyncio.CancelledError):
        await billing.async_monitor_billing(hass, "entry", api)

    assert waits == [0, 86400, 86400, 86400]
    assert api.async_get_billing_invoices.await_args_list == [call(1), call(2), call(1), call(1)]
    assert saved == [
        {"last_attempt": 1_000_000.0, "unpaid": False},
        {"last_attempt": 1_000_000.0, "last_success": 1_000_000.0, "unpaid": True},
        {"last_attempt": 1_086_400.0, "last_success": 1_000_000.0, "unpaid": True},
        {"last_attempt": 1_172_800.0, "last_success": 1_000_000.0, "unpaid": True},
        {"last_attempt": 1_172_800.0, "last_success": 1_172_800.0, "unpaid": False},
    ]
    create.assert_called_once()
    assert create.call_args.kwargs["notification_id"] == f"{DOMAIN}_billing_entry"
    dismiss.assert_called_once_with(hass, f"{DOMAIN}_billing_entry")


async def test_restart_restores_reminder_without_requerying(hass, monkeypatch):
    store = Mock(async_load=AsyncMock(return_value={"last_attempt": 1_000_000.0, "unpaid": True}))
    sleep = AsyncMock(side_effect=asyncio.CancelledError)
    create = Mock()
    api = Mock(async_get_billing_invoices=AsyncMock())
    monkeypatch.setattr(billing, "_billing_store", Mock(return_value=store))
    monkeypatch.setattr(billing, "time", lambda: 1_000_060.0)
    monkeypatch.setattr(billing, "sleep", sleep)
    monkeypatch.setattr(billing.persistent_notification, "async_create", create)

    with pytest.raises(asyncio.CancelledError):
        await billing.async_monitor_billing(hass, "entry", api)

    sleep.assert_awaited_once_with(86340)
    create.assert_called_once()
    api.async_get_billing_invoices.assert_not_awaited()


async def test_daily_check_reports_incomplete_pagination(monkeypatch):
    api = Mock(async_get_billing_invoices=AsyncMock(
        return_value={"results": [{"status": "executed"}], "next": "more"},
    ))
    monkeypatch.setattr(billing, "_BILLING_MAX_PAGES", 2)
    with pytest.raises(UfanetResponseError, match="pagination limit"):
        await billing._async_has_unpaid_invoices(api)
    assert api.async_get_billing_invoices.await_args_list == [call(1), call(2)]
