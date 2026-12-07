"""Tests for the optional headless FCM manager."""

from __future__ import annotations

import asyncio
from base64 import urlsafe_b64encode
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from firebase_messaging import FcmRegisterConfig
from firebase_messaging.proto.mcs_pb2 import DataMessageStanza
from homeassistant.helpers import issue_registry as ir
from http_ece import encrypt
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ufanet_intercom.const import (
    CONF_PASSWORD,
    CONF_USERNAME,
    DOMAIN,
)
from custom_components.ufanet_intercom.fcm import (
    DEVICE_TITLE,
    _authorized_device_age_bucket,
    _owned_device_id,
    UfanetFcmManager,
    UfanetFcmPushClient,
    async_remove_stored_fcm_registration,
    async_retry_pending_fcm_unregister,
)


FIREBASE_CONFIG = {
    "project_id": "example-project",
    "sender_id": "123456789",
    "app_id": "1:123456789:android:abcdef012345",
    "package_name": "example.android.app",
    "api_key": "not-a-real-key",
}


async def test_fcm_accepts_unpadded_headers_and_keeps_receiving_after_invalid_packet():
    recipient = ec.generate_private_key(ec.SECP256R1())
    sender = ec.generate_private_key(ec.SECP256R1())
    secret = bytes(range(16))
    salt = bytes(reversed(range(16)))

    def unpadded(value: bytes) -> str:
        return urlsafe_b64encode(value).decode("ascii").rstrip("=")

    def public_key(private_key):
        return private_key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )

    payload = encrypt(
        b'{"data":{"reason":"sip"}}', salt=salt, private_key=sender,
        dh=public_key(recipient), auth_secret=secret, version="aesgcm",
    )
    credentials = {
        "keys": {
            "private": unpadded(recipient.private_bytes(
                serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )),
            "secret": unpadded(secret),
        },
        "gcm": {"app_id": "test-subtype"},
    }
    callback = MagicMock()
    client = UfanetFcmPushClient(
        callback,
        FcmRegisterConfig(
            project_id="test", app_id="test", api_key="test",
            messaging_sender_id="test", bundle_id="test",
        ),
        credentials=credentials,
    )
    client._send_selective_ack = AsyncMock()

    def packet(
        key: str, data: bytes, persistent_id: str, *, padded: bool = False, compound: bool = False,
    ) -> DataMessageStanza:
        message = DataMessageStanza(raw_data=data, persistent_id=persistent_id)
        nonce = urlsafe_b64encode(salt).decode("ascii") if padded else unpadded(salt)
        crypto_key = f"dh={key}"
        encryption = f"salt={nonce}"
        if compound:
            crypto_key = f'p256ecdsa={unpadded(public_key(recipient))}; dh="{key}"'
            encryption = f"rs=4096, salt={nonce}"
        for field, value in (("crypto-key", crypto_key), ("encryption", encryption), ("subtype", "test-subtype")):
            message.app_data.add(key=field, value=value)
        return message

    key = unpadded(public_key(sender))
    missing_key = packet(key, payload, "missing-key")
    missing_key.app_data[0].value = "p256ecdsa=ignored"
    assert client._app_data_by_key(missing_key, "crypto-key", do_not_raise=True) == ""
    await client._handle_message(missing_key)
    await client._handle_message(packet("a", payload, "invalid-header"))
    await client._handle_message(packet(unpadded(bytes(65)), payload, "invalid-key"))
    await client._handle_message(packet(key, payload[:-1] + bytes([payload[-1] ^ 1]), "invalid-tag"))
    await client._handle_message(packet(key, payload, "valid-unpadded"))
    await client._handle_message(packet(urlsafe_b64encode(public_key(sender)).decode("ascii"), payload, "valid-padded", padded=True))
    await client._handle_message(packet(key, payload, "valid-compound", compound=True))

    assert [call.args[1] for call in callback.call_args_list] == [
        "valid-unpadded", "valid-padded", "valid-compound",
    ]
    assert all(call.args[0] == {"data": {"reason": "sip"}} for call in callback.call_args_list)
    assert client.persistent_ids == [
        "missing-key", "invalid-header", "invalid-key", "invalid-tag",
        "valid-unpadded", "valid-padded", "valid-compound",
    ]


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: "AB123", CONF_PASSWORD: "secret"},
        unique_id="ab123",
    )


async def test_camera_push_callback_deduplicates_before_forwarding(hass):
    callback = MagicMock()
    manager = UfanetFcmManager(
        hass, _entry(), MagicMock(), FIREBASE_CONFIG, AsyncMock(), on_camera_push=callback,
    )
    manager._queue_save = MagicMock()
    data = {"reason": "archive", "camera_number": "private", "time": "1234"}
    manager._handle_push({"data": data}, "duplicate", None)
    manager._handle_push({"data": data}, "duplicate", None)
    manager._handle_push({"data": {"reason": []}}, "invalid", None)
    callback.assert_called_once_with(data)
    assert manager.received_push_count == 3
    assert manager.received_sip_push_count == 0

    manager._on_camera_push = None
    manager._handle_push({"data": {"reason": "online"}}, "ignored", None)
    callback.assert_called_once_with(data)


@pytest.mark.asyncio
async def test_fcm_start_registers_and_sip_push_refreshes(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="fcm-token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="RUNNING")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    refresh = AsyncMock()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ) as client_cls,
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig") as config_cls,
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
        patch(
            "custom_components.ufanet_intercom.fcm.SIP_REFRESH_DELAYS_SECONDS",
            (0, 0, 0),
        ),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            refresh,
        )
        assert await manager.async_start() is True

        callback = client_cls.call_args.args[0]
        callback(
            {
                "data": {
                    "reason": "sip",
                    "username": "must-not-appear-in-status",
                }
            },
            "persistent-1",
            None,
        )
        await hass.async_block_till_done()

        status = manager.status()
        assert status["active"] is True
        assert status["firebase_registration_succeeded"] is True
        assert status["ufanet_registration_succeeded"] is True
        assert status["listener_started"] is True
        assert status["listener_running"] is True
        assert status["fallback_polling_active"] is False
        assert status["watchdog_running"] is True
        assert status["transport_state"] == "RUNNING"
        assert status["received_push_count"] == 1
        assert status["received_sip_push_count"] == 1
        assert "must-not-appear" not in str(status)
        assert refresh.await_count == 3
        api.async_register_fcm_device.assert_awaited_once_with(
            token="fcm-token",
            device_id=manager._state["ufanet_device_id"],  # noqa: SLF001
            title="Home Assistant",
            application=FIREBASE_CONFIG["package_name"],
        )
        config_cls.assert_called_once_with(
            project_id=FIREBASE_CONFIG["project_id"],
            app_id=FIREBASE_CONFIG["app_id"],
            api_key=FIREBASE_CONFIG["api_key"],
            messaging_sender_id=FIREBASE_CONFIG["sender_id"],
            bundle_id=FIREBASE_CONFIG["package_name"],
            persistend_ids=[],
        )

        await manager.async_stop()

    client.stop.assert_awaited_once()
    assert manager.active is False
    assert manager.listener_started is False
    assert store.async_save.await_count >= 1


@pytest.mark.asyncio
async def test_fcm_start_failure_is_non_fatal(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(side_effect=RuntimeError("offline"))
    client.stop = AsyncMock()
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is False

        await manager.async_stop()

    status = manager.status()
    assert status["last_error_type"] == "RuntimeError"
    assert status["firebase_registration_succeeded"] is False
    assert status["ufanet_registration_succeeded"] is False
    assert status["listener_started"] is False
    assert status["listener_running"] is False
    assert manager.active is False
    client.stop.assert_awaited_once()
    api.async_register_fcm_device.assert_not_awaited()


@pytest.mark.parametrize(
    ("ufanet_error", "listener_error", "expected"),
    [
        (RuntimeError("rejected"), None, (True, False, False)),
        (None, RuntimeError("listener failed"), (True, True, False)),
    ],
)
@pytest.mark.asyncio
async def test_fcm_status_identifies_failed_startup_stage(
    hass,
    ufanet_error: Exception | None,
    listener_error: Exception | None,
    expected: tuple[bool, bool, bool],
) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="fcm-token")
    client.start = AsyncMock(side_effect=listener_error)
    client.stop = AsyncMock()
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock(side_effect=ufanet_error)

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is False

        await manager.async_stop()

    status = manager.status()
    assert (
        status["firebase_registration_succeeded"],
        status["ufanet_registration_succeeded"],
        status["listener_started"],
    ) == expected
    assert status["active"] is False
    client.stop.assert_awaited_once()


@pytest.mark.asyncio
async def test_fcm_stop_cancels_pending_sip_refresh(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    refresh_started = asyncio.Event()

    async def refresh() -> None:
        refresh_started.set()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ) as client_cls,
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
        patch(
            "custom_components.ufanet_intercom.fcm.SIP_REFRESH_DELAYS_SECONDS",
            (0, 60),
        ),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            refresh,
        )
        assert await manager.async_start() is True
        callback = client_cls.call_args.args[0]
        callback({"data": {"reason": "sip"}}, "persistent-1", None)
        await refresh_started.wait()
        await manager.async_stop()

    assert not manager._sip_tasks  # noqa: SLF001


@pytest.mark.asyncio
async def test_fcm_watchdog_tracks_transport_and_polling_fallback(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="STARTING_TASKS")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    health_changes = MagicMock()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
            on_health_change=health_changes,
        )
        assert await manager.async_start() is True
        assert manager.status()["fallback_polling_active"] is True
        health_changes.assert_not_called()

        client.run_state = SimpleNamespace(name="STARTED")
        await manager._async_watchdog_iteration()  # noqa: SLF001
        assert manager.status()["listener_running"] is True
        assert manager.status()["last_connected_at"] is not None
        health_changes.assert_called_once_with(True)

        client.run_state = SimpleNamespace(name="RESETTING")
        await manager._async_watchdog_iteration()  # noqa: SLF001
        assert manager.status()["listener_running"] is False
        assert manager.status()["fallback_polling_active"] is True
        assert manager.status()["last_disconnected_at"] is not None
        assert health_changes.call_args_list[-1].args == (False,)
        assert client.stop.await_count == 0

        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_watchdog_restarts_terminal_client_and_counts_reconnect(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    first = MagicMock()
    first.checkin_or_register = AsyncMock(return_value="token-1")
    first.start = AsyncMock()
    first.stop = AsyncMock()
    first.run_state = SimpleNamespace(name="STARTED")
    replacement = MagicMock()
    replacement.checkin_or_register = AsyncMock(return_value="token-2")
    replacement.start = AsyncMock()
    replacement.stop = AsyncMock()
    replacement.run_state = SimpleNamespace(name="STARTING_TASKS")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    health_changes = MagicMock()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            side_effect=(first, replacement),
        ) as client_cls,
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
        patch("custom_components.ufanet_intercom.fcm.FCM_RESTART_BASE_SECONDS", 0),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
            on_health_change=health_changes,
        )
        assert await manager.async_start() is True
        first.run_state = SimpleNamespace(name="STOPPED")

        await manager._async_watchdog_iteration()  # noqa: SLF001

        assert client_cls.call_count == 2
        first.stop.assert_awaited_once()
        assert manager.status()["listener_running"] is False
        replacement.run_state = SimpleNamespace(name="STARTED")
        await manager._async_watchdog_iteration()  # noqa: SLF001
        assert manager.status()["listener_running"] is True
        assert manager.status()["reconnect_count"] == 1
        assert manager.status()["consecutive_failures"] == 0
        assert [call.args for call in health_changes.call_args_list] == [
            (True,),
            (False,),
            (True,),
        ]

        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_watchdog_opens_and_closes_repair_issue(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="STARTING_TASKS")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    entry = _entry()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
        patch("custom_components.ufanet_intercom.fcm.FCM_REPAIR_AFTER_SECONDS", 0),
    ):
        manager = UfanetFcmManager(
            hass,
            entry,
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is True
        await manager._async_watchdog_iteration()  # noqa: SLF001

        issue_id = f"fcm_listener_unavailable_{entry.entry_id}"
        registry = ir.async_get(hass)
        assert registry.async_get_issue(DOMAIN, issue_id) is not None

        client.run_state = SimpleNamespace(name="STARTED")
        await manager._async_watchdog_iteration()  # noqa: SLF001
        assert registry.async_get_issue(DOMAIN, issue_id) is None

        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_recovers_invalid_private_state_and_reports_reason(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value={"ufanet_device_id": 12345})
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="STARTED")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    entry = _entry()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            entry,
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is True

        status = manager.status()
        assert status["state_recovered"] is True
        assert status["state_recovery_reason"] == "invalid_schema"
        assert isinstance(manager._state["ufanet_device_id"], str)  # noqa: SLF001
        assert manager._state["ufanet_device_id"] != "12345"  # noqa: SLF001
        issue_id = f"fcm_state_recovered_{entry.entry_id}"
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
        assert "12345" not in str(status)

        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_clean_state_clears_previous_recovery_issue(hass) -> None:
    entry = _entry()
    issue_id = f"fcm_state_recovered_{entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="fcm_state_recovered",
        translation_placeholders={"entry_title": "test"},
    )
    store = MagicMock()
    store.async_load = AsyncMock(
        return_value={
            "fcm_credentials": None,
            "persistent_ids": [],
            "ufanet_device_id": "Home Assistant_00000000-0000-4000-8000-000000000001",
            "ufanet_device_title": "Home Assistant",
            "firebase_config_fingerprint": None,
        }
    )
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="STARTED")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            entry,
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is True
        assert manager.status()["state_recovered"] is False
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None

        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_unregister_removes_only_owned_state(hass) -> None:
    store = MagicMock()
    store.async_save = AsyncMock()
    store.async_remove = AsyncMock()
    api = MagicMock()
    api.async_unregister_fcm_device = AsyncMock()
    entry = _entry()

    with patch("custom_components.ufanet_intercom.fcm.Store", return_value=store):
        manager = UfanetFcmManager(
            hass,
            entry,
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        manager._state = {  # noqa: SLF001
            "ufanet_device_id": (
                "Home Assistant_00000000-0000-4000-8000-000000000002"
            ),
            "unregister_pending": False,
        }

        assert await manager.async_unregister() is True

    api.async_unregister_fcm_device.assert_awaited_once_with(
        device_id="Home Assistant_00000000-0000-4000-8000-000000000002"
    )
    store.async_remove.assert_awaited_once_with()
    assert manager.status()["unregister_pending"] is False
    assert manager.status()["last_unregistration_succeeded"] is True


@pytest.mark.asyncio
async def test_fcm_unregister_failure_keeps_state_for_retry_and_opens_repair(
    hass,
) -> None:
    store = MagicMock()
    store.async_save = AsyncMock()
    store.async_remove = AsyncMock()
    api = MagicMock()
    api.async_unregister_fcm_device = AsyncMock(side_effect=RuntimeError("offline"))
    entry = _entry()

    with patch("custom_components.ufanet_intercom.fcm.Store", return_value=store):
        manager = UfanetFcmManager(
            hass,
            entry,
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        manager._state = {  # noqa: SLF001
            "ufanet_device_id": (
                "Home Assistant_00000000-0000-4000-8000-000000000003"
            ),
            "unregister_pending": False,
        }

        assert await manager.async_unregister() is False

    store.async_remove.assert_not_awaited()
    assert manager.status()["unregister_pending"] is True
    assert manager.status()["last_unregistration_succeeded"] is False
    assert manager.status()["last_unregistration_error_type"] == "RuntimeError"
    issue_id = f"fcm_unregister_failed_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None


@pytest.mark.asyncio
async def test_pending_fcm_unregister_is_retried_and_local_state_removed(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(
        return_value={
            "ufanet_device_id": (
                "Home Assistant_00000000-0000-4000-8000-000000000004"
            ),
            "unregister_pending": True,
        }
    )
    store.async_remove = AsyncMock()
    api = MagicMock()
    api.async_unregister_fcm_device = AsyncMock()
    entry = _entry()

    with patch("custom_components.ufanet_intercom.fcm.Store", return_value=store):
        assert await async_retry_pending_fcm_unregister(hass, entry, api) is False

    api.async_unregister_fcm_device.assert_awaited_once_with(
        device_id="Home Assistant_00000000-0000-4000-8000-000000000004"
    )
    store.async_remove.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_entry_removal_never_unregisters_unowned_device_id(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(
        return_value={
            "ufanet_device_id": "untrusted-device-id",
            "unregister_pending": True,
        }
    )
    store.async_remove = AsyncMock()
    api = MagicMock()
    api.async_unregister_fcm_device = AsyncMock()
    entry = _entry()

    with patch("custom_components.ufanet_intercom.fcm.Store", return_value=store):
        await async_remove_stored_fcm_registration(hass, entry, api)

    api.async_unregister_fcm_device.assert_not_awaited()
    store.async_remove.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_entry_removal_unregisters_owned_device_before_local_cleanup(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(
        return_value={
            "ufanet_device_id": (
                "Home Assistant_00000000-0000-4000-8000-000000000005"
            )
        }
    )
    store.async_remove = AsyncMock()
    api = MagicMock()
    api.async_unregister_fcm_device = AsyncMock()
    entry = _entry()

    with patch("custom_components.ufanet_intercom.fcm.Store", return_value=store):
        await async_remove_stored_fcm_registration(hass, entry, api)

    api.async_unregister_fcm_device.assert_awaited_once_with(
        device_id="Home Assistant_00000000-0000-4000-8000-000000000005"
    )
    store.async_remove.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_firebase_identity_change_reuses_owned_ufanet_device_id(hass) -> None:
    owned_device_id = "Home Assistant_00000000-0000-4000-8000-000000000006"
    store = MagicMock()
    store.async_load = AsyncMock(
        return_value={
            "fcm_credentials": {"private": "credential"},
            "persistent_ids": ["persistent"],
            "ufanet_device_id": owned_device_id,
            "ufanet_device_title": "Home Assistant",
            "firebase_config_fingerprint": "different-fingerprint",
            "unregister_pending": False,
        }
    )
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="new-token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="STARTED")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is True

        api.async_register_fcm_device.assert_awaited_once_with(
            token="new-token",
            device_id=owned_device_id,
            title="Home Assistant",
            application=FIREBASE_CONFIG["package_name"],
        )
        assert manager.status()["state_recovery_reason"] == (
            "firebase_identity_changed"
        )

        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_authorized_device_verification_is_privacy_safe(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="fcm-token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="RUNNING")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    api.async_get_fcm_authorization_status = AsyncMock(
        return_value={
            "call_access": True,
            "last_update": "2000-01-01T00:00:00Z",
        }
    )

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is True
        check_task = manager._authorized_device_check_task  # noqa: SLF001
        assert check_task is not None
        await check_task

        status = manager.status()
        owned_device_id = manager._state["ufanet_device_id"]  # noqa: SLF001
        assert status["authorized_device_check_succeeded"] is True
        assert status["authorized_device_registered"] is True
        assert status["authorized_device_call_access"] is True
        assert status["authorized_device_last_update_age"] == "gt_90d"
        assert status["authorized_device_check_error_type"] is None
        assert owned_device_id not in str(status)
        assert "2000-01-01T00:00:00Z" not in str(status)
        api.async_get_fcm_authorization_status.assert_awaited_once_with(
            device_id=owned_device_id
        )

        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_authorized_device_verification_failure_is_non_fatal(hass) -> None:
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="fcm-token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="RUNNING")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    api.async_get_fcm_authorization_status = AsyncMock(
        side_effect=RuntimeError("private provider response")
    )

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is True
        check_task = manager._authorized_device_check_task  # noqa: SLF001
        assert check_task is not None
        await check_task
        status = manager.status()
        assert status["active"] is True
        assert status["authorized_device_check_succeeded"] is False
        assert status["authorized_device_registered"] is None
        assert status["authorized_device_call_access"] is None
        assert status["authorized_device_last_update_age"] is None
        assert status["authorized_device_check_error_type"] == "RuntimeError"
        assert "private provider response" not in str(status)
        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_authorization_check_runs_after_listener_start(hass) -> None:
    order: list[str] = []
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="fcm-token")

    async def start_listener() -> None:
        order.append("listener_start")

    async def verify_registration(**_kwargs) -> dict[str, object]:
        order.append("authorization_check")
        return {
            "call_access": True,
            "last_update": "2026-09-02T12:34:56Z",
        }

    client.start = AsyncMock(side_effect=start_listener)
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="RUNNING")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()
    api.async_get_fcm_authorization_status = AsyncMock(
        side_effect=verify_registration
    )

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        assert await manager.async_start() is True
        check_task = manager._authorized_device_check_task  # noqa: SLF001
        assert check_task is not None
        await check_task
        assert order == ["listener_start", "authorization_check"]
        await manager.async_stop()


@pytest.mark.asyncio
async def test_fcm_authorization_check_does_not_block_async_start(hass) -> None:
    check_started = asyncio.Event()
    release_check = asyncio.Event()
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    client = MagicMock()
    client.checkin_or_register = AsyncMock(return_value="fcm-token")
    client.start = AsyncMock()
    client.stop = AsyncMock()
    client.run_state = SimpleNamespace(name="RUNNING")
    api = MagicMock()
    api.async_register_fcm_device = AsyncMock()

    async def verify_registration(**_kwargs) -> dict[str, object]:
        check_started.set()
        await release_check.wait()
        return {
            "call_access": True,
            "last_update": "2026-09-02T12:34:56Z",
        }

    api.async_get_fcm_authorization_status = AsyncMock(
        side_effect=verify_registration
    )

    with (
        patch("custom_components.ufanet_intercom.fcm.Store", return_value=store),
        patch(
            "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
            return_value=client,
        ),
        patch("custom_components.ufanet_intercom.fcm.FcmRegisterConfig"),
        patch("custom_components.ufanet_intercom.fcm.async_get_clientsession"),
    ):
        manager = UfanetFcmManager(
            hass,
            _entry(),
            api,
            FIREBASE_CONFIG,
            AsyncMock(),
        )
        start_task = asyncio.create_task(manager.async_start())
        await asyncio.wait_for(check_started.wait(), timeout=1)
        await asyncio.sleep(0)
        assert start_task.done()
        assert await start_task is True
        assert manager.listener_started is True

        release_check.set()
        check_task = manager._authorized_device_check_task  # noqa: SLF001
        assert check_task is not None
        await check_task
        await manager.async_stop()


@pytest.mark.parametrize(
    ("age", "bucket"),
    [
        (timedelta(days=-1), "future"),
        (timedelta(hours=1), "le_24h"),
        (timedelta(days=3), "1_7d"),
        (timedelta(days=14), "7_30d"),
        (timedelta(days=60), "30_90d"),
        (timedelta(days=100), "gt_90d"),
    ],
)
def test_authorized_device_age_is_coarse(age, bucket):
    now = datetime.now(timezone.utc)
    assert _authorized_device_age_bucket((now - age).isoformat()) == bucket


@pytest.mark.parametrize("value", [None, " ", "2026-01-01T10:00:00"])
def test_authorized_device_timestamp_requires_a_timezone(value):
    with pytest.raises(ValueError):
        _authorized_device_age_bucket(value)


@pytest.mark.parametrize("state", [None, {"ufanet_device_id": f"{DEVICE_TITLE}_not-a-uuid"}])
def test_unowned_identifiers_are_never_returned(state):
    assert _owned_device_id(state) is None


@pytest.mark.parametrize(
    ("state", "reason"),
    [
        ("invalid", "invalid_schema"),
        ({"fcm_credentials": "bad", "firebase_config_fingerprint": [], "unregister_pending": "bad"}, "invalid_schema"),
    ],
)
def test_fcm_invalid_state_recovers_without_preserving_bad_values(state, reason):
    recovered, error = UfanetFcmManager._normalize_state(state)
    assert error == reason
    assert _owned_device_id(recovered)
    assert recovered["fcm_credentials"] is None
    assert recovered["firebase_config_fingerprint"] is None
    assert recovered["unregister_pending"] is False


@pytest.mark.parametrize(
    "failure", ["load", "unowned", "remote", "local removal"],
)
async def test_pending_cleanup_reports_only_required_retries(hass, failure):
    entry = _entry()
    owned = UfanetFcmManager._default_state()["ufanet_device_id"]
    state = {"ufanet_device_id": owned if failure != "unowned" else "", "unregister_pending": True}
    store = SimpleNamespace(
        async_load=AsyncMock(return_value=state, side_effect=OSError("store") if failure == "load" else None),
        async_remove=AsyncMock(side_effect=OSError("remove") if failure == "local removal" else None),
    )
    api = SimpleNamespace(
        async_unregister_fcm_device=AsyncMock(side_effect=OSError("provider") if failure == "remote" else None),
    )
    with patch("custom_components.ufanet_intercom.fcm._fcm_store", return_value=store):
        pending = await async_retry_pending_fcm_unregister(hass, entry, api)
    assert pending is (failure != "local removal")
    if failure in ("load", "unowned"):
        api.async_unregister_fcm_device.assert_not_awaited()
    else:
        api.async_unregister_fcm_device.assert_awaited_once_with(device_id=owned)


@pytest.mark.parametrize("failure", ["load", "remote", "remove"])
async def test_fcm_entry_removal_handles_unavailable_provider_or_store(hass, failure):
    store = SimpleNamespace(
        async_load=AsyncMock(
            return_value=UfanetFcmManager._default_state(),
            side_effect=OSError("load") if failure == "load" else None,
        ),
        async_remove=AsyncMock(side_effect=OSError("remove") if failure == "remove" else None),
    )
    api = SimpleNamespace(
        async_unregister_fcm_device=AsyncMock(side_effect=OSError("remote") if failure == "remote" else None),
    )
    with patch("custom_components.ufanet_intercom.fcm._fcm_store", return_value=store):
        await async_remove_stored_fcm_registration(hass, _entry(), api)
    store.async_remove.assert_awaited_once()
    assert api.async_unregister_fcm_device.await_count == int(failure != "load")


@pytest.fixture
def isolated_fcm(hass):
    api = MagicMock()
    api.async_unregister_fcm_device = AsyncMock()
    api.async_get_fcm_authorization_status = AsyncMock(return_value=None)
    manager = UfanetFcmManager(hass, _entry(), api, FIREBASE_CONFIG, AsyncMock())
    manager._store = SimpleNamespace(
        async_load=AsyncMock(),
        async_save=AsyncMock(),
        async_remove=AsyncMock(),
    )
    return manager


async def test_status_distinguishes_invalid_owned_id_from_missing_registration(isolated_fcm):
    manager = isolated_fcm
    manager._state = {}
    await manager._async_refresh_authorized_device_status()
    assert manager.authorized_device_check_error_type == "InvalidOwnedDeviceId"
    manager.api.async_get_fcm_authorization_status.assert_not_awaited()
    manager._state = manager._default_state()
    assert manager.owned_device_id == manager._state["ufanet_device_id"]
    await manager._async_refresh_authorized_device_status()
    assert manager.authorized_device_check_succeeded
    assert manager.authorized_device_registered is False


@pytest.mark.parametrize("valid", [True, False])
async def test_unregister_recovery_reports_progress_independently_of_store_errors(isolated_fcm, valid):
    manager = isolated_fcm
    manager._state = manager._default_state() if valid else {}
    manager._store.async_remove.side_effect = OSError("fixture disk")
    assert await manager.async_unregister() is valid
    assert manager.last_unregistration_succeeded is valid
    assert manager.api.async_unregister_fcm_device.await_count == int(valid)


async def test_fcm_state_load_failure_leaves_polling_active(isolated_fcm):
    manager = isolated_fcm
    manager._store.async_load.side_effect = OSError("fixture")
    manager._async_attempt_start = AsyncMock(return_value=False)
    assert not await manager.async_start()
    assert manager.state_recovery_reason == "load_error"
    assert manager.fallback_polling_active
    await manager.async_stop()


async def test_watchdog_survives_iteration_failure_then_stops(isolated_fcm):
    manager = isolated_fcm

    async def iteration():
        if manager.last_error_type is None:
            raise RuntimeError("fixture failure")
        manager._stopping = True

    manager._async_watchdog_iteration = AsyncMock(side_effect=iteration)
    with patch("custom_components.ufanet_intercom.fcm.asyncio.sleep", AsyncMock()):
        await manager._async_watchdog_loop()
    assert manager.last_error_type == "RuntimeError"
    assert manager._async_watchdog_iteration.await_count == 2
    assert not manager.watchdog_running
    manager._async_watchdog_iteration.side_effect = None


async def test_transport_enters_polling_and_survives_health_callback_failure(isolated_fcm):
    manager = isolated_fcm
    manager._unhealthy_since = None
    assert not await manager._async_evaluate_transport()
    assert manager._unhealthy_since is not None
    manager._client = SimpleNamespace(run_state="STARTED", stop=AsyncMock(side_effect=OSError("fixture")))
    manager.listener_started = True
    manager._on_health_change = MagicMock(side_effect=RuntimeError("fixture"))
    with patch("custom_components.ufanet_intercom.fcm.FCM_HEALTHY_STATES", {"STARTED"}):
        assert await manager._async_evaluate_transport()
    manager._on_health_change.assert_called_once_with(True)
    await manager._safe_stop_client()
    assert not manager.listener_started
    assert manager._client is None


async def test_shutdown_skips_restart_requested_by_watchdog(isolated_fcm):
    manager = isolated_fcm

    async def stop_during_delay(_seconds):
        manager._stopping = True

    manager._async_attempt_start = AsyncMock()
    with patch("custom_components.ufanet_intercom.fcm.asyncio.sleep", side_effect=stop_during_delay):
        await manager._async_watchdog_iteration()
        await manager._async_watchdog_iteration()
    manager._async_attempt_start.assert_not_awaited()


async def test_pushes_deduplicate_ids_and_persistence_failure_stays_optional(isolated_fcm, hass):
    manager = isolated_fcm
    manager._store.async_save.side_effect = OSError("fixture")
    manager._persist_credentials({"fixture": "data"})
    for persistent_id in ("id", "id", ""):
        manager._handle_push({}, persistent_id, None)
    await hass.async_block_till_done()
    assert manager._state["persistent_ids"] == ["id"]
    assert manager._state["fcm_credentials"] == {"fixture": "data"}
    assert manager.last_error_type == "OSError"
    assert manager.received_push_count == 3


async def test_sip_refresh_retries_after_callback_failure(isolated_fcm):
    manager = isolated_fcm
    manager._on_sip_push.side_effect = [OSError("fixture"), None]
    with (
        patch("custom_components.ufanet_intercom.fcm.SIP_REFRESH_DELAYS_SECONDS", [0, 1]),
        patch("custom_components.ufanet_intercom.fcm.asyncio.sleep", AsyncMock()),
    ):
        await manager._async_process_sip_push()
    assert manager._on_sip_push.await_count == 2
    assert manager.last_error_type is None


async def test_fcm_leaves_no_pending_authorization_lookup_after_cancellation(isolated_fcm):
    manager = isolated_fcm
    started = asyncio.Event()

    async def query(**_kwargs):
        started.set()
        await asyncio.Future()

    manager._state = manager._default_state()
    manager.api.async_get_fcm_authorization_status.side_effect = query
    manager._queue_authorized_device_status_refresh()
    await asyncio.wait_for(started.wait(), 1)
    task = manager._authorized_device_check_task
    await manager._async_cancel_authorized_device_check()
    assert task.cancelled()
    assert manager._authorized_device_check_task is None


async def test_fcm_recovers_non_list_persistent_ids_before_creating_client(isolated_fcm):
    manager = isolated_fcm
    manager._state = manager._default_state()
    manager._state["persistent_ids"] = None
    with patch(
        "custom_components.ufanet_intercom.fcm.UfanetFcmPushClient",
        side_effect=RuntimeError("fixture"),
    ):
        assert not await manager._async_attempt_start()
    assert manager._state["persistent_ids"] == []
    assert manager.last_error_type == "RuntimeError"


async def test_already_open_fcm_repair_issue_is_not_duplicated(isolated_fcm, monkeypatch):
    create_issue = MagicMock()
    monkeypatch.setattr("custom_components.ufanet_intercom.fcm.ir.async_create_issue", create_issue)
    isolated_fcm._create_repair_issue()
    isolated_fcm._create_repair_issue()
    create_issue.assert_called_once()


async def test_fcm_shutdown_can_flush_without_a_watchdog_and_coalesces_pending_saves(isolated_fcm):
    manager = isolated_fcm
    saving = asyncio.Event()
    release = asyncio.Event()

    async def save(_state):
        saving.set()
        await release.wait()

    manager._store.async_save.side_effect = save
    first = manager._queue_save()
    await asyncio.wait_for(saving.wait(), 1)
    assert manager._queue_save() is first
    release.set()
    await manager.async_stop()
    assert manager._store.async_save.await_count == 2
    assert manager._watchdog_task is None
