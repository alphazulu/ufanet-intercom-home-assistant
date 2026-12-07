"""Tests for resilient physical-key capability and passage coordination."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.ufanet_intercom.api import UfanetAuthError, UfanetConnectionError, UfanetResponseError
from custom_components.ufanet_intercom.key_coordinator import UfanetKeyPassageCoordinator

SKUD_ID = 424242


@pytest.mark.asyncio
async def test_passage_failure_does_not_disable_key_capability(hass) -> None:
    api = MagicMock()
    api.async_get_key_recording_intercom_ids = AsyncMock(return_value={SKUD_ID})
    api.async_get_physical_keys = AsyncMock(return_value=[])
    api.async_get_key_passage_history = AsyncMock(
        side_effect=UfanetResponseError("synthetic passage failure")
    )

    coordinator = UfanetKeyPassageCoordinator(hass, api, "entry", {SKUD_ID})
    data = await coordinator._async_update_data()

    assert coordinator.capability_known is True
    assert coordinator.supports_skud(SKUD_ID) is True
    assert coordinator.last_capability_error_type is None
    assert coordinator.last_inventory_error_type is None
    assert coordinator.last_history_error_type == "UfanetResponseError"
    assert coordinator.history_failure_count == 1
    assert data == {
        SKUD_ID: {
            "key_count": 0,
            "last_passage_at": None,
            "history_healthy": False,
        }
    }


@pytest.mark.asyncio
async def test_capability_failure_preserves_last_known_supported_set(hass) -> None:
    api = MagicMock()
    api.async_get_key_recording_intercom_ids = AsyncMock(return_value={SKUD_ID})
    api.async_get_physical_keys = AsyncMock(return_value=[])
    api.async_get_key_passage_history = AsyncMock(
        return_value={
            "count": 0,
            "current_page": 0,
            "page_count": 0,
            "page_size": 25,
            "results": [],
        }
    )

    coordinator = UfanetKeyPassageCoordinator(hass, api, "entry", {SKUD_ID})
    await coordinator._async_update_data()
    assert coordinator.supports_skud(SKUD_ID) is True

    api.async_get_key_recording_intercom_ids.side_effect = UfanetResponseError(
        "synthetic capability failure"
    )
    with pytest.raises(UpdateFailed, match="capability"):
        await coordinator._async_update_data()

    assert coordinator.capability_known is True
    assert coordinator.supports_skud(SKUD_ID) is True
    assert coordinator.last_capability_error_type == "UfanetResponseError"


@pytest.mark.asyncio
async def test_inventory_failure_keeps_capability_separate(hass) -> None:
    api = MagicMock()
    api.async_get_key_recording_intercom_ids = AsyncMock(return_value={SKUD_ID})
    api.async_get_physical_keys = AsyncMock(
        side_effect=UfanetResponseError("synthetic inventory failure")
    )

    coordinator = UfanetKeyPassageCoordinator(hass, api, "entry", {SKUD_ID})
    with pytest.raises(UpdateFailed, match="inventory"):
        await coordinator._async_update_data()

    assert coordinator.capability_known is True
    assert coordinator.supports_skud(SKUD_ID) is True
    assert coordinator.last_inventory_error_type == "UfanetResponseError"


@pytest.mark.parametrize(
    ("method", "status_field"),
    [
        ("async_get_key_recording_intercom_ids", "last_capability_error_type"),
        ("async_get_physical_keys", "last_inventory_error_type"),
        ("async_get_key_passage_history", "last_history_error_type"),
    ],
)
async def test_key_synchronization_authentication_errors_require_reauth(hass, method, status_field):
    api = MagicMock(
        async_get_key_recording_intercom_ids=AsyncMock(return_value={SKUD_ID}),
        async_get_physical_keys=AsyncMock(return_value=[]),
        async_get_key_passage_history=AsyncMock(return_value={"results": []}),
    )
    getattr(api, method).side_effect = UfanetAuthError("fixture")
    coordinator = UfanetKeyPassageCoordinator(hass, api, "entry", {SKUD_ID})
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()
    assert getattr(coordinator, status_field) == "UfanetAuthError"


async def test_key_coordinator_skips_inventory_without_supported_intercom(hass):
    api = MagicMock(
        async_get_key_recording_intercom_ids=AsyncMock(return_value={SKUD_ID + 1}),
        async_get_physical_keys=AsyncMock(),
    )
    coordinator = UfanetKeyPassageCoordinator(hass, api, "entry", {SKUD_ID})
    assert await coordinator._async_update_data() == {}
    api.async_get_physical_keys.assert_not_awaited()
    assert not coordinator.supports_skud(SKUD_ID)
    assert coordinator.diagnostic_summary()["history_failure_count"] == 0


async def test_key_passage_store_failure_rolls_back_unsent_event(hass):
    passage = {"key_id": 7, "key_name": "Fixture key", "timestamp": 1_700_000_000}
    api = MagicMock(
        async_get_key_recording_intercom_ids=AsyncMock(return_value={SKUD_ID}),
        async_get_physical_keys=AsyncMock(return_value=[{"devices": [SKUD_ID, 999]}]),
        async_get_key_passage_history=AsyncMock(return_value={"results": [passage]}),
    )
    coordinator = UfanetKeyPassageCoordinator(hass, api, "entry", {SKUD_ID})
    coordinator._store = SimpleNamespace(async_save=AsyncMock())
    data = await coordinator._async_update_data()
    assert data[SKUD_ID]["key_count"] == 1
    old_cursors = dict(coordinator._cursors)

    api.async_get_key_passage_history.return_value = {"results": [{**passage, "timestamp": passage["timestamp"] + 1}]}
    coordinator._store.async_save.side_effect = OSError("fixture")
    with pytest.raises(UpdateFailed, match="save key-passage cursor"):
        await coordinator._async_update_data()
    assert coordinator._cursors == old_cursors
    assert coordinator.new_passages == {}

    coordinator._store.async_save.side_effect = None
    await coordinator._async_update_data()
    assert coordinator.new_passages[SKUD_ID][0]["key_name"] == "Fixture key"


@pytest.mark.parametrize("unexpected", [False, True])
async def test_multi_intercom_key_poll_preserves_first_provider_error_or_raises_programming_error(hass, unexpected):
    api = MagicMock(
        async_get_key_recording_intercom_ids=AsyncMock(return_value={7, 8}),
        async_get_physical_keys=AsyncMock(return_value=[]),
        async_get_key_passage_history=AsyncMock(side_effect=[
            UfanetResponseError("fixture"),
            RuntimeError("internal failure") if unexpected else UfanetAuthError("fixture"),
        ]),
    )
    coordinator = UfanetKeyPassageCoordinator(hass, api, "fixture", {7, 8})
    if unexpected:
        with pytest.raises(RuntimeError, match="internal failure"):
            await coordinator._async_update_data()
    else:
        api.async_get_key_passage_history.side_effect = [
            UfanetResponseError("fixture"), UfanetConnectionError("fixture offline"),
        ]
        data = await coordinator._async_update_data()
        assert all(not value["history_healthy"] for value in data.values())
        assert coordinator.history_failure_count == 2
        assert coordinator.last_history_error_type == "UfanetResponseError"
