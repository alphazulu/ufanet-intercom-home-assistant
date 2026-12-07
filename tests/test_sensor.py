"""Tests for token-free last-call and physical-key sensor state."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.const import DOMAIN

from custom_components.ufanet_intercom.sensor import (
    UfanetLastCallSensor,
    UfanetLastKeyPassageSensor,
    UfanetPhysicalKeyCountSensor,
    async_setup_entry,
)


def _skud() -> dict:
    return {
        "id": 7,
        "cctv_number": "CAM-7",
        "custom_name": "Front door",
        "role": {"name": "Intercom"},
        "model": 39,
    }


def test_last_call_attributes_publish_capabilities_without_media_urls() -> None:
    coordinator = SimpleNamespace(
        last_update_success=True,
        data={
            "CAM-7": {
                "uuid": "call-1",
                "camera_number": "CAM-7",
                "called_at": "2026-08-31T11:22:33+10:00",
                "timezone": "Asia/Vladivostok",
                "address": "Street",
                "porch": "1",
                "flat": "2",
                "preview_url": "https://media.invalid/p.mp4?token=PREVIEW-SECRET",
                "archive_url": "https://media.invalid/a.mp4?token=ARCHIVE-SECRET",
            }
        },
    )
    entity = UfanetLastCallSensor(coordinator, _skud())

    attributes = entity.extra_state_attributes
    serialized = json.dumps(attributes)

    assert attributes["has_preview"] is True
    assert attributes["has_archive"] is True
    assert "preview_url" not in attributes
    assert "archive_url" not in attributes
    assert "PREVIEW-SECRET" not in serialized
    assert "ARCHIVE-SECRET" not in serialized


def test_physical_key_sensor_exposes_sanitized_read_only_inventory() -> None:
    created = 1_751_011_416
    coordinator = SimpleNamespace(
        last_update_success=True,
        data={
            7: {
                "key_count": 2,
                "last_passage_at": 1_788_220_800,
            }
        },
        api=SimpleNamespace(
            physical_key_inventory=(
                {
                    "key_id": 3321992,
                    "name": "Папа",
                    "created_at": created,
                    "devices": (7, 8),
                },
                {
                    "key_id": 3321993,
                    "name": "Other intercom",
                    "created_at": created + 10,
                    "devices": (8,),
                },
            )
        ),
    )

    count = UfanetPhysicalKeyCountSensor(coordinator, _skud())
    latest = UfanetLastKeyPassageSensor(coordinator, _skud())

    assert count.available is True
    assert count.native_value == 2
    assert latest.native_value == datetime(
        2026,
        9,
        1,
        tzinfo=timezone.utc,
    )
    assert count.extra_state_attributes == {
        "keys": [
            {
                "name": "Папа",
                "created_at": datetime.fromtimestamp(
                    created,
                    tz=timezone.utc,
                ).isoformat(),
            }
        ]
    }
    assert latest.extra_state_attributes is None

    serialized = json.dumps(count.extra_state_attributes, ensure_ascii=False)
    assert "3321992" not in serialized
    assert "key_id" not in serialized
    assert "external_id" not in serialized
    assert "Other intercom" not in serialized


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (None, None),
        ({"called_at": 123}, None),
        ({"called_at": "bad date"}, None),
        ({"called_at": "2026-01-02T03:04:05"}, None),
        ({"called_at": "2026-01-02T03:04:05Z"}, datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)),
    ],
)
def test_last_call_value_reports_only_aware_timestamps(row, expected):
    coordinator = SimpleNamespace(last_update_success=True, data={"CAM-7": row})
    sensor = UfanetLastCallSensor(coordinator, _skud())
    assert sensor.native_value == expected
    assert sensor.available
    if row is None:
        assert sensor.extra_state_attributes is None
    coordinator.last_update_success = False
    assert not sensor.available


@pytest.mark.parametrize("capability_known", [True, False])
async def test_sensor_platform_adds_new_capable_devices_once(hass, capability_known):
    entry = MockConfigEntry(domain=DOMAIN, title="Sensors", data={})
    entry.add_to_hass(hass)
    passage = SimpleNamespace(
        capability_known=capability_known, supported_skud_ids={7, 99} if capability_known else set(),
        data={7: {}, 99: {}}, async_add_listener=MagicMock(return_value=lambda: None),
    )
    hass.data[DOMAIN] = {
        entry.entry_id: {
            "coordinator": SimpleNamespace(data={7: _skud(), 8: {"id": 8}}),
            "call_coordinator": SimpleNamespace(),
            "key_passage_coordinator": passage,
        }
    }
    added = []
    await async_setup_entry(hass, entry, added.extend)
    assert [type(entity) for entity in added] == [
        UfanetLastCallSensor, UfanetPhysicalKeyCountSensor, UfanetLastKeyPassageSensor,
    ]
    notify = passage.async_add_listener.call_args.args[0]
    notify()
    assert len(added) == 3
    passage.supported_skud_ids.add(8)
    passage.data[8] = {}
    notify()
    assert [entity.skud_id for entity in added[-2:]] == [8, 8]


async def test_entity_listener_registration_and_removal():
    def listen(_callback):
        return MagicMock()

    coordinator = SimpleNamespace(async_add_listener=MagicMock(side_effect=listen))
    for entity_type in (UfanetLastCallSensor, UfanetPhysicalKeyCountSensor, UfanetLastKeyPassageSensor):
        entity = entity_type(coordinator, _skud())
        await entity.async_added_to_hass()
        coordinator.async_add_listener.assert_called_with(entity.async_write_ha_state)
        await entity.async_internal_will_remove_from_hass()
    assert coordinator.async_add_listener.call_count == 3


@pytest.mark.parametrize(
    ("data", "healthy", "expected_count"),
    [({}, False, None), ({7: {}}, True, None), ({7: {"key_count": 0}}, True, 0)],
)
def test_key_sensor_availability_when_history_or_inventory_is_missing(data, healthy, expected_count):
    coordinator = SimpleNamespace(
        last_update_success=healthy, data=data, supports_skud=lambda skud_id: skud_id == 7,
    )
    count = UfanetPhysicalKeyCountSensor(coordinator, _skud())
    passage = UfanetLastKeyPassageSensor(coordinator, _skud())
    assert count.native_value == expected_count
    assert passage.available is healthy
    assert passage.native_value is None
    coordinator.data[7] = {"last_passage_at": 10**20, "history_healthy": False}
    assert passage.native_value is None
    assert not passage.available


def test_key_names_survive_invalid_creation_timestamp_and_ignore_invalid_rows():
    coordinator = SimpleNamespace(
        api=SimpleNamespace(physical_key_inventory=[
            None, {"devices": [7], "name": 9},
            {"name": "Valid", "key_id": "unavailable", "created_at": 10**20, "devices": [7]},
            {"name": "Missing date", "created_at": None, "devices": [7]},
        ]),
    )
    assert UfanetPhysicalKeyCountSensor(coordinator, _skud()).extra_state_attributes == {
        "keys": [{"name": "Valid", "created_at": None}, {"name": "Missing date", "created_at": None}],
    }
