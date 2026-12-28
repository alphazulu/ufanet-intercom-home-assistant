"""Shared lightweight balance probe for on-demand billing data."""

from __future__ import annotations

import asyncio
from decimal import Decimal, InvalidOperation
from time import monotonic, time
from weakref import WeakKeyDictionary

import voluptuous as vol
from homeassistant.helpers import config_validation as cv

from .account_services import ACCOUNT_PAGE_SCHEMA
from .api import UfanetResponseError
from .const import (
    CONF_BILLING_PROBE_MINUTES,
    CONF_BILLING_CACHE_HOURS,
    DEFAULT_BILLING_PROBE_MINUTES,
    DEFAULT_BILLING_CACHE_HOURS,
    MIN_BILLING_PROBE_MINUTES,
    MAX_BILLING_PROBE_MINUTES,
    MIN_BILLING_CACHE_HOURS,
    MAX_BILLING_CACHE_HOURS,
)

PROBE_TTL = DEFAULT_BILLING_PROBE_MINUTES * 60
FULL_TTL = DEFAULT_BILLING_CACHE_HOURS * 3600
CACHE_SCHEMA = ACCOUNT_PAGE_SCHEMA.extend({vol.Optional("force", default=False): cv.boolean})
BILLING_SCHEMA = CACHE_SCHEMA.extend({vol.Optional("include_invoices", default=True): cv.boolean})
_CACHE = WeakKeyDictionary()
_LOCKS = WeakKeyDictionary()
_LIMITS = WeakKeyDictionary()


def _bounded(value, default, minimum, maximum):
    if type(value) is not int:
        return default
    return max(minimum, min(maximum, value))


def configure_billing_cache(api, options):
    """Set per-account limits on setup/reload, never persist billing records."""
    probe = (
        _bounded(
            options.get(CONF_BILLING_PROBE_MINUTES),
            DEFAULT_BILLING_PROBE_MINUTES,
            MIN_BILLING_PROBE_MINUTES,
            MAX_BILLING_PROBE_MINUTES,
        )
        * 60
    )
    full = (
        _bounded(
            options.get(CONF_BILLING_CACHE_HOURS),
            DEFAULT_BILLING_CACHE_HOURS,
            MIN_BILLING_CACHE_HOURS,
            MAX_BILLING_CACHE_HOURS,
        )
        * 3600
    )
    _LIMITS[api] = (min(probe, full), full)


def cache_limits(api):
    """Return the configured (lightweight probe, full cache) lifetimes in seconds."""
    return _LIMITS.get(api, (PROBE_TTL, FULL_TTL))


def decimal_amount(value):
    """Parse provider money without binary float arithmetic."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount.copy_abs() <= 1_000_000_000 else None


def money(value):
    amount = decimal_amount(value)
    return str(amount) if amount is not None else None


def _normalize(payload):
    """Use decimal equality so formatting changes do not invalidate details."""
    if not isinstance(payload, list):
        raise UfanetResponseError("Unexpected Ufanet contract response")
    rows = []
    fingerprint = []
    for item in payload:
        if (
            not isinstance(item, dict)
            or not isinstance(title := item.get("title"), str)
            or not title
        ):
            continue
        amount = decimal_amount(item.get("balance"))
        rows.append({"title": title, "balance": str(amount) if amount is not None else None})
        fingerprint.append((title, amount is not None, amount))
    return rows, tuple(sorted(fingerprint))


async def balance_snapshot(api, force=False):
    """One shared GET for all panels; invalidate by revision, not just by balance value."""
    previous = _CACHE.get(api)
    async with _LOCKS.setdefault(api, asyncio.Lock()):
        cached = _CACHE.get(api)
        now = monotonic()
        # Only coalesce requests that actually overlapped, including a manual refresh.
        if cached is not None and (
            cached is not previous or (not force and now - cached["at"] < cache_limits(api)[0])
        ):
            return cached
        rows, fingerprint = _normalize(await api.async_get_billing_contracts())
        generation = (
            1
            if cached is None
            else cached["generation"] + int(force or cached["fingerprint"] != fingerprint)
        )
        result = {
            "at": monotonic(),
            "checked_at": int(time()),
            "generation": generation,
            "fingerprint": fingerprint,
            "contracts": rows,
        }
        _CACHE[api] = result
        return result
