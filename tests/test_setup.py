"""Tests for integration-level setup."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from custom_components.ufanet_intercom import (
    _ARCHIVE_CARD_MODULE_URL,
    _ARCHIVE_CARD_PATH,
    _BILLING_CARD_MODULE_URL,
    _BILLING_CARD_PATH,
    _KEY_HISTORY_CARD_MODULE_URL,
    _KEY_HISTORY_CARD_PATH,
    _PHYSICAL_KEYS_CARD_MODULE_URL,
    _PHYSICAL_KEYS_CARD_PATH,
    _PRIVATE_CAMERA_CARD_MODULE_URL,
    _PRIVATE_CAMERA_CARD_PATH,
    _async_ensure_lovelace_module,
    _path_is_file,
    async_setup,
    frontend as ha_frontend,
)


class _FakeResourceCollection:
    """Minimal writable Lovelace storage-resource collection."""

    def __init__(self, items: list[dict] | None = None) -> None:
        self.items = list(items or [])
        self.info_loaded = False
        self.created: list[dict] = []
        self.updated: list[tuple[str, dict]] = []
        self.deleted: list[str] = []

    async def async_get_info(self) -> dict:
        self.info_loaded = True
        return {}

    def async_items(self) -> list[dict]:
        return self.items

    async def async_create_item(self, data: dict) -> dict:
        item = {"id": f"resource-{len(self.items) + 1}", **data}
        self.items.append(item)
        self.created.append(dict(data))
        return item

    async def async_update_item(self, item_id: str, data: dict) -> dict:
        item = next(item for item in self.items if item.get("id") == item_id)
        item.update(data)
        self.updated.append((item_id, dict(data)))
        return item

    async def async_delete_item(self, item_id: str) -> None:
        self.items[:] = [item for item in self.items if item.get("id") != item_id]
        self.deleted.append(item_id)


@pytest.mark.asyncio
async def test_packaged_card_check_runs_in_executor_and_falls_back_without_lovelace() -> None:
    """Keep file checks off-loop and preserve extra-JS fallback outside storage mode."""
    hass = MagicMock()
    hass.data = {}
    hass.async_add_executor_job = AsyncMock(return_value=True)
    hass.http.async_register_static_paths = AsyncMock()
    store = MagicMock()
    store.async_load = AsyncMock()

    with (
        patch(
            "custom_components.ufanet_intercom.UfanetGuestInviteStore",
            return_value=store,
        ),
        patch("custom_components.ufanet_intercom.async_setup_services") as setup_services,
        patch(
            "custom_components.ufanet_intercom.async_setup_private_camera_services"
        ) as setup_private_services,
        patch(
            "custom_components.ufanet_intercom.async_setup_key_services"
        ) as setup_key_services,
        patch("custom_components.ufanet_intercom.async_setup_billing_service") as setup_billing,
        patch.object(ha_frontend, "add_extra_js_url") as add_extra_js_url,
    ):
        assert await async_setup(hass, {}) is True

    setup_services.assert_called_once_with(hass, store)
    setup_private_services.assert_called_once_with(hass)
    setup_key_services.assert_called_once_with(hass)
    setup_billing.assert_called_once_with(hass)
    assert hass.async_add_executor_job.await_args_list == [
        call(_path_is_file, _ARCHIVE_CARD_PATH),
        call(_path_is_file, _PHYSICAL_KEYS_CARD_PATH),
        call(_path_is_file, _KEY_HISTORY_CARD_PATH),
        call(_path_is_file, _PRIVATE_CAMERA_CARD_PATH),
        call(_path_is_file, _BILLING_CARD_PATH),
    ]
    hass.http.async_register_static_paths.assert_awaited_once()

    static_paths = hass.http.async_register_static_paths.await_args.args[0]
    assert len(static_paths) == 5
    assert str(_ARCHIVE_CARD_PATH) in {item.path for item in static_paths}
    assert str(_PHYSICAL_KEYS_CARD_PATH) in {item.path for item in static_paths}
    assert str(_KEY_HISTORY_CARD_PATH) in {item.path for item in static_paths}
    assert str(_PRIVATE_CAMERA_CARD_PATH) in {item.path for item in static_paths}
    assert str(_BILLING_CARD_PATH) in {item.path for item in static_paths}

    assert add_extra_js_url.call_args_list == [
        call(hass, _ARCHIVE_CARD_MODULE_URL),
        call(hass, _PHYSICAL_KEYS_CARD_MODULE_URL),
        call(hass, _KEY_HISTORY_CARD_MODULE_URL),
        call(hass, _PRIVATE_CAMERA_CARD_MODULE_URL),
        call(hass, _BILLING_CARD_MODULE_URL),
    ]


@pytest.mark.asyncio
async def test_storage_mode_registers_modules_before_dashboard_without_extra_js() -> None:
    """Storage-mode cards are normal Lovelace resources, avoiding load-order races."""
    resources = _FakeResourceCollection()
    lovelace = MagicMock()
    lovelace.resources = resources

    hass = MagicMock()
    hass.data = {"lovelace": lovelace}
    hass.async_add_executor_job = AsyncMock(return_value=True)
    hass.http.async_register_static_paths = AsyncMock()
    store = MagicMock()
    store.async_load = AsyncMock()

    with (
        patch(
            "custom_components.ufanet_intercom.UfanetGuestInviteStore",
            return_value=store,
        ),
        patch("custom_components.ufanet_intercom.async_setup_services"),
        patch("custom_components.ufanet_intercom.async_setup_private_camera_services"),
        patch("custom_components.ufanet_intercom.async_setup_key_services"),
        patch("custom_components.ufanet_intercom.async_setup_billing_service"),
        patch.object(ha_frontend, "add_extra_js_url") as add_extra_js_url,
    ):
        assert await async_setup(hass, {}) is True

    assert resources.info_loaded is True
    assert resources.created == [
        {"res_type": "module", "url": _ARCHIVE_CARD_MODULE_URL},
        {"res_type": "module", "url": _PHYSICAL_KEYS_CARD_MODULE_URL},
        {"res_type": "module", "url": _KEY_HISTORY_CARD_MODULE_URL},
        {"res_type": "module", "url": _PRIVATE_CAMERA_CARD_MODULE_URL},
        {"res_type": "module", "url": _BILLING_CARD_MODULE_URL},
    ]
    assert {item["url"] for item in resources.items} == {
        _ARCHIVE_CARD_MODULE_URL,
        _PHYSICAL_KEYS_CARD_MODULE_URL,
        _KEY_HISTORY_CARD_MODULE_URL,
        _PRIVATE_CAMERA_CARD_MODULE_URL,
        _BILLING_CARD_MODULE_URL,
    }
    add_extra_js_url.assert_not_called()


@pytest.mark.asyncio
async def test_lovelace_module_registration_reuses_and_updates_own_resource() -> None:
    """Do not duplicate resources and safely refresh an older cache-bust URL."""
    base = _ARCHIVE_CARD_MODULE_URL.partition("?")[0]
    resources = _FakeResourceCollection(
        [
            {
                "id": "existing",
                "res_type": "module",
                "url": f"{base}?v=old-validation",
            }
        ]
    )
    lovelace = MagicMock()
    lovelace.resources = resources
    hass = MagicMock()
    hass.data = {"lovelace": lovelace}

    assert await _async_ensure_lovelace_module(hass, _ARCHIVE_CARD_MODULE_URL) is True
    assert resources.created == []
    assert resources.updated == [
        (
            "existing",
            {"res_type": "module", "url": _ARCHIVE_CARD_MODULE_URL},
        )
    ]

    resources.updated.clear()
    assert await _async_ensure_lovelace_module(hass, _ARCHIVE_CARD_MODULE_URL) is True
    assert resources.created == []
    assert resources.updated == []


async def test_lovelace_module_repairs_type_and_skips_duplicate_without_id() -> None:
    resources = _FakeResourceCollection([
        {"id": "canonical", "type": "js", "url": _ARCHIVE_CARD_MODULE_URL},
        {"type": "module", "url": _ARCHIVE_CARD_MODULE_URL.partition("?")[0]},
    ])
    hass = SimpleNamespace(data={"lovelace": {"resources": resources}})

    assert await _async_ensure_lovelace_module(hass, _ARCHIVE_CARD_MODULE_URL)
    assert resources.updated == [
        ("canonical", {"res_type": "module", "url": _ARCHIVE_CARD_MODULE_URL})
    ]
    assert resources.deleted == []


async def test_lovelace_module_keeps_registered_module_if_duplicate_delete_fails(caplog):
    resources = _FakeResourceCollection([
        {"id": "canonical", "type": "module", "url": _ARCHIVE_CARD_MODULE_URL},
        {"id": "stale", "type": "module", "url": _ARCHIVE_CARD_MODULE_URL.partition("?")[0]},
    ])
    resources.async_delete_item = AsyncMock(side_effect=OSError("read-only duplicate"))
    hass = SimpleNamespace(data={"lovelace": {"resources": resources}})

    assert await _async_ensure_lovelace_module(hass, _ARCHIVE_CARD_MODULE_URL)
    resources.async_delete_item.assert_awaited_once_with("stale")
    assert "Could not remove duplicate Lovelace resource" in caplog.text


async def test_lovelace_current_module_is_reused_in_read_only_collection():
    read_only = SimpleNamespace(async_items=lambda: [
        {"type": "module", "url": _ARCHIVE_CARD_MODULE_URL},
    ])
    hass = SimpleNamespace(data={"lovelace": {"resources": read_only}})
    assert await _async_ensure_lovelace_module(hass, _ARCHIVE_CARD_MODULE_URL)


@pytest.mark.parametrize(
    "store_mode", ["mapping", "no resources", "no listing", "no create", "unwritable", "existing without id"],
)
async def test_lovelace_storage_fallback_and_legacy_mapping(store_mode):
    url = _ARCHIVE_CARD_MODULE_URL
    base = url.partition("?")[0]
    resources = _FakeResourceCollection()
    if store_mode == "no resources":
        resources = None
    elif store_mode == "no listing":
        resources = SimpleNamespace()
    elif store_mode == "no create":
        resources.async_create_item = None
    elif store_mode == "unwritable":
        resources.async_create_item = AsyncMock(side_effect=OSError("read-only storage"))
    elif store_mode == "existing without id":
        resources.items = [{"url": base, "res_type": "module"}]
    hass = SimpleNamespace(data={"lovelace": {"resources": resources}})

    assert await _async_ensure_lovelace_module(hass, url) is (store_mode == "mapping")
    if store_mode == "mapping":
        assert resources.created == [{"res_type": "module", "url": url}]


@pytest.mark.parametrize("base_exists", [False, True])
async def test_setup_tolerates_missing_packaged_frontend_resources(base_exists, caplog):
    hass = MagicMock(data={})
    hass.async_add_executor_job = AsyncMock(side_effect=[base_exists, False, False, False, False])
    hass.http.async_register_static_paths = AsyncMock()
    store = SimpleNamespace(async_load=AsyncMock())
    with (
        patch("custom_components.ufanet_intercom.UfanetGuestInviteStore", return_value=store),
        patch("custom_components.ufanet_intercom.async_setup_services"),
        patch("custom_components.ufanet_intercom.async_setup_private_camera_services"),
        patch("custom_components.ufanet_intercom.async_setup_key_services"),
        patch("custom_components.ufanet_intercom.async_setup_billing_service"),
        patch.object(ha_frontend, "add_extra_js_url") as extra_js,
    ):
        assert await async_setup(hass, {})
    if base_exists:
        paths = hass.http.async_register_static_paths.await_args.args[0]
        assert [p.path for p in paths] == [str(_ARCHIVE_CARD_PATH)]
        extra_js.assert_called_once_with(hass, _ARCHIVE_CARD_MODULE_URL)
        for label in ("physical-key", "key-history", "standalone-camera"):
            assert f"{label} card extension was not found" in caplog.text
    else:
        hass.http.async_register_static_paths.assert_not_awaited()
        extra_js.assert_not_called()
        assert "archive Lovelace card was not found" in caplog.text
