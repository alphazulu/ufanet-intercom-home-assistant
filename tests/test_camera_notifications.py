"""Verify that camera pushes resolve only to devices from their own account."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.template import Template
from homeassistant.util import yaml as yaml_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.camera_notifications import async_publish_camera_notification
from custom_components.ufanet_intercom.const import DOMAIN, EVENT_CAMERA_NOTIFICATION
from custom_components.ufanet_intercom.private_runtime import private_camera_ref


@pytest.mark.parametrize(("reason", "stamp", "view", "epoch"), [
    ("online", None, "live", None),
    ("online", 100, "live", 100),
    ("archive", "1786857334", "archive", 1786857334),
    ("archive", True, None, None),
    ("archive", 253402300800, None, None),
    ("archive", "broken", None, None),
    ("archive", 0, None, None),
    ("sip", 100, None, None),
    ([], 100, None, None),
])
async def test_intercom_push_only_publishes_safe_fields(hass, reason, stamp, view, epoch):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "41")},
    )
    events = []
    hass.bus.async_listen(EVENT_CAMERA_NOTIFICATION, lambda event: events.append(event.data))
    async_publish_camera_notification(
        hass, entry.entry_id, {41: {"cctv_number": "private-camera-number"}}, None,
        {"reason": reason, "camera_number": "private-camera-number", "time": stamp, "body": "private"},
    )
    await hass.async_block_till_done()
    assert events == ([{"device_id": device.id, "view": view, "event_epoch": epoch}] if view else [])


@pytest.mark.parametrize(("reason", "online", "archive", "registered", "published"), [
    ("online", False, False, True, False),
    ("online", True, False, True, True),
    ("archive", True, False, True, False),
    ("archive", True, True, True, True),
    ("archive", True, True, False, False),
])
async def test_private_camera_push_requires_current_inventory_and_device(
    hass, reason, online, archive, registered, published,
):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    target = private_camera_ref("89")
    if registered:
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, target)},
        )
    manager = Mock()
    manager.camera_available.return_value = online
    manager.archive_available.return_value = archive
    events = []
    hass.bus.async_listen(EVENT_CAMERA_NOTIFICATION, lambda event: events.append(event.data))
    async_publish_camera_notification(
        hass, entry.entry_id, {}, manager, {"reason": reason, "camera_number": 89, "time": 100},
    )
    await hass.async_block_till_done()
    assert len(events) == int(published)
    if published:
        assert events[0]["device_id"] == device.id
    manager.camera_available.assert_called_once_with(target)


@pytest.mark.parametrize(("camera", "skuds"), [
    (True, {}),
    (" ", {}),
    ("unknown", {}),
    ("duplicate", {5: {"cctv_number": "duplicate"}, 6: {"cctv_number": "duplicate"}}),
])
async def test_unassigned_ambiguous_or_invalid_push_is_ignored(hass, camera, skuds):
    events = []
    hass.bus.async_listen(EVENT_CAMERA_NOTIFICATION, lambda event: events.append(event.data))
    async_publish_camera_notification(
        hass, "account", skuds, None, {"reason": "online", "camera_number": camera},
    )
    await hass.async_block_till_done()
    assert not events


async def test_camera_blueprint_links_only_to_internal_dashboard(hass):
    path = (
        Path(__file__).resolve().parents[1] / "blueprints" / "automation" /
        "ufanet_intercom" / "camera_notification.yaml"
    )
    data = yaml_util.load_yaml_dict(path)
    Blueprint(data, path=str(path), expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA)
    assert data["triggers"][0]["event_type"] == EVENT_CAMERA_NOTIFICATION
    variables = {
        "selected_camera": "fixture",
        "dashboard": "/lovelace/cameras",
        "target_view": "archive",
        "event_epoch": 1786857334,
        "event_data": {"device_id": "fixture"},
    }
    link = Template(data["variables"]["destination"], hass)
    condition = Template(data["conditions"][0]["value_template"], hass)
    assert condition.async_render(variables) is True
    assert link.async_render(variables) == (
        "/lovelace/cameras?ufanet_device=fixture&ufanet_view=archive&ufanet_at=1786857334"
    )
    assert condition.async_render({**variables, "dashboard": "//elsewhere.invalid"}) is False
    assert condition.async_render({**variables, "event_epoch": 0}) is False
