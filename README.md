# Ufanet Intercom for Home Assistant

**English** | [Русский](README_RU.md)

Custom Home Assistant integration for Ufanet / «Умный дом» intercoms using the cloud APIs used by the official mobile application.

> This is an independent community integration. It is not affiliated with or supported by Ufanet.

## Features

- UI setup with Ufanet contract/login and password.
- Door opening through Home Assistant `button` entities.
- Live UCAMS camera stream and snapshots.
- Account-wide discovery of standalone UCAMS cameras as separate privacy-safe Home Assistant devices.
- Native archive browsing with recording ranges, timeline zoom/pan, call markers, and read-only motion-event markers.
- Intercom call history, `ufanet_intercom_call`, native **Incoming call** / **Last call image** entities, a doorbell EventEntity and visual device trigger.
- Companion notification blueprint with immediate text delivery, private HA image replacement, optional guarded **Open door** action and direct **View camera** navigation.
- Opt-in Companion blueprint for camera notifications with live and archive links.
- Physical-key support for capable intercoms: read-only count/inventory, latest passage timestamp, passage EventEntity/device trigger, validation-only **Add physical key**, privacy-safe list/history/rename services using opaque `key_ref` values, and a **KEYS** Lovelace tab with selected-key passage history.
- Administrator-only balances, SmartMoney invoices, daily unpaid-invoice reminders and the Ufanet notification journal.
- Read-only UCAMS `motion_alarm` analytics with a **Motion detected** event entity, `ufanet_intercom_motion` event, visual device trigger and archive timeline markers.
- Selectable call updates: polling by default or experimental low-latency FCM with safety polling.
- Privacy-safe authorized-device management with canonical `logout_device` revocation, Home Assistant ownership protection, and a separate advanced FCM cleanup surface using opaque refs rather than raw provider IDs/tokens.
- Administrator-only temporary guest keys and accepted shared-access management.
- Archive export to Home Assistant Media with FFmpeg by default and optional direct UCAMS MP4.
- Persistent export media library with per-camera retention and size cleanup.
- Optional automatic MP4 saving around new intercom calls.
- Options Flow and privacy-conscious Home Assistant diagnostics.
- Unified Lovelace card: `custom:ufanet-intercom-card`.

## v0.34.0

**v0.34.0** adds HLS and RTSP selection, a unified call feed, contract details, balance history, FCM diagnostics and regional UCAMS discovery. [Changelog](CHANGELOG.md#0340)

### Upgrading from v0.32.1

- Update filters for `ufanet_intercom_call`, `ufanet_intercom_key_passage` and `ufanet_intercom_motion` to use the Home Assistant `device_id` or `intercom_ref` where present. These events no longer contain `skud_id` or `camera_number`.
- For bulk device revocation or FCM unregister, send the exact eligible opaque references from the latest inventory in `expected_refs` along with `confirm: true`. This replaces `expected_count`. [Device-management services](docs/api/fcm.md#home-assistant-device-management-services)
- After restarting Home Assistant, check the Lovelace resource version. The integration migrates the legacy **Devices** resource in storage mode.

### Earlier live validation

The **v0.32.0** release introduced standalone-camera support. Previously recorded live evidence includes:

- Android actionable incoming-call notifications from real Ufanet calls;
- guarded **Open door** physically opening the configured door and **View camera** opening the selected same-device camera;
- timeout, post-open replacement and second-call supersession without stale door actions;
- privacy-safe authorized-device management and the separately warned advanced FCM unregister path, including target refresh-chain behavior;
- physical-key capability, non-empty inventory, selected-key passage history and backend-verified rename;
- end-to-end enrollment of a genuinely unregistered physical key during the real 60-second `auto_collect/enable` window;
- real headless-FCM `reason=key_add` completion with the tested success rule (`key_status == 0` plus a parseable `key_id`), followed by healthy registered-key inventory;
- a separate no-key 60-second timeout in which no additional `reason=key_add` completion push was observed;
- repeated Lovelace reload/switch tests without reproducing the former **Configuration error**.

There are no remaining hard functional blockers under the published 0.32.0 scope. iOS actionable-notification delivery is not live-tested and is not claimed as Confirmed; physical-key deletion is deliberately unimplemented/out of scope; provider-specific enrollment failure payloads that were not observed are not inferred. Sanitized enrollment evidence is in `docs/api/key_enrollment_live_2026-09-09.md`; former pre-release audits are retained as historical snapshots in `docs/releases/`.

## Unofficial API documentation

The repository contains a maintained reverse-engineered reference for the Ufanet/UCAMS interfaces used by this integration:

- [API reference](docs/api/README.md)
- [API verification matrix](docs/api/STATUS.md)
- [Authentication and device authorization](docs/api/auth.md)
- [Account balances, SmartMoney invoices and notification journal](docs/api/account.md)
- [Physical keys and passage history](docs/api/keys.md)
- [FCM / push notifications](docs/api/fcm.md)
- [Security considerations](docs/api/security.md)
- [curl examples](docs/api/examples/curl.md)
- [Python read-only example](docs/api/examples/python.md)

The reference explicitly distinguishes **Confirmed**, **Observed**, **Inferred**,
**Experimental**, and **Not supported** behavior. State-changing behavior is not
promoted to Confirmed from decompiled-client evidence or green CI alone.

## Requirements

- Home Assistant **2026.8.0 or newer**.
- Network access from Home Assistant to `dom.ufanet.ru`, `cloud.ucams.ru` and the UCAMS media servers returned by the API.
- Experimental FCM additionally needs outbound HTTPS access to Google Firebase/GCM registration endpoints and TLS access to `mtalk.google.com:5228`.
- For MP4 export and last-call JPEG extraction: `ffmpeg` available in the Home Assistant runtime. Home Assistant OS/Container normally provides it; Core/venv installs may need an OS package.
- A Ufanet account/contract that already has access to the intercom in the official application.

## Installation

### Home Assistant Marketplace (recommended, 2026.11+)

1. Open **Settings → Marketplace** and search for **Ufanet Intercom**.
2. Open the integration, choose **Install**, confirm the version, and restart Home Assistant if requested.
3. If setup does not open automatically, go to **Settings → Devices & services → Add integration**.
4. Select **Ufanet Intercom** and enter the contract/login and password used by the official application.

No separate HACS installation or custom repository is needed. Starting with Home Assistant 2026.11, Marketplace replaces HACS and migrates existing installations automatically. Updates are available under **Settings → Updates**. See the [official Marketplace documentation](https://www.home-assistant.io/integrations/marketplace/).

### HACS (Home Assistant 2026.8–2026.10)

On these older supported Home Assistant versions, search for **Ufanet Intercom** in HACS, download the integration, restart Home Assistant, and add it in **Settings → Devices & services**.

### Manually

1. Copy `custom_components/ufanet_intercom` into your Home Assistant configuration directory:
   `config/custom_components/ufanet_intercom`.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration**.
4. Search for **Ufanet Intercom** and enter the same contract/login and password used by the official application.

## Lovelace card

Home Assistant registers and updates the card resources in Lovelace storage mode. For a manually managed resource, use this JavaScript module URL for v0.34.0.

```text
/ufanet_intercom/ufanet-archive-card.js?v=0.34.0
```

In storage mode the integration migrates the legacy **Devices** URL and removes duplicate Ufanet resources. For a manually managed **Devices** resource, use `/ufanet_intercom/ufanet-authorized-devices-card.js?v=0.34.0`.

Minimal card:

```yaml
type: custom:ufanet-intercom-card
entity: camera.YOUR_UFANET_CAMERA
default_tab: live
```

**Live** opens by default when `default_tab` is omitted. **Live**, **Archive**, and **Keys** are available in the main row. Open **More** for the other sections.

The intercom card includes these tabs.

- **LIVE** — video, door control, latest call and jump-to-call recording.
- **АРХИВ** — timeline, call/motion markers, MP4 export and export media library.
- **Calls** — unified read-only call history for administrators.
- **Services** and **Balance history** — contract details and transactions when supported by the account.
- **ГОСТИ** — shared invitations, accepted guest access, temporary keys and revoke actions.
- **УСТРОЙСТВА / DEVICES** — provider authorized-device inventory, Home Assistant ownership protection, canonical targeted/bulk `logout_device` revocation, plus a collapsed advanced FCM section for direct `DELETE /api/v0/fcm/` cleanup with an explicit refresh-authorization warning.
- **KEYS / КЛЮЧИ** — physical-key inventory, **All passages** or one key's history, enrollment on supported intercoms and rename for administrators through opaque `key_ref`.
- **BILLS / СЧЕТА** — account balances, SmartMoney invoices and links to the payment site for administrators.
- **NOTIFICATIONS / УВЕДОМЛЕНИЯ** — the account notification journal for administrators.
- **ДИАГНОСТИКА** — token-free runtime health, polling, FCM authorization state, UCAMS/archive status and autosave state.

### Live camera protocol

Open the **Stream** control below the live player to select HLS or RTSP, or restart the stream. HLS is the default. Select RTSP to use the low-latency source from UCAMS. Home Assistant remembers the choice for each camera and updates an open live stream. The `ufanet_intercom.set_live_protocol` action also accepts a live camera entity and `protocol: hls` or `protocol: rtsp`.

The archive puts the date, time and timeline below its player. Expand **Playback settings** to change the duration or step, or **Saved MP4s** to open the export library.

### Standalone UCAMS cameras (since v0.32.0)

When the account exposes UCAMS cameras that are not attached to an intercom, the integration creates separate Home Assistant devices for them. The same `custom:ufanet-intercom-card` configuration can point to a standalone live-camera entity. The card keeps the camera and account sections and hides door, call, guest, authorized-device, physical-key and intercom-diagnostics controls.

The standalone-camera path includes live HLS, JPEG snapshots, archive position/navigation, motion events and timeline markers, and manual MP4 export/library management. Home Assistant sees only a stable opaque camera reference; provider camera numbers, media tokens, server domains and raw analytics rows remain internal.

The PR #17 implementation was live-validated on 2026-09-15: discovery without duplicating the intercom camera, live video, snapshots, archive seeking and controls, motion handling/timeline, MP4 export/library operations, Lovelace refreshes and persistence after a full Home Assistant restart all completed without reported issues. This evidence applies to the tested account and shipped in v0.32.0.

## Options

Open **Settings → Devices & services → Ufanet Intercom → Configure**.

Important options include the call update mode, polling interval, call archive lead,
archive duration/step, MP4 retention/size limits and automatic call-video saving.
YAML values on a particular card remain local overrides where supported.

### Call update modes

- **`polling` (default)** reads `call-history` at the configured interval and needs no additional setup.
- **`fcm` (experimental)** uses a local headless FCM receiver as a low-latency wake-up signal. `call-history` remains authoritative. Normal polling stays active until the listener confirms MCS connectivity and is restored automatically on disconnect; while FCM is healthy, a 300-second safety poll remains active.

The FCM watchdog distinguishes task startup from an established transport, lets the library handle short reconnects, and recreates a terminal/stalled listener with backoff. Repairs warnings cover prolonged listener failure, recovered private state and pending unregister cleanup without exposing credentials or push payloads.

FCM configuration values are not distributed by this repository. Advanced users extract them locally from their own decompiled copy of the official Android app:

```bash
python tools/research/fcm_probe_py/extract_firebase_config.py /path/to/decompiled-app -o firebase_config.json
```

Copy the result to `/config/ufanet_intercom/firebase_config.json`, choose `fcm`, and keep the default relative path `ufanet_intercom/firebase_config.json`. The integration reads the file but does not copy Firebase values into ConfigEntry or diagnostics. See [FCM API notes](docs/api/fcm.md).

### Native FCM diagnostics

One diagnostic device per integration account exposes FCM health (polling, configuration error, healthy, fallback or error), transport state, reconnects, consecutive failures, total and SIP push counts, last push timestamps, current call-history polling interval and a fallback binary sensor. The latter is on only when FCM was requested but normal polling is used as fallback; intentionally selected polling is not an error. When FCM is not available, transport, counters and timestamps are unknown. Counters are process-local and reset after an integration reload. The account-level metrics sample in-memory state every 15 seconds without API requests, credentials or message contents. Healthy FCM still retains safety polling. Enable/use the diagnostic entities in dashboards and automations; no administrator token or REST diagnostics sensor is needed.

### Unified intercom call feed

Open **More → Calls** to see recent calls across all loaded Ufanet accounts. To display the feed separately, add this Lovelace card.

```yaml
type: custom:ufanet-call-feed-card
limit: 50
```

The card is included in the existing archive card resource. Optionally select one account with `config_entry_id`; omit it for all accounts. The default card uses the call coordinator's existing in-memory history and incoming call events; **Load history** explicitly requests up to four pages (25 records each) per selected account, cached for 60 seconds. No additional polling is scheduled. Times are displayed in the Home Assistant configured timezone. The read-only `ufanet_intercom.get_call_feed` service and card are administrator-only, return no media URLs, flat numbers, or provider camera identifiers and cannot open doors. History is bounded to 100 unique calls, and incomplete account refreshes preserve available data.

## Incoming-call automations and Companion notifications

Every intercom with call history has an **Incoming call** binary sensor and matching visual device trigger. A native doorbell EventEntity represents the same confirmed call with Home Assistant's `ring` event type.

The **Last call image** entity privately downloads the tokenized provider preview, decodes a JPEG through local `ffmpeg` using an anonymous seekable source, and keeps only the JPEG in memory. Tokenized preview/archive URLs are not published through entity state or `ufanet_intercom_call`.

The recommended blueprint is [`incoming_call_notification.yaml`](blueprints/automation/ufanet_intercom/incoming_call_notification.yaml). Select the intercom, Companion device, matching **Last call** / **Last call image**, and optionally the matching live camera, exact same-device **Open door** button, image delay, action timeout, dashboard fallback URI and Android notification channel.

The blueprint sends text immediately, then replaces the same stable-tag notification with the private HA image when ready. On a real call the optional **Open door** action is accepted only for the configured timeout and only when the button belongs to the same Home Assistant device. Membership is revalidated immediately before `button.press`. A manual blueprint run deliberately has **no physical door action**.

**View camera** opens the selected live camera through Home Assistant More Info using `more-info-entity-id`; if the selection is missing/mismatched, navigation falls back to the configured dashboard URI. Because one Ufanet device can expose live and archive cameras, select the live entity explicitly.

Android has been live-tested through the complete v0.31.0 validation action lifecycle, including second-call supersession and post-open replacement. The only unperformed notification case is a negative test requiring a second Ufanet device; that live test was explicitly waived after the documented targeted security review, without waiving the same-device/cross-device runtime guards. The payload uses the shared Android/iOS Companion action schema, but iOS action delivery has not been live-tested and is not claimed as such. See [docs/notifications.md](docs/notifications.md).

## Camera notifications with live and archive links

The [Ufanet camera notification blueprint](blueprints/automation/ufanet_intercom/camera_notification.yaml) sends a Companion notification for a Ufanet camera event. Select the camera or intercom, the phone, and the dashboard view containing that device's card. Receiving these events requires the integration's FCM mode.

Tapping an `online` notification opens LIVE. Tapping `archive` opens the recording up to 18 seconds before the event in the same contiguous range. The card reports when that recording is unavailable. [Camera notification setup](docs/notifications.md#camera-notifications)

Android Companion delivery and both links were verified with test events sent from Home Assistant. The camera blueprint remains experimental pending a live check starting from Ufanet FCM.

## Physical keys and passage events

For every intercom advertising key-recording support, the integration creates:

- **Physical keys** — numeric count plus read-only `keys` rows containing only `name` and UTC `created_at`;
- **Last key passage** — latest known passage timestamp;
- **Physical key passage** EventEntity and matching visual device trigger.

The dedicated coordinator polls every 60 seconds and tracks capability, inventory and passage-history health independently. The first successful history poll establishes a baseline. A private cursor prevents duplicate passage delivery after reloads. The passage EventEntity exposes `key_name` and `occurred_at`. Bus events also include routing metadata such as `intercom_ref` and, when available, the Home Assistant `device_id`.

Read-only key and passage behavior is live-confirmed on a non-empty account:

- `/api/v4/key/list/` returned a real key with `id`, `external_id`, `name`, `create_date`, and `devices`;
- `/api/v4/key/skud/<id>/key/pass_history/` returned real passage rows;
- live passage `key` is a numeric JSON string;
- Android-compatible selected-key filtering uses `filters.key=<external_id>`;
- selecting the key in Lovelace loaded its passage times below the list;
- the printed number on that physical key did not match the candidate server identifier values, while its `external_id` continued to select the correct updating history.

Each key in `ufanet_intercom.list_physical_keys` has an opaque `key_ref`, `name` and `created_at`. Both provider `id` and `external_id` remain private. Live testing showed that neither identifier should be presented as the printed key number.

The integration exposes **Add physical key** (`mdi:key-plus`) only for supported intercoms. It mirrors the Android-observed 60-second `auto_collect/enable` flow. A successful button request means only that enrollment mode was armed; the new key still has to be presented to the reader within 60 seconds. End-to-end live testing confirmed that a genuinely unregistered key can then be registered successfully through this flow.

The FCM listener recognizes `reason=key_add`, refreshes the key inventory immediately and emits the account-level, privacy-minimized `ufanet_intercom_key_enrollment` event. The tested success path is **Confirmed** by a real new-key enrollment and headless-FCM completion. Private provider identifiers, raw message text and push payload are not published; unobserved provider-specific error payloads are not inferred.

`ufanet_intercom.rename_physical_key` takes the Home Assistant `device_id`, the `key_ref` and `new_name`. It refreshes the inventory, resolves the reference within the selected intercom and sends the provider edit request once. Controlled live testing confirmed that `/api/v4/key/edit/` can change the selected key name. The service performs bounded read-only refresh retries and reports success only after it finds the requested name. This verification also passed live testing.

The **KEYS** tab uses these response services. Select **All passages** for the intercom journal or select a key for its history. The journal shows names from the inventory of keys assigned to the intercom. **Add key** calls that device's Home Assistant enrollment button and shows the 60-second countdown. Rename requires explicit confirmation and accepts success only when the backend returns `verified: true`. [Physical-key documentation](docs/api/keys.md)

The rename action depends on the assigned-key inventory and administrator access. The provider can still refuse the write, as observed on a shared intercom. The card reports the refusal and leaves **Refresh** available during a pending rename.

## Motion analytics

For cameras that explicitly advertise the live-confirmed `motion_alarm` capability, the integration creates a **Motion detected** EventEntity/device trigger and the privacy-minimized `ufanet_intercom_motion` bus event. The archive timeline can also show read-only motion timestamps. Provider camera/cursor IDs, screenshots, recognition data and raw history are not exposed. See [docs/api/analytics.md](docs/api/analytics.md).

## Automatic call recording and local media

Automatic call-video saving is disabled by default. When enabled, a call is exported asynchronously after the requested post-call interval is present in UCAMS archive. The raw call UUID is hashed before local filename deduplication.

Manual and automatic MP4 exports are stored under Home Assistant Media in `ufanet_intercom/`. The Archive tab lists only exports for the selected camera and supports open/download/delete plus configured retention/size cleanup.

Enable **Try direct UCAMS MP4 export (experimental)** to try direct download for clips of at least 20 seconds after clipping to a contiguous recording range. Shorter clips and failed direct downloads use HLS and FFmpeg. Both paths use the same media library and retention settings. [Archive export details](docs/api/archive.md#direct-mp4-with-token_d)

## Bills and payments

Open **Bills** in the intercom card to use the account associated with that device. For a separate card, add **Ufanet bills and payments** to a Home Assistant dashboard, or use:

```yaml
type: custom:ufanet-billing-card
```

Select **Load** to see contract balances and SmartMoney invoices, including their amounts, dates and payment status. For a separate card with multiple Ufanet integration entries, set `config_entry_id` to the Home Assistant configuration entry ID.

The background check reads invoices on first start and every 24 hours. An awaiting or failed payment produces one persistent Home Assistant notification per account. A successful check that finds no unpaid invoices clears it. The schedule survives Home Assistant restarts. [Billing and notification services](docs/api/account.md#home-assistant-services)

The monitor retries a temporary failure once after 30 minutes and keeps the existing reminder until a check succeeds. The billing card displays the time of the last successful automatic check.

Billing information is available to Home Assistant administrators. The card loads it when you select **Load**, **Refresh** or change pages. It links to the official Ufanet account and offers an existing T-Bank checkout link for an invoice awaiting payment. Payment details and confirmation stay on the payment site. [Ufanet payment options](https://help.ufanet.ru/balance/pay2)


### Contract service details

Administrators can open **More → Services** or **More → Balance history** in the intercom card for the selected device’s account.

Use the administrator-only service `ufanet_intercom.get_contract_details` to read the available contracts, service status, tariffs, costs, and paid-period end times. The independent card can show all contracts or automatically select the contracts whose provider address matches an explicit address:

```yaml
type: custom:ufanet-contract-details-card
# Optional: select the full provider address without hard-coding account numbers.
# address: "Example City, Example Street, 1"
# config_entry_id: "<HA configuration entry ID>"
```

Select **Load** or **Refresh**. The all-contract view includes the balance-only entries even when service details are unavailable. Address matching normalizes letter case, spaces and comma spacing; it does not guess equivalent addresses. Payment candidates appear first. Existing invoice and notification cards are unchanged.

Partial responses mark unavailable contracts explicitly. The `alerts` list estimates a shortage only for positive-cost services near the end of their paid period (within 3 days); a provider recommendation, when positive, also qualifies. A recently disabled service with a positive provider recommendation can qualify. `signature` is an opaque stable hash of contract, service, local due date and alert state for deduplication. Use an HA automation on a daily time trigger: call the service with `response_variable`, require `complete: true`, compare `signature` to the last saved value, and send a notification only when the non-empty signature differs. Clear the saved signature when a complete check returns no alerts. Partial responses never produce or clear payment warnings. No payments, renewals, or service changes are performed.

The service calls the provider's authorized contract index and then reads the detail endpoint (a read-only POST) for each discovered reference. It returns only display fields to administrators; raw provider identifiers, phone numbers, tokens and unrelated financial records are not exposed. The computed shortage is an estimate, not an invoice or payment request; verify actual amounts in the official account.

### Balance history and refresh cadence

Availability depends on the account. If the provider denies service details, the Services card shows available balances. If the portal rejects a login, the history card explains the issue and links to the Ufanet portal.

Administrators can use `ufanet_intercom.get_billing_history` (1–12 calendar months, default 12) or add the card below. It shows charges, payments, refunds and operation details, with optional account selection. Missing months remain unavailable, and the current month is incomplete. Only sanitized values are returned; no receipts, payment comments or credentials are exposed. The web history endpoint uses the same configured Ufanet username/password against the fixed first-party `my.ufanet.ru` origin, independently of the intercom token.

```yaml
type: custom:ufanet-billing-history-card
```

Contract details and history default to a 24-hour in-memory cache and a shared on-demand balance check (30 minutes). In the integration options, configure the balance-check interval (5–1440 minutes) and full cache lifetime (1–72 hours) per account. The effective balance-check interval cannot exceed the full cache lifetime. Changes in the contract list or monetary balances invalidate the cache. Refresh forces a new fetch. The existing billing service accepts optional `include_invoices: false` for balance-only requests. Payment actions are not automated.

## Ufanet notifications

Open **Notifications** in the intercom card and select **Load** to see notification titles, messages and timestamps from the associated Ufanet account. This journal requires a Home Assistant administrator.

For a separate dashboard card, use `type: custom:ufanet-notifications-card`. With multiple Ufanet integration entries, set `config_entry_id` to the desired Home Assistant entry ID.

## Security notes

- Ufanet/UCAMS JWTs and Firebase/FCM credentials are not intentionally exposed by diagnostics.
- Generated guest links are access capabilities and should be treated as temporary credentials.
- Opening the door is a real physical action; the card/notification require explicit user interaction and notification actions add same-device guards.
- Starting physical-key enrollment changes access-control state and must not be used as a health check or automatic action.
- Provider physical-key IDs, including `external_id`, remain private and are not exposed in public service responses, sensor attributes, events or diagnostics.
- Public physical-key management uses only an intercom-scoped opaque `key_ref`; rename refreshes inventory before mutation, sends one provider write, and verifies the result through bounded read-only refresh retries.
- Tokenized call-media URLs remain internal runtime data; only the generated last-call JPEG is cached for the image entity.
- Authorized-device management exposes `authorization_ref`; advanced FCM cleanup exposes `fcm_ref`; neither exposes raw provider device IDs or tokens. Both tested destructive paths invalidate the target refresh authorization while an issued access JWT may remain temporarily usable.
- Motion analytics stores provider cursor data only in private storage and publishes only normalized timestamps.

See [docs/api/security.md](docs/api/security.md) for the detailed boundaries.

## Troubleshooting

Run the repository self-check before reporting packaging/frontend problems:

```bash
python scripts/release_check.py
```

Use either the **ДИАГНОСТИКА** card tab or **Download diagnostics** on the integration/device page for privacy-redacted support data.

If local `ffmpeg` is unavailable or last-call JPEG extraction repeatedly fails, Home Assistant creates a Repairs warning. Call detection, archive viewing and door control remain available; the warning closes automatically after image extraction recovers.

## Development / release validation

`python scripts/release_check.py --strict-hacs` plus GitHub CI validates packaging, Python/JSON/JavaScript, card method/service references, HACS/Hassfest and release version consistency.

**Green CI does not replace required physical/live validation.** Before tagging a release, resolve the active PR's `REQUIRED VALIDATION BEFORE ANY RELEASE` checklist, update evidence labels/documents/CHANGELOG, then bump all release-facing versions and cache-bust URLs together on the exact release candidate. See [PUBLISHING.md](PUBLISHING.md).

## License

Licensed under the [MIT License](LICENSE).

Copyright © 2026 [alphazulu](https://github.com/alphazulu).

Commercial use, modification, redistribution, sublicensing, and inclusion in proprietary products are permitted. The copyright notice and MIT permission notice must be retained in copies or substantial portions of the software.

## Repository

https://github.com/alphazulu/ufanet-intercom-home-assistant
