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

PROBE_TTL = 1800
FULL_TTL = 86400
FORCE_COALESCE = 10
CACHE_SCHEMA = ACCOUNT_PAGE_SCHEMA.extend({vol.Optional("force", default=False): cv.boolean})
BILLING_SCHEMA = CACHE_SCHEMA.extend({vol.Optional("include_invoices", default=True): cv.boolean})
_CACHE = WeakKeyDictionary()
_LOCKS = WeakKeyDictionary()

def _normalize(payload):
    """Preserve the existing billing response semantics; fingerprint decimal values."""
    if not isinstance(payload, list):
        raise UfanetResponseError("Unexpected Ufanet contract response")
    rows = []
    fingerprint = []
    for item in payload:
        if not isinstance(item, dict) or not isinstance(title := item.get("title"), str) or not title:
            continue
        value = None
        raw = item.get("balance")
        if not isinstance(raw, bool) and isinstance(raw, (str, int, float)):
            try:
                money = Decimal(str(raw))
                if money.is_finite():
                    value = str(money)
            except InvalidOperation:
                pass
        rows.append({"title": title, "balance": value})
        canonical = (format(Decimal(value).normalize(), "f") if Decimal(value) else "0") if value is not None else ""
        fingerprint.append((title, canonical))
    return rows, tuple(sorted(fingerprint))

async def balance_snapshot(api, force=False):
    """One shared GET for all panels; invalidate by revision, not just by balance value."""
    async with _LOCKS.setdefault(api,asyncio.Lock()):
        cached=_CACHE.get(api)
        now=monotonic()
        if cached is not None and now-cached["at"] < (FORCE_COALESCE if force else PROBE_TTL):
            return cached
        rows,fingerprint=_normalize(await api.async_get_billing_contracts())
        generation=1 if cached is None else cached["generation"]+int(force or cached["fingerprint"]!=fingerprint)
        result={"at":monotonic(),"checked_at":int(time()),"generation":generation,
                "fingerprint":fingerprint,"contracts":rows}
        _CACHE[api]=result
        return result
