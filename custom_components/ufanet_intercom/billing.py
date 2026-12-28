"""Ufanet contracts, SmartMoney invoices and daily payment reminders."""

from __future__ import annotations

import asyncio
from asyncio import sleep
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import logging
from time import time
from typing import Any
from urllib.parse import urlsplit

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.storage import Store

from .account_services import optional_account_date, resolve_account
from .api import UfanetApi, UfanetApiError, UfanetConnectionError, UfanetResponseError
from .const import DOMAIN
from .balance_cache import BILLING_SCHEMA, balance_snapshot
from .contract_details import async_setup_contract_details_service
from .billing_history import async_setup_billing_history_service

SERVICE_GET_BILLING = "get_billing"
_PAYMENT_PORTAL = "https://my.ufanet.ru/login"
_PAYMENT_HOST = "pay.tbank.ru"
_UNPAID_INVOICE_STATUSES = {"in_progress", "failed"}
_INVOICE_STATUSES = _UNPAID_INVOICE_STATUSES | {"executed"}
_BILLING_CHECK_INTERVAL = 24 * 60 * 60
_BILLING_RETRY_INTERVAL = 30 * 60
_BILLING_MAX_PAGES = 100
_LOGGER = logging.getLogger(__name__)


def _money(value: Any) -> str | None:
    """Keep the upstream decimal value without binary float arithmetic."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return str(amount) if amount.is_finite() else None


def _checkout_url(value: Any) -> str | None:
    """Accept an existing hosted checkout link from the supported provider."""
    if not isinstance(value, str) or any(
        char.isspace() or char == "\\" for char in value
    ):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    if url.scheme == "https" and url.netloc == _PAYMENT_HOST and url.path.startswith("/"):
        return value
    return None


def _contracts(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, list):
        raise UfanetResponseError("Unexpected Ufanet contract response")
    return [
        {"title": item["title"], "balance": _money(item.get("balance"))}
        for item in payload
        if isinstance(item, dict) and isinstance(item.get("title"), str) and item["title"]
    ]


def _invoice_rows(payload: Any) -> tuple[list[Any], bool]:
    if not isinstance(payload, dict) or not isinstance(rows := payload.get("results"), list):
        raise UfanetResponseError("Unexpected Ufanet invoice response")
    return rows, bool(payload.get("next"))


def _invoice_status(row: dict[str, Any]) -> str | None:
    value = row.get("status")
    return value.lower() if isinstance(value, str) else None


def _invoice_page(payload: Any) -> tuple[list[dict[str, Any]], bool]:
    rows, has_more = _invoice_rows(payload)
    invoices = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        status = _invoice_status(row)
        invoices.append(
            {
                "name": row["name"] if isinstance(row.get("name"), str) else None,
                "amount": _money(row.get("amount")),
                "status": status if status in _INVOICE_STATUSES else "unknown",
                "created_at": optional_account_date(row.get("created_at")),
                "paid_at": optional_account_date(row.get("payed_at")),
                "block_date": optional_account_date(row.get("block_date")),
                "checkout_url": (
                    _checkout_url(row.get("payment_url")) if status == "in_progress" else None
                ),
            }
        )
    return invoices, has_more


async def _async_has_unpaid_invoices(api: UfanetApi) -> bool:
    """Scan invoice pages until an unpaid invoice or the end of the list."""
    for page in range(1, _BILLING_MAX_PAGES + 1):
        rows, has_more = _invoice_rows(await api.async_get_billing_invoices(page))
        if any(isinstance(row, dict) and _invoice_status(row) in _UNPAID_INVOICE_STATUSES for row in rows):
            return True
        if not has_more:
            return False
    raise UfanetResponseError("Ufanet invoice pagination limit exceeded")


def _billing_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.billing.{entry_id}", private=True, atomic_writes=True)


def _sync_unpaid_reminder(hass: HomeAssistant, entry_id: str, unpaid: bool) -> None:
    notification_id = f"{DOMAIN}_billing_{entry_id}"
    if unpaid:
        persistent_notification.async_create(
            hass,
            "Обнаружены неоплаченные счета Уфанет. Подробности во вкладке «Счета».",
            title="Счета Уфанет",
            notification_id=notification_id,
        )
    else:
        persistent_notification.async_dismiss(hass, notification_id)


def _is_transient_billing_error(err: UfanetApiError) -> bool:
    if not isinstance(err, UfanetConnectionError):
        return False
    status = err.http_status
    return status is None or status in (408, 429) or status >= 500


async def async_monitor_billing(hass: HomeAssistant, entry_id: str, api: UfanetApi) -> None:
    """Persist daily checks and allow one retry after a transient failure."""
    store = _billing_store(hass, entry_id)
    state = await store.async_load() or {"last_attempt": 0.0, "unpaid": False}
    if state["unpaid"] or "last_success" in state:
        _sync_unpaid_reminder(hass, entry_id, state["unpaid"])

    while True:
        retry_at = state.get("retry_at")
        due_at = retry_at if retry_at is not None else (
            max(state["last_attempt"], state.get("last_success", 0.0)) + _BILLING_CHECK_INTERVAL
        )
        await sleep(max(0, due_at - time()))
        started = time()
        state["last_attempt"] = started
        if retry_at is None:
            # A reload during the daily request can still recover on this retry.
            state["retry_at"] = started + _BILLING_RETRY_INTERVAL
        else:
            state.pop("retry_at")
        await store.async_save(state)
        try:
            unpaid = await _async_has_unpaid_invoices(api)
        except UfanetApiError as err:
            _LOGGER.debug("Unable to check Ufanet invoices (%s)", type(err).__name__)
            if retry_at is None:
                if _is_transient_billing_error(err):
                    state["retry_at"] = time() + _BILLING_RETRY_INTERVAL
                else:
                    state.pop("retry_at")
                await store.async_save(state)
            continue

        state.pop("retry_at", None)
        state["unpaid"] = unpaid
        state["last_success"] = time()
        await store.async_save(state)
        _sync_unpaid_reminder(hass, entry_id, unpaid)


async def async_remove_billing_state(hass: HomeAssistant, entry_id: str) -> None:
    """Remove saved billing state and the reminder when the account is removed."""
    await _billing_store(hass, entry_id).async_remove()
    _sync_unpaid_reminder(hass, entry_id, False)


async def _async_contracts(api: UfanetApi, force=False) -> dict[str, Any] | None:
    try:
        return await balance_snapshot(api, force)
    except UfanetApiError:
        return None


async def _async_invoices(
    api: UfanetApi, page: int, include: bool
) -> tuple[list[dict[str, Any]] | None, bool]:
    if not include:
        return None, False
    try:
        return _invoice_page(await api.async_get_billing_invoices(page))
    except UfanetApiError:
        return None, False


def async_setup_billing_service(hass: HomeAssistant) -> None:
    """Expose financial data only on request through an admin service."""
    async def async_get_billing(call: ServiceCall) -> ServiceResponse:
        entry_id, api = resolve_account(hass, call)
        page = call.data["page"]
        snapshot, (invoices, has_more), state = await asyncio.gather(
            _async_contracts(api, call.data["force"]),
            _async_invoices(api, page, call.data["include_invoices"]),
            _billing_store(hass, entry_id).async_load(),
        )
        last_success = (state or {}).get("last_success")
        return {
            "contracts": snapshot["contracts"] if snapshot else None,
            "invoices": invoices,
            "page": page,
            "has_more": has_more,
            "payment_portal": _PAYMENT_PORTAL,
            "last_success": (
                datetime.fromtimestamp(last_success, UTC).isoformat()
                if last_success is not None else None
            ),
        }

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_GET_BILLING,
        async_get_billing,
        schema=BILLING_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )

    async_setup_contract_details_service(hass)
    async_setup_billing_history_service(hass)
