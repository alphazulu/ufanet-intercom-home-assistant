"""Security and privacy tests for authorized FCM session inventory."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.const import CONF_USERNAME, DOMAIN
from custom_components.ufanet_intercom.fcm import DEVICE_TITLE, _fcm_store

from custom_components.ufanet_intercom.fcm_sessions import (
    FcmSessionProtectionError,
    async_owned_fcm_device_ids_for_account,
    authorized_session_ref,
    build_authorized_session_inventory,
    public_authorized_sessions,
    resolve_authorized_session,
)


def _row(device_id: str, title: object = "Phone", os_display: object = "Android"):
    return {
        "device_id": device_id,
        "title": title,
        "last_update": "2026-09-03T01:02:03Z",
        "is_call_access": True,
        "os_display": os_display,
    }


def test_session_refs_are_stable_opaque_and_entry_scoped() -> None:
    device_id = "private-provider-device-id"
    first = authorized_session_ref("entry-one", device_id)
    assert first == authorized_session_ref("entry-one", device_id)
    assert first != authorized_session_ref("entry-two", device_id)
    assert len(first) == 24
    assert device_id not in first


def test_public_inventory_hides_device_ids_and_marks_ha_owned() -> None:
    inventory = build_authorized_session_inventory(
        "entry-one",
        [
            _row("ha-private", title="Home Assistant", os_display="Android 16"),
            _row("phone-private", title="My Phone", os_display="iPhone"),
        ],
        {"ha-private"},
    )
    public = public_authorized_sessions(inventory)
    serialized = str(public)
    assert "ha-private" not in serialized
    assert "phone-private" not in serialized
    assert public[0]["last_update"].endswith("+00:00")
    assert {row["platform"] for row in public} == {"android", "ios"}
    protected = [row for row in public if row["protected"]]
    assert len(protected) == 1
    assert protected[0]["protected_reason"] == "home_assistant"


def test_invalid_provider_titles_and_platforms_are_bounded() -> None:
    inventory = build_authorized_session_inventory(
        "entry",
        [_row("one", title="bad\nname", os_display="bad\x00os")],
        set(),
    )
    public = public_authorized_sessions(inventory)[0]
    assert public["title"] == "Unknown device"
    assert public["platform"] == "unknown"


def test_resolve_uses_only_opaque_reference() -> None:
    inventory = build_authorized_session_inventory("entry", [_row("private")], set())
    ref = inventory[0]["public"]["session_ref"]
    assert resolve_authorized_session(inventory, ref) is inventory[0]
    assert resolve_authorized_session(inventory, "0" * 24) is None


@pytest.mark.parametrize(
    ("patch_data", "message"),
    [
        ({"device_id": None}, "device ID"),
        ({"device_id": ""}, "device ID"),
        ({"is_call_access": "yes"}, "call-access"),
        ({"last_update": None}, "timestamp"),
        ({"last_update": " "}, "timestamp"),
        ({"last_update": "2026-01-01T00:00:00"}, "no timezone"),
    ],
)
def test_invalid_inventory_row_is_rejected(patch_data, message):
    with pytest.raises(ValueError, match=message):
        build_authorized_session_inventory("entry", [{**_row("fixture"), **patch_data}], set())


@pytest.mark.parametrize(
    ("rows", "message"),
    [([None], "invalid item"), ([_row("fixture"), _row("fixture")], "duplicate device")],
)
def test_invalid_inventory_shape_is_rejected(rows, message):
    with pytest.raises(ValueError, match=message):
        build_authorized_session_inventory("entry", rows, set())


@pytest.mark.parametrize(
    ("title", "os_display", "expected_title", "platform"),
    [
        (None, None, "Unknown device", "unknown"),
        (" ", " ", "Unknown device", "unknown"),
        ("x" * 129, "x" * 65, "Unknown device", "unknown"),
        (" Fixture ", "HarmonyOS", "Fixture", "harmonyos"),
        ("Fixture", "desktop", "Fixture", "other"),
        ("Fixture", "iOS 19", "Fixture", "ios"),
        ("Fixture", "iPad", "Fixture", "ios"),
        ("Fixture", "iOS", "Fixture", "ios"),
    ],
)
def test_public_inventory_maps_visible_title_and_platform(title, os_display, expected_title, platform):
    row = _row("fixture", title, os_display)
    row["last_update"] = "2026-01-01T00:00:00+05:00"
    result = public_authorized_sessions(build_authorized_session_inventory("entry", [row], set()))[0]
    assert (result["title"], result["platform"]) == (expected_title, platform)
    assert result["last_update"] == "2025-12-31T19:00:00+00:00"


def test_duplicate_opaque_ref_cannot_be_resolved():
    inventory = build_authorized_session_inventory("entry", [_row("fixture")], set())
    with pytest.raises(ValueError, match="ambiguous"):
        resolve_authorized_session(inventory * 2, inventory[0]["public"]["session_ref"])


async def test_ownership_verification_reads_only_matching_account(hass):
    live_id = f"{DEVICE_TITLE}_{uuid4()}"
    stored_id = f"{DEVICE_TITLE}_{uuid4()}"
    ignored_id = f"{DEVICE_TITLE}_{uuid4()}"
    live = MockConfigEntry(domain=DOMAIN, title="Live", data={CONF_USERNAME: "  demo "})
    saved = MockConfigEntry(domain=DOMAIN, title="Saved", data={CONF_USERNAME: "DEMO"})
    unused = MockConfigEntry(domain=DOMAIN, title="Other", data={CONF_USERNAME: "OTHER"})
    for entry in (live, saved, unused):
        entry.add_to_hass(hass)
    hass.data[DOMAIN] = {
        live.entry_id: {"fcm_manager": SimpleNamespace(owned_device_id=live_id)},
        saved.entry_id: {"fcm_manager": SimpleNamespace(owned_device_id=None)},
    }
    await _fcm_store(hass, saved.entry_id).async_save({"ufanet_device_id": stored_id})
    await _fcm_store(hass, unused.entry_id).async_save({"ufanet_device_id": ignored_id})
    assert await async_owned_fcm_device_ids_for_account(hass, "demo") == {live_id, stored_id}


async def test_ownership_verification_requires_account_and_readable_store(hass, monkeypatch):
    with pytest.raises(FcmSessionProtectionError, match="identity"):
        await async_owned_fcm_device_ids_for_account(hass, " ")
    entry = MockConfigEntry(domain=DOMAIN, title="Fixture", data={CONF_USERNAME: "DEMO"})
    entry.add_to_hass(hass)
    monkeypatch.setattr(
        "custom_components.ufanet_intercom.fcm_sessions._fcm_store",
        lambda *_: SimpleNamespace(async_load=AsyncMock(side_effect=OSError("fixture"))),
    )
    with pytest.raises(FcmSessionProtectionError, match="verify"):
        await async_owned_fcm_device_ids_for_account(hass, "DEMO")


def test_opaque_reference_collision_rejects_inventory_before_destructive_actions(monkeypatch):
    monkeypatch.setattr("custom_components.ufanet_intercom.fcm_sessions.authorized_session_ref", lambda *_: "same-ref")
    with pytest.raises(ValueError, match="reference collision"):
        build_authorized_session_inventory("entry", [_row("one"), _row("two")], set())
