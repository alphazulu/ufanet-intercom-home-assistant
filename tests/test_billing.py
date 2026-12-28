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
        "page": 2, "has_more": True, "payment_portal": _PORTAL, "last_success": None,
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
    await billing._billing_store(hass, entry.entry_id).async_save({"last_success": 3600})
    async_setup_billing_service(hass)
    api._session.request.side_effect = [
        _http_response([{"title": "Account", "balance": "34"}]),
        _http_response({"results": []}),
    ]
    result = await _call(hass, device_id=device.id)
    assert result["contracts"] == [
        {"title": "Account", "balance": "34"}
    ]
    assert result["last_success"] == "1970-01-01T01:00:00+00:00"
    with pytest.raises(ServiceValidationError, match="No matching"):
        await _call(hass, device_id=device.id, config_entry_id="other-entry")
    with pytest.raises(ServiceValidationError, match="not found"):
        await _call(hass, device_id="missing")
    other_api._session.request.assert_not_awaited()


async def test_invoice_forbidden_keeps_existing_access_token(api):
    api._session.request.return_value = _http_response({}, status=403)
    with pytest.raises(UfanetConnectionError) as error:
        await api.async_get_billing_invoices(1)
    assert error.value.http_status == 403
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

    responses = iter([
        {"results": [None, {"status": "executed"}], "next": "page2"},
        {"results": [{"status": "FAILED"}], "next": None},
        UfanetConnectionError("private response"),
        {"results": [{"status": "executed"}], "next": None},
    ])

    async def get_invoices(_page):
        nonlocal clock
        response = next(responses)
        if isinstance(response, UfanetConnectionError):
            clock += 45
            raise response
        return response

    store = Mock(async_load=AsyncMock(return_value=None), async_save=AsyncMock(side_effect=save))
    api = Mock(async_get_billing_invoices=AsyncMock(side_effect=get_invoices))
    create, dismiss = Mock(), Mock()
    monkeypatch.setattr(billing, "_billing_store", Mock(return_value=store))
    monkeypatch.setattr(billing, "time", lambda: clock)
    monkeypatch.setattr(billing, "sleep", sleep)
    monkeypatch.setattr(billing.persistent_notification, "async_create", create)
    monkeypatch.setattr(billing.persistent_notification, "async_dismiss", dismiss)

    with pytest.raises(asyncio.CancelledError):
        await billing.async_monitor_billing(hass, "entry", api)

    assert waits == [0, 86400, 1800, 86400]
    assert api.async_get_billing_invoices.await_args_list == [call(1), call(2), call(1), call(1)]
    assert saved == [
        {"last_attempt": 1_000_000.0, "retry_at": 1_001_800.0, "unpaid": False},
        {"last_attempt": 1_000_000.0, "last_success": 1_000_000.0, "unpaid": True},
        {"last_attempt": 1_086_400.0, "last_success": 1_000_000.0, "retry_at": 1_088_200.0, "unpaid": True},
        {"last_attempt": 1_086_400.0, "last_success": 1_000_000.0, "retry_at": 1_088_245.0, "unpaid": True},
        {"last_attempt": 1_088_245.0, "last_success": 1_000_000.0, "unpaid": True},
        {"last_attempt": 1_088_245.0, "last_success": 1_088_245.0, "unpaid": False},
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


async def test_restart_keeps_one_retry_and_unpaid_reminder(hass, monkeypatch):
    clock = 1_087_000.0
    waits = []

    async def sleep(seconds):
        nonlocal clock
        waits.append(seconds)
        if len(waits) == 2:
            raise asyncio.CancelledError
        clock += seconds

    store = Mock(
        async_load=AsyncMock(return_value={
            "last_attempt": 1_086_400.0, "last_success": 1_000_000.0,
            "retry_at": 1_088_200.0, "unpaid": True,
        }),
        async_save=AsyncMock(),
    )
    api = Mock(async_get_billing_invoices=AsyncMock(
        side_effect=UfanetConnectionError("Unavailable", http_status=503),
    ))
    create, dismiss = Mock(), Mock()
    monkeypatch.setattr(billing, "_billing_store", Mock(return_value=store))
    monkeypatch.setattr(billing, "time", lambda: clock)
    monkeypatch.setattr(billing, "sleep", sleep)
    monkeypatch.setattr(billing.persistent_notification, "async_create", create)
    monkeypatch.setattr(billing.persistent_notification, "async_dismiss", dismiss)

    with pytest.raises(asyncio.CancelledError):
        await billing.async_monitor_billing(hass, "entry", api)

    assert waits == [1200, 86400]
    store.async_save.assert_awaited_once_with({
        "last_attempt": 1_088_200.0, "last_success": 1_000_000.0, "unpaid": True,
    })
    api.async_get_billing_invoices.assert_awaited_once_with(1)
    create.assert_called_once()
    dismiss.assert_not_called()


async def test_permanent_failure_keeps_daily_cadence_after_restart(hass, monkeypatch):
    clock = 1_000_060.0
    waits = []

    async def sleep(seconds):
        nonlocal clock
        waits.append(seconds)
        if len(waits) == 2:
            raise asyncio.CancelledError
        clock += seconds

    store = Mock(
        async_load=AsyncMock(return_value={
            "last_attempt": 1_000_000.0, "last_success": 1_000_020.0, "unpaid": False,
        }),
        async_save=AsyncMock(),
    )
    api = Mock(async_get_billing_invoices=AsyncMock(
        side_effect=UfanetConnectionError("Forbidden", http_status=403),
    ))
    dismiss = Mock()
    monkeypatch.setattr(billing, "_billing_store", Mock(return_value=store))
    monkeypatch.setattr(billing, "time", lambda: clock)
    monkeypatch.setattr(billing, "sleep", sleep)
    monkeypatch.setattr(billing.persistent_notification, "async_dismiss", dismiss)

    with pytest.raises(asyncio.CancelledError):
        await billing.async_monitor_billing(hass, "entry", api)

    assert waits == [86360, 86400]
    assert store.async_save.await_args.args[0] == {
        "last_attempt": 1_086_420.0, "last_success": 1_000_020.0, "unpaid": False,
    }
    api.async_get_billing_invoices.assert_awaited_once_with(1)
    dismiss.assert_called_once()


@pytest.mark.parametrize(("error", "retry"), [
    (UfanetConnectionError("Network error"), True),
    (UfanetConnectionError("Rate limiting", http_status=429), True),
    (UfanetConnectionError("Unavailable", http_status=503), True),
    (UfanetConnectionError("Forbidden", http_status=403), False),
    (UfanetResponseError("Unexpected response"), False),
])
def test_billing_retry_is_limited_to_transient_failures(error, retry):
    assert billing._is_transient_billing_error(error) is retry


async def test_manual_refresh_bypasses_cached_balance_and_skips_optional_invoices(hass, api):
    hass.data[DOMAIN] = {"entry": {"api": api}}
    async_setup_billing_service(hass)
    api.async_get_billing_contracts = AsyncMock(side_effect=[
        [{"title": "Account", "balance": "5"}],
        [{"title": "Account", "balance": "13"}],
    ])
    api.async_get_billing_invoices = AsyncMock()
    first = await _call(hass, include_invoices=False)
    assert first["contracts"][0]["balance"] == "5"
    assert (await _call(hass, include_invoices=False))["contracts"] == first["contracts"]
    refreshed = await _call(hass, include_invoices=False, force=True)
    assert refreshed["contracts"][0]["balance"] == "13"
    assert refreshed["invoices"] is None and not refreshed["has_more"]
    assert api.async_get_billing_contracts.await_count == 2
    api.async_get_billing_invoices.assert_not_awaited()
