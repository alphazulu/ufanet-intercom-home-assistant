"""Static regression checks for the authorized-device frontend extension."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.components.lovelace.dashboard import LovelaceStorage
from homeassistant.components.lovelace.resources import ResourceStorageCollection, ResourceYAMLCollection

from custom_components.ufanet_intercom.authorized_devices import (
    _AUTHORIZED_DEVICES_CARD_MODULE_URL,
    _AUTHORIZED_DEVICES_CARD_URL,
    _LEGACY_AUTHORIZED_DEVICES_CARD_URL,
    _async_setup_authorized_devices_frontend,
    _schedule_authorized_devices_frontend,
)

CARD_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "ufanet_intercom"
    / "frontend"
    / "ufanet-authorized-devices-card.js"
)
BACKEND_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "ufanet_intercom"
    / "authorized_devices.py"
)


def test_standard_device_ui_uses_canonical_authorization_services() -> None:
    source = CARD_PATH.read_text(encoding="utf-8")

    assert '"list_authorized_devices"' in source
    assert '"revoke_authorized_device"' in source
    assert '"revoke_other_authorized_devices"' in source
    assert "response.authorizations" in source
    assert "authorization_ref: authorization.authorization_ref" in source
    assert "Отозвать авторизацию" in source
    assert "Активность:" in source
    assert "Home Assistant • защищено" in source

    # The canonical standard UI must not fall back to the historical aliases.
    assert '"list_fcm_sessions"' not in source
    assert '"revoke_fcm_session"' not in source
    assert '"revoke_other_fcm_sessions"' not in source


def test_advanced_fcm_ui_is_separate_and_warns_about_refresh_revocation() -> None:
    source = CARD_PATH.read_text(encoding="utf-8")

    assert "Расширенное управление FCM" in source
    assert '"list_fcm_registrations"' in source
    assert '"unregister_fcm_registration"' in source
    assert '"unregister_other_fcm_registrations"' in source
    assert "fcm_ref: registration.fcm_ref" in source
    assert "DELETE /api/v0/fcm/" in source
    assert "refresh JWT" in source
    assert "logout_device" in source
    assert "registration.protected === true" in source


def test_frontend_extension_is_served_only_after_static_path_registration() -> None:
    source = BACKEND_PATH.read_text(encoding="utf-8")

    assert '"ufanet-authorized-devices-card.js"' in source
    static_position = source.index("async_register_static_paths")
    inject_position = source.index("frontend.add_extra_js_url")
    assert static_position < inject_position
    assert "customElements.whenDefined" in CARD_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize("stage", ["registered", "missing", "http error"])
async def test_optional_extension_does_not_prevent_service_setup(stage):
    hass = SimpleNamespace(
        data={},
        http=SimpleNamespace(async_register_static_paths=AsyncMock(
            side_effect=OSError("fixture") if stage == "http error" else None,
        )),
        async_add_executor_job=AsyncMock(return_value=stage != "missing"),
        async_create_task=MagicMock(),
    )
    _schedule_authorized_devices_frontend(SimpleNamespace(data={}, http=hass.http))
    _schedule_authorized_devices_frontend(hass)
    _schedule_authorized_devices_frontend(hass)
    hass.async_create_task.assert_called_once()
    with patch("custom_components.ufanet_intercom.authorized_devices.frontend.add_extra_js_url") as extra:
        await hass.async_create_task.call_args.args[0]
    assert hass.http.async_register_static_paths.await_count == int(stage != "missing")
    assert extra.call_count == int(stage == "registered")


@pytest.mark.parametrize("canonical_present", [False, True])
async def test_authorized_device_resource_migrates_writable_lovelace_storage(hass, canonical_present):
    resources = ResourceStorageCollection(hass, LovelaceStorage(hass, None))
    legacy = await resources.async_create_item({
        "url": f"{_LEGACY_AUTHORIZED_DEVICES_CARD_URL}?v=0.32.1", "res_type": "module",
    })
    unrelated = await resources.async_create_item({
        "url": "/local/my-camera-card.js", "res_type": "module",
    })
    expected_id = legacy["id"]
    if canonical_present:
        canonical = await resources.async_create_item({
            "url": _AUTHORIZED_DEVICES_CARD_MODULE_URL, "res_type": "module",
        })
        expected_id = canonical["id"]
        await resources.async_create_item({
            "url": f"{_AUTHORIZED_DEVICES_CARD_URL}?v=0.32.1", "res_type": "module",
        })
    hass.data["lovelace"] = SimpleNamespace(resources=resources)
    http = SimpleNamespace(async_register_static_paths=AsyncMock())
    with (
        patch.object(hass, "http", http),
        patch("custom_components.ufanet_intercom.authorized_devices.frontend.add_extra_js_url") as extra,
    ):
        await _async_setup_authorized_devices_frontend(hass)
    assert {item["id"]: item["url"] for item in resources.async_items()} == {
        expected_id: _AUTHORIZED_DEVICES_CARD_MODULE_URL,
        unrelated["id"]: unrelated["url"],
    }
    assert {path.url_path for path in http.async_register_static_paths.call_args.args[0]} == {
        _AUTHORIZED_DEVICES_CARD_URL, _LEGACY_AUTHORIZED_DEVICES_CARD_URL,
    }
    extra.assert_not_called()


async def test_legacy_yaml_resource_is_served_and_uses_frontend_fallback():
    legacy = {"url": _LEGACY_AUTHORIZED_DEVICES_CARD_URL, "type": "module"}
    resources = ResourceYAMLCollection([legacy])
    hass = SimpleNamespace(
        data={"lovelace": SimpleNamespace(resources=resources)},
        http=SimpleNamespace(async_register_static_paths=AsyncMock()),
        async_add_executor_job=AsyncMock(return_value=True),
    )
    with patch("custom_components.ufanet_intercom.authorized_devices.frontend.add_extra_js_url") as extra:
        await _async_setup_authorized_devices_frontend(hass)
    assert resources.async_items() == [legacy]
    extra.assert_called_once_with(hass, _AUTHORIZED_DEVICES_CARD_MODULE_URL)
