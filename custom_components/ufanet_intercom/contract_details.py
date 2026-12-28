"""Read-only detailed billing for the authenticated Ufanet account."""

from __future__ import annotations

import asyncio
from datetime import datetime, tzinfo
from decimal import Decimal
import hashlib
import json
from time import monotonic, time
from typing import Any
from weakref import WeakKeyDictionary
from homeassistant.util import dt as dt_util

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.exceptions import HomeAssistantError

from .account_services import resolve_account, optional_account_date
from .balance_cache import CACHE_SCHEMA, balance_snapshot, cache_limits, decimal_amount, money
from .api import UfanetApi, UfanetApiError, UfanetConnectionError, UfanetResponseError
from .const import DOMAIN

_MAX_CONTRACTS = 50
_WINDOW = 3 * 86400
_CACHE: WeakKeyDictionary = WeakKeyDictionary()
_LOCKS: WeakKeyDictionary = WeakKeyDictionary()


def _text(value: Any) -> str | None:
    return value[:250] if isinstance(value, str) and value else None


def _timestamp(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if 946684800 <= value < 4102444800 else None


def _index(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        raise UfanetResponseError("Ufanet contract index unavailable")
    detail = payload.get("detail")
    if not isinstance(detail, dict):
        raise UfanetResponseError("Unexpected contract index")
    rows = []
    for group in ("contracts", "add_contracts"):
        values = detail.get(group)
        if not isinstance(values, list):
            raise UfanetResponseError("Unexpected contract list")
        rows.extend(values)
    result = {}
    for item in rows:
        if not isinstance(item, dict):
            raise UfanetResponseError("Unexpected contract item")
        title = _text(item.get("title"))
        cid, bid = item.get("contract_id"), item.get("billing_id")
        if (
            not title
            or isinstance(cid, bool)
            or not isinstance(cid, (int, str))
            or not isinstance(bid, (int, str))
            or isinstance(bid, bool)
        ):
            raise UfanetResponseError("Missing contract reference")
        reference = {
            "title": title,
            "address": _text(item.get("address")),
            "contract_id": cid,
            "billing_id": bid,
        }
        if title in result and result[title] != reference:
            raise UfanetResponseError("Ambiguous contract reference")
        result[title] = reference
    if len(result) > _MAX_CONTRACTS:
        raise UfanetResponseError("Contract list exceeds supported limit")
    return list(result.values())


def _normalize(payload: Any, item: dict[str, Any]) -> dict[str, Any]:
    if (
        not isinstance(payload, dict)
        or payload.get("status") != "ok"
        or not isinstance(payload.get("detail"), list)
    ):
        raise UfanetResponseError("Contract details unavailable")
    matches = [
        row
        for row in payload["detail"]
        if isinstance(row, dict) and row.get("contract_title") == item["title"]
    ]
    if len(matches) != 1:
        raise UfanetResponseError("Contract response mismatch")
    row = matches[0]
    balance, services = row.get("balance"), row.get("services")
    if not isinstance(balance, dict) or not isinstance(services, list):
        raise UfanetResponseError("Unexpected detailed contract")
    output = []
    for service in services:
        if not isinstance(service, dict):
            raise UfanetResponseError("Unexpected service")
        tariff = service.get("tariff")
        tariff = tariff if isinstance(tariff, dict) else {}
        code = service.get("service_status_code")
        code = code if type(code) is int else None
        name = _text(service.get("service_title_name")) or _text(service.get("service_title"))
        if not name or code is None:
            raise UfanetResponseError("Service status or name missing")
        output.append(
            {
                "name": name,
                "tariff": _text(tariff.get("title")),
                "speed": _text(tariff.get("speed")),
                "cost": money(service.get("cost")),
                "status": _text(service.get("service_status")),
                "status_code": code,
                "started": optional_account_date(service.get("date_from")),
                "period_end": _timestamp(service.get("period_end")),
            }
        )
    return {
        "title": item["title"],
        "address": item["address"],
        "balance": money(balance.get("output_saldo")),
        "recommended": money(balance.get("recommended")),
        "services": output,
        "available": True,
    }


def _alerts(contracts: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    alerts = []
    for contract in contracts:
        balance = decimal_amount(contract.get("balance"))
        recommended = decimal_amount(contract.get("recommended"))
        if not contract.get("available") or balance is None:
            continue
        due = []
        for svc in contract["services"]:
            cost = decimal_amount(svc.get("cost"))
            end, status = svc["period_end"], svc["status_code"]
            if cost is None or cost <= 0 or end is None:
                continue
            if status == 0 and now - _WINDOW <= end <= now + _WINDOW:
                due.append((svc, cost, "overdue" if end <= now else "soon"))
            elif (
                status == 2
                and now - _WINDOW <= end <= now
                and recommended is not None
                and recommended > 0
            ):
                due.append((svc, cost, "disabled"))
        if not due:
            continue
        required = sum((x[1] for x in due), Decimal(0))
        shortage = max(Decimal(0), required - balance)
        # Provider recommendation wins if positive; otherwise estimate only for
        # active paid periods actually ending within the warning window.
        if (recommended is None or recommended <= 0) and shortage <= 0:
            continue
        alerts.append(
            {
                "title": contract["title"],
                "address": contract["address"],
                "balance": contract["balance"],
                "recommended": contract["recommended"],
                "estimated_shortage": str(shortage),
                "services": [
                    {"name": svc["name"], "period_end": svc["period_end"], "state": level}
                    for svc, _cost, level in due
                ],
            }
        )
    return alerts


async def _fetch(api: UfanetApi) -> dict[str, Any]:
    index = _index(await api.async_get_contract_index())
    result = []
    for item in index:
        try:
            row = _normalize(
                await api.async_get_contract_detail(item["contract_id"], item["billing_id"]), item
            )
        except UfanetApiError:
            row = {
                "title": item["title"],
                "address": item["address"],
                "available": False,
                "balance": None,
                "recommended": None,
                "services": [],
            }
        result.append(row)
    return {
        "contracts": result,
        "complete": bool(result) and all(row["available"] for row in result),
    }


def _signature(alerts: list[dict[str, Any]], timezone: tzinfo) -> str:
    """Deduplicate by service, local due date and state, not provider seconds."""
    identity = sorted(
        (
            alert["title"],
            service["name"],
            datetime.fromtimestamp(service["period_end"], timezone).date().isoformat(),
            service["state"],
        )
        for alert in alerts
        for service in alert["services"]
    )
    return (
        hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
        if identity
        else ""
    )


async def _details(api: UfanetApi, timezone: tzinfo, force: bool = False) -> dict[str, Any]:
    lock = _LOCKS.setdefault(api, asyncio.Lock())
    async with lock:
        snapshot = await balance_snapshot(api, force)
        cached = _CACHE.get(api)
        hit = (
            not force
            and cached is not None
            and cached[0] == snapshot["generation"]
            and monotonic() - cached[1] < cache_limits(api)[1]
        )
        if hit:
            data, fetched_at = cached[2], cached[3]
        else:
            try:
                data = await _fetch(api)
            except UfanetConnectionError as err:
                if err.http_status != 403:
                    raise
                data = {
                    "complete": False,
                    "unavailable_reason": "contract_access",
                    "contracts": [
                        {**row, "available": False, "services": []}
                        for row in snapshot["contracts"]
                    ],
                }
            fetched_at = int(time())
            if data["complete"]:
                _CACHE[api] = (snapshot["generation"], monotonic(), data, fetched_at)
        alerts = _alerts(data["contracts"], time()) if data["complete"] else []
        return {
            **data,
            "alerts": alerts,
            "signature": _signature(alerts, timezone),
            "fetched_at": fetched_at,
            "balance_checked_at": snapshot["checked_at"],
            "cached": bool(hit),
        }


def async_setup_contract_details_service(hass: HomeAssistant) -> None:
    async def get_contract_details(call: ServiceCall) -> ServiceResponse:
        _, api = resolve_account(hass, call)
        try:
            return await _details(
                api, dt_util.get_default_time_zone(), call.data.get("force", False)
            )
        except UfanetApiError:
            raise HomeAssistantError("Unable to load Ufanet contract details") from None

    async_register_admin_service(
        hass,
        DOMAIN,
        "get_contract_details",
        get_contract_details,
        schema=CACHE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
