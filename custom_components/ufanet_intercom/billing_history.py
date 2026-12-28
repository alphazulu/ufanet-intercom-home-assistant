"""Read-only, on-demand Ufanet balance history for HA administrators."""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import re
from time import monotonic
from typing import Any
from weakref import WeakKeyDictionary
from homeassistant.util import dt as dt_util

import aiohttp
import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers import config_validation as cv

from .account_services import resolve_account
from .contract_details import _index
from .api import BILLING_PORTAL, UfanetApi, UfanetApiError, UfanetPortalAuthError
from .const import DOMAIN
from .balance_cache import balance_snapshot, cache_limits

_INDEX = "/contract_info/get_all_contract/"
_HEADERS = {"AppKey": "VHCOMpfkso3Ke2YQNOT7", "Accept-Language": "ru", "Accept": "application/json"}
_CACHE = WeakKeyDictionary()
_LOCKS = WeakKeyDictionary()
_SCHEMA = vol.Schema(
    {
        vol.Optional("config_entry_id"): cv.string,
        vol.Optional("device_id"): cv.string,
        vol.Optional("force", default=False): cv.boolean,
        vol.Optional("months", default=12): vol.All(vol.Coerce(int), vol.Range(min=1, max=12)),
    }
)
_KINDS = {
    "charge": "Списание",
    "account": "Начисление",
    "payment": "Пополнение",
    "payback": "Возврат",
}
_ZERO = Decimal(0)
_MAX_RESPONSE_BYTES = 8_000_000


class HistoryError(Exception):
    """Sanitized failure, without secrets or upstream body."""


def _amount(raw):
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise HistoryError("Unexpected amount")
    try:
        n = Decimal(str(raw))
        if (
            not n.is_finite()
            or n.copy_abs() > Decimal("1000000000")
            or n != n.quantize(Decimal("0.01"))
        ):
            raise HistoryError("Unexpected amount")
        return n
    except InvalidOperation:
        raise HistoryError("Unexpected amount") from None


def _range(now, months):
    absolute = now.year * 12 + now.month - 1
    keys = [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(absolute - months + 1, absolute + 1)]
    start = datetime.fromisoformat(keys[0] + "-01T00:00:00").replace(tzinfo=now.tzinfo)
    return keys, int(start.timestamp()), int(now.timestamp())


def _totals():
    return {"charges": _ZERO, "payments": _ZERO, "refunds": _ZERO}


def _strtotals(d):
    return {k: str(v.quantize(Decimal("0.01"))) for k, v in d.items()}


def _normalize(payload, item, keys):
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        raise HistoryError("History unavailable")
    detail = payload.get("detail")
    if (
        not isinstance(detail, dict)
        or detail.get("code") != 200
        or not isinstance(detail.get("balance_detail"), dict)
    ):
        raise HistoryError("Unexpected history")
    data = detail["balance_detail"]
    result = {}
    total = _totals()
    for month in keys:
        if month not in data:
            continue
        rows = data[month]
        if not isinstance(rows, list) or len(rows) > 5000:
            raise HistoryError("Unexpected monthly history")
        amounts = _totals()
        ops = []
        snapshots = {}
        for row in rows:
            if not isinstance(row, dict):
                raise HistoryError("Unexpected operation")
            typ = row.get("type")
            amount = _amount(row.get("sum"))
            if typ in ("start_month", "end_month"):
                if typ in snapshots:
                    raise HistoryError("Duplicate balance snapshot")
                snapshots[typ] = str(amount)
                continue
            if not isinstance(typ, str) or typ not in _KINDS or amount < 0:
                raise HistoryError("Unknown operation type")
            dt = row.get("date")
            if type(dt) not in (int, float) or not 946684800000 <= dt < 4102444800000:
                raise HistoryError("Unexpected operation date")
            kind = (
                "charges"
                if typ in ("charge", "account")
                else "payments"
                if typ == "payment"
                else "refunds"
            )
            amounts[kind] += amount
            title = _KINDS[typ]
            if kind == "charges":
                raw = row.get("typeTitle")
                # No free-form comments, receipt links, payment metadata or identifiers.
                if (
                    isinstance(raw, str)
                    and 0 < len(raw) <= 100
                    and not re.search(r"[0-9]{5,}|@|https?://", raw, re.I)
                ):
                    title = raw
            ops.append({"type": typ, "date": int(dt), "sum": str(amount), "title": title})
        for k in total:
            total[k] += amounts[k]
        result[month] = {
            **_strtotals(amounts),
            "opening": snapshots.get("start_month"),
            "closing": snapshots.get("end_month"),
            "operations": sorted(ops, key=lambda x: x["date"], reverse=True),
        }
    return {
        "title": item["title"],
        "address": item["address"],
        "available": True,
        "months": result,
        **_strtotals(total),
    }


async def _json(session, method, path, **kwargs):
    async with session.request(
        method, BILLING_PORTAL + path, allow_redirects=False, **kwargs
    ) as response:
        if response.status != 200:
            raise HistoryError("Ufanet web request failed")
        if response.content_length and response.content_length > _MAX_RESPONSE_BYTES:
            raise HistoryError("History response too large")
        body = bytearray()
        async for part in response.content.iter_chunked(65536):
            if len(body) + len(part) > _MAX_RESPONSE_BYTES:
                raise HistoryError("History response too large")
            body.extend(part)
        return json.loads(body)


async def _fetch(api: UfanetApi, keys: list[str], start: int, end: int) -> dict[str, Any]:
    rows = []
    timeout = aiohttp.ClientTimeout(total=25)
    async with aiohttp.ClientSession(
        timeout=timeout, headers=_HEADERS, cookie_jar=aiohttp.CookieJar()
    ) as session:
        # Ordinary first-party session cookie. Never forward credentials or JWT on redirects.
        async with session.get(BILLING_PORTAL + _INDEX, allow_redirects=False) as response:
            if response.status not in (200, 307, 401):
                raise HistoryError("Ufanet session unavailable")
        token = await api.async_login_billing_portal(session)
        headers = {"Authorization": "JWT " + token}
        index = _index(await _json(session, "GET", _INDEX, headers=headers))
        for item in index:
            try:
                payload = await _json(
                    session,
                    "GET",
                    "/service_management/get_balance_detail/",
                    headers=headers,
                    params={
                        "contract_id": item["contract_id"],
                        "billing_id": item["billing_id"],
                        "date_from": start,
                        "date_to": end,
                        "count_months": len(keys),
                    },
                )
                rows.append(_normalize(payload, item, keys))
            except (HistoryError, aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                rows.append(
                    {
                        "title": item["title"],
                        "address": item["address"],
                        "available": False,
                        "months": {},
                    }
                )
    monthly = {}
    total = _totals()
    for month in keys:
        sums = _totals()
        count = 0
        for row in rows:
            data = row["months"].get(month)
            if data is None:
                continue
            count += 1
            for k in sums:
                sums[k] += _amount(data[k])
        for k in total:
            total[k] += sums[k]
        monthly[month] = {
            **(_strtotals(sums) if count else {k: None for k in sums}),
            "contracts": count,
        }
    return {
        "contracts": rows,
        "months": monthly,
        "total": _strtotals(total),
        "complete": bool(rows) and all(row["available"] for row in rows),
        "checked_at": end,
    }


async def _history(api, now, months, force=False):
    keys, start, end = _range(now, months)
    lock = _LOCKS.setdefault(api, asyncio.Lock())
    async with lock:
        snapshot = await balance_snapshot(api, force)
        cached = _CACHE.get(api)
        if (
            not force
            and cached
            and cached[0] == tuple(keys)
            and cached[1] == snapshot["generation"]
            and monotonic() - cached[2] < cache_limits(api)[1]
        ):
            return {**cached[3], "balance_checked_at": snapshot["checked_at"], "cached": True}
        data = await _fetch(api, keys, start, end)
        if data["complete"]:
            _CACHE[api] = (tuple(keys), snapshot["generation"], monotonic(), data)
        return {**data, "balance_checked_at": snapshot["checked_at"], "cached": False}


def async_setup_billing_history_service(hass: HomeAssistant) -> None:
    async def get_billing_history(call: ServiceCall) -> ServiceResponse:
        _, api = resolve_account(hass, call)
        try:
            now = dt_util.now()
            return await _history(api, now, call.data["months"], call.data.get("force", False))
        except UfanetPortalAuthError:
            return {"complete": False, "unavailable_reason": "portal_login"}
        except (
            HistoryError,
            UfanetApiError,
            aiohttp.ClientError,
            asyncio.TimeoutError,
            ValueError,
        ):
            raise HomeAssistantError("Unable to load Ufanet balance history") from None

    async_register_admin_service(
        hass,
        DOMAIN,
        "get_billing_history",
        get_billing_history,
        schema=_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
