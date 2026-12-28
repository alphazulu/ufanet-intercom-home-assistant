# Changelog

## 0.34.0

- Discover the regional UCAMS origin from trusted contract metadata and separate media authorization failures from account reauthentication. [#22](https://github.com/alphazulu/ufanet-intercom-home-assistant/pull/22)
- Add admin-only contract service details, payment estimates and up to 12 months of balance history. Manual refresh bypasses the shared per-account cache. Account permissions determine access to service details and the separate web portal used for history. [#23](https://github.com/alphazulu/ufanet-intercom-home-assistant/pull/23)
- Add ten native FCM diagnostics per account using in-memory state. [#24](https://github.com/alphazulu/ufanet-intercom-home-assistant/pull/24)
- Add an admin-only unified call feed with bounded on-demand history and a generic label for unnamed devices. [#25](https://github.com/alphazulu/ufanet-intercom-home-assistant/pull/25)
- Use the current Home Assistant device ownership field with compatibility for earlier and composite devices.
- Open LIVE by default in the intercom card and place secondary sections behind a compact More control.
- Put door control and the latest call next to the live player, group stream controls, and move archive playback ahead of the timeline and expandable options.
- Added per-camera HLS and RTSP selection for live video in Home Assistant and the Lovelace card.
- Migrate legacy Devices card URLs and consolidate duplicate Ufanet modules in Lovelace storage. Keep the legacy Devices URL available for YAML-managed dashboards.
- Retry a transient daily invoice check once after 30 minutes and show the last successful automatic check in the billing card.
- Verified Android Companion notification delivery and navigation to live video and a previous-day recording using test events fired in Home Assistant.
- Camera notifications triggered by real Ufanet FCM messages remain experimental. The Android validation started with Home Assistant test events.

## 0.33.0

- Added the admin-only **Bills** and **Notifications** tabs and standalone cards. They show account balances, SmartMoney invoices and the Ufanet notification journal. Home Assistant checks for unpaid invoices every 24 hours. An invoice awaiting payment can link to an existing checkout on the payment provider's site.
- Added an opt-in Companion blueprint that opens the matching intercom or standalone camera on **LIVE** or at an event in **ARCHIVE**. Camera events use Home Assistant device IDs. Dashboard navigation was checked on Home Assistant. End-to-end Companion delivery of the new blueprint is still experimental.
- Fixed FCM decryption for messages with multi-parameter encryption headers and start the listener after the camera platforms are ready.
- Fixed physical-key renaming to report rejected writes even when Ufanet returns HTTP 200. Refresh remains available during a rename, and the card can load passage history across accessible keys.
- Added optional direct UCAMS MP4 export for clips of at least 20 seconds after trimming to a recording range. The existing HLS and FFmpeg path handles shorter clips and download failures.
- Tightened account and camera service permissions and removed raw provider IDs from public call, key passage and motion events. Update event filters to use Home Assistant `device_id` or `intercom_ref`. Bulk device revocation and FCM unregister now require `expected_refs` from the last inventory response.
- Synchronized Lovelace resource versions with the integration. The upgrade instructions cover manually managed resources and the legacy **Devices** URL. [Lovelace resources](README.md#lovelace-card)

## 0.32.1

- Replaced direct `zoneinfo.ZoneInfo` construction in asynchronous archive, call-history and motion service handlers with Home Assistant's non-blocking `dt_util.async_get_time_zone` loader. Resolved `tzinfo` objects are passed into synchronous response-formatting helpers, keeping time-zone database I/O off the event loop.
- Restricted the complete guest/shared-access service surface to Home Assistant administrators. Listing guest access, creating or revoking temporary links, creating or forgetting invitations, and revoking accepted shared access now use Home Assistant's admin-service wrapper.
- Added regression tests for asynchronous time-zone loading across archive ranges, playback URLs and call timelines, invalid-zone fallback, and non-admin rejection across all six guest/shared-access services. The complete suite now contains 453 tests.

## 0.32.0

- Added paginated account-wide UCAMS camera discovery through the official application's `POST /api/v0/cameras/my/` contract, with page-loop protection, deduplication and dynamic exclusion of cameras currently attached to an intercom.
- Added separate Home Assistant devices and live camera entities for standalone UCAMS cameras, including HLS playback, JPEG snapshots, dynamic discovery and unavailable-state recovery without deleting entity-registry history.
- Added standalone archive cameras, position/duration/step controls and previous/next/latest navigation buttons. Archive availability follows advertised DVR depth and the official-client permission threshold while retaining camera-level capability isolation.
- Added privacy-safe standalone archive response services for ranges, playback URLs, manual MP4 export, export-library listing, deletion and cleanup. Provider camera identifiers are resolved only inside the backend from opaque Home Assistant device references.
- Added isolated standalone `motion_alarm` coordination, private per-camera cursor storage, timestamp-only Motion EventEntity output and archive timeline markers without exposing provider event IDs, camera numbers, media, screenshots or raw analytics rows.
- Extended `custom:ufanet-intercom-card` for standalone cameras. The camera-only UI keeps **LIVE** and **ARCHIVE** while suppressing door, call, guest, authorized-device, physical-key and intercom-diagnostics controls.
- Live-validated the complete standalone path on Home Assistant: discovery without duplicating the intercom camera, live video, JPEG snapshots, archive seeking/navigation, motion handling/timeline, MP4 export/library operations, Lovelace refreshes and persistence after a full restart completed without reported issues.
- Expanded regression coverage to 442 tests, added full-package and standalone-module coverage gates, and retained the protected critical-module threshold. The final feature head passed Tests, HACS/Hassfest and release self-check before merge.
- Removed confirmed dead constants, locals, imports and frontend catch bindings; retained required Home Assistant callback parameters that static analyzers incorrectly classify as unused.
- Replaced account-specific camera/SKUD values in the current public test tree with synthetic fixtures and documented the standalone UCAMS API/privacy boundary in EN/RU references.
- Extended the release self-check to enforce the standalone private-camera frontend cache-bust together with every other release-facing version.

## 0.31.0

- Added a native Home Assistant doorbell EventEntity for confirmed Ufanet calls and an importable Companion notification blueprint with immediate text delivery, private `/api/image_proxy/` image replacement, stable per-intercom notification tags, configurable image wait/action timeout and privacy-safe call metadata.
- Added guarded actionable notification controls: **Open door** uses a unique Home Assistant-local action ID, requires the selected button to belong to the same Ufanet device, repeats that membership check immediately before `button.press`, expires after timeout, and is disabled for manual blueprint runs; **View camera** can open the selected same-device live `camera.*` entity directly through Home Assistant More Info.
- Fixed Android Companion payload compatibility discovered during live testing (`trigger.event.context.id` rather than a missing bare context and string `authenticationRequired="true"` for the FCM data channel). Android real-call delivery, physical door opening, direct live-camera navigation and timeout replacement of the same notification have been live-tested. A second real call was also confirmed to supersede the first pending action, fresh notification metadata matched the expected device/location/local time, and a successful **Open door** action replaced the same notification without leaving a stale door action or creating a duplicate. The unavailable negative live test with a second Ufanet device was explicitly waived after targeted security/code review; only that live test is waived, while the cross-device safety invariant and runtime guards remain in force. The Android notification block has no remaining hard release gate.
- Added canonical authorized-device response services `list_authorized_devices`, `revoke_authorized_device` and `revoke_other_authorized_devices`, plus separate advanced FCM cleanup services `list_fcm_registrations`, `unregister_fcm_registration` and `unregister_other_fcm_registrations`. The historical `*_fcm_sessions` names remain compatibility aliases; their revoke actions still call `logout_device`.
- Live-confirmed cross-session Ufanet authorization revocation from a plain `auth_by_contract` controller that had no FCM registration: `logout_device` removed a different test-device row, the target's already-issued access JWT remained accepted immediately afterward, the target refresh JWT was rejected with HTTP 401, and the independent controller/observer remained authorized.
- Live-confirmed direct `DELETE /api/v0/fcm/` without calling `logout_device` against a disposable probe-owned registration: the target row disappeared from `authorized_devices`, the target's existing access JWT remained temporarily usable, the target refresh JWT was rejected with HTTP 401, the independent observer remained authorized, and the registration was restored with a fresh JWT login. The advanced FCM action is therefore documented as authorization-destructive for the tested refresh chain rather than as a harmless push unsubscribe.
- Corrected the `authorized_devices` model: a plain JWT session can read it, but live FCM unregister testing proved that rows are coupled to device/FCM registration state, so it is treated as the provider device/registration inventory used by the official active-device UI rather than an exhaustive independent list of all JWT sessions.
- Updated the **УСТРОЙСТВА / DEVICES** Lovelace path to use canonical authorized-device services for normal revoke operations and a separate collapsed advanced FCM section for direct unregister. Public UI uses opaque `authorization_ref` / `fcm_ref`, protects locally provable Home Assistant registrations, and never renders raw provider IDs or FCM tokens. The updated UI was live-tested with successful removal of test entries while the Home Assistant-owned registration remained protected.
- Added **Add physical key** for intercoms that advertise `has_key_recording_support`. The `POST /api/v4/key/skud/<id>/auto_collect/enable/` path and real 60-second enrollment window are now live-confirmed end to end with a genuinely unregistered physical key; HTTP dispatch alone is still not treated as proof of registration.
- Added `reason=key_add` FCM completion handling, immediate physical-key coordinator refresh, privacy-safe `ufanet_intercom_key_enrollment` events, and token/identifier-free key-add diagnostics. Real headless-FCM completion was live-confirmed after new-key enrollment; the tested success matched `key_status == 0` plus a parseable `key_id`. A separate no-key 60-second timeout produced no additional completion push.
- Extended the **Physical keys** sensor with a read-only `keys` inventory filtered to the selected intercom. The numeric sensor state and minimal `keys` attribute remain free of provider identifiers; both empty and non-empty inventory paths have now been exercised on Home Assistant.
- Live-confirmed the non-empty physical-key model returned by `/api/v4/key/list/`: `id`, `external_id`, `name`, `create_date`, and `devices`. A direct comparison showed that the number printed on the tested physical key does **not** match the candidate identifier values returned by the server, while `external_id` still selects the correct updating passage history for that key. Provider identifiers therefore remain private and are no longer exposed as a guessed physical-key number.
- Added `list_physical_keys` and `rename_physical_key` response services. The list exposes only an entry/intercom-scoped opaque `key_ref`, `name`, and `created_at`. Controlled live rename testing confirmed that `/api/v4/key/edit/` really changes the selected key name and that Ufanet inventory read-back is eventually consistent; verification therefore performs one provider POST followed by bounded read-only refresh retries, and the automatic retry-based confirmation path was subsequently live-tested successfully.
- Added live-confirmed per-key passage-history support through `get_physical_key_passages`. The real API returns passage `key` as a numeric JSON string, and the official Android flow filters a selected key with `filters.key=<external_id>`; the Home Assistant parser mirrors Gson-compatible coercion and the public service returns only normalized passage timestamps. Live selected-key history was verified end to end in Lovelace and continued to update for the same physical key.
- Added a **КЛЮЧИ / KEYS** Lovelace tab as separate packaged frontend extensions. It shows key name, creation time, selected-key passage history, the same-device enrollment control, and backend-verified rename. Provider IDs, `external_id`, guessed physical-key numbers, and delete actions are not rendered.
- Separated physical-key capability, inventory, and passage-history health so a temporary history failure no longer incorrectly marks a supported intercom as unsupported.
- Registered the main Lovelace card and packaged extensions through the race-safe Lovelace resource path; repeated dashboard switches, normal reloads and hard refreshes were live-tested without reproducing the former **Configuration error**.
- Hardened `scripts/release_check.py` for 0.31.0 preparation: all packaged frontend extension cache-bust values must now match the manifest/integration/card/README version, every packaged frontend JavaScript file is parsed with `node --check`, and response-service references from extensions are checked against `services.yaml`. This closes a release-gate gap where an extension could otherwise retain an older cache-bust while the self-check stayed green.
- Added a read-only raw key research probe for controlled local inspection of all `/api/v4/key/list/` fields and decimal/hex candidate forms; its output is intentionally private and must not be posted in public issues.
- Kept the Android-observed physical-key delete contract documented but unimplemented. Delete remains explicitly destructive and outside the current release scope.
- Updated EN/RU user documentation, API verification matrix, physical-key reference, publishing guidance and draft release notes to record the live-confirmed enrollment success path, real `reason=key_add`, no-key timeout behavior, closed hard functional gate, and synchronized 0.31.0 RC version/cache-bust state.
- Added draft `docs/releases/0.31.0-draft.md`; it is preparation material only and does not authorize merge, tag, or publication.
- Final 0.31.0 release preparation completed after the approved live-validation gates, privacy audit, and exact-head CI checks passed.

## 0.30.0

- Added a live-confirmed, privacy-safe authorized-device inventory based on `POST /api/v4/fcm_device/authorized_devices/`, including non-blocking verification that the Home Assistant FCM registration is present and has call access.
- Added coarse FCM authorization diagnostics (`registered`, `call_access`, last-update age bucket and bounded error type) without exposing provider device IDs, titles, exact timestamps, FCM tokens or raw responses.
- Live-confirmed `POST /api/v4/fcm_device/logout_device/` end-to-end against a disposable probe-owned registration: present before logout, absent after HTTP 200, then restored and visible again.
- Added `list_fcm_sessions`, targeted `revoke_fcm_session` and guarded `revoke_other_fcm_sessions` Home Assistant response services. Public session rows use opaque entry-scoped `session_ref` values; raw provider `device_id` values stay internal.
- Protected every locally provable Home Assistant-owned FCM registration for the same account from both targeted and bulk revocation. Ownership verification fails closed before revocation.
- Added fresh-inventory resolution and post-revoke disappearance checks for targeted revocation; bulk revocation requires `confirm=true` plus an exact `expected_count` and aborts if the revocable inventory changed. No session is removed automatically by age, title or platform.
- Added the **УСТРОЙСТВА** card tab with authorized-session summary, HA/MDI platform icons, last activity, call-access state, protected Home Assistant rows, explicit targeted revoke, and double-confirmed bulk revoke. Raw provider identifiers are never rendered.
- Live-tested the production targeted-revoke path in Home Assistant using only a disposable probe registration, then verified that the protected Home Assistant registration remained present. The final card layout was also visually smoke-tested on a real Home Assistant dashboard.
- Extended the standalone FCM research probe with privacy-safe authorized-device auditing and a controlled `--verify-logout-device` lifecycle check restricted to the probe-owned registration.
- Updated EN/RU user, API, security and research documentation for the new FCM authorization/session-security model and bumped integration/card/cache-bust documentation to v0.30.0.
- Added regression coverage for inventory privacy, stable opaque refs, HA ownership protection, fresh targeted revoke verification, bulk count-race protection and card privacy/safety wiring.

## 0.29.0

- Added privacy-safe UCAMS motion-event markers to the Lovelace archive timeline for cameras that advertise the live-confirmed `motion_alarm` capability.
- Added the authenticated `ufanet_intercom.get_motion_events` response service for one camera-local day; frontend responses contain only normalized event times and support/count metadata, never provider camera numbers, event/cursor IDs, `length`, raw history, media, screenshots or recognition data.
- Kept production history loading on the already live-confirmed `POST /api/v0/analytics/motion_alarm/report/` contract with safe `start`/`end` window splitting; the Android-observed `/api/v0/analytics/archive_events/` endpoint remains documented as Observed only and is not used at runtime.
- Drew analytics events as point markers at their authoritative timestamps and start archive playback approximately 18 seconds before a selected event, matching the observed Android `EVENT_TIME_OFFSET=18000` behavior without shifting the marker itself.
- Added capability recovery for archive-marker loading after startup or a temporary analytics outage, while keeping unsupported analytics optional and non-blocking for normal archive playback.
- Refreshed call and motion markers together, preserved timeline zoom/pan behavior, and added EN/RU documentation for the archive analytics model.
- Added regression coverage for timestamp-only privacy reduction, service-response privacy, unsupported cameras, capability recovery, sanitized UCAMS errors and frontend marker wiring.
- Live-tested the feature on Home Assistant: motion positions rendered on the archive timeline and visually matched the corresponding event times during verification.

## 0.28.0

- Added live-confirmed, read-only UCAMS `motion_alarm` support for intercom cameras that explicitly advertise the capability.
- Added a Motion `EventEntity`, the privacy-minimized `ufanet_intercom_motion` event and a matching visual device trigger; motion entity discovery recovers automatically after a temporary analytics outage.
- Persisted only a private per-camera replay cursor while exposing only coarse motion time to Home Assistant; camera identifiers, UCAMS cursor IDs, media, screenshots, recognition data and raw event history remain excluded from entities, logs and diagnostics.
- Preserved fractional event timestamps across reloads, established an empty first-poll baseline at poll time, and retained same-timestamp ID deduplication without replaying historical events.
- Added safe handling for oversized UCAMS report pages using only the live-confirmed `start`/`end` contract; dense windows fail without cursor advancement rather than silently skipping unseen events.
- Made multi-camera analytics polling transactional and sanitized coordinator failures so server response text cannot leak through Home Assistant logs.
- Updated the privacy-safe UCAMS analytics research probe and EN/RU API documentation with the confirmed `date` wire field, response envelope and observed pagination behavior.
- Added targeted regression coverage for analytics pagination, cursor persistence, error privacy, coordinator-to-bus events, Motion EventEntity recovery, diagnostics and device triggers.

## 0.27.0

- Live-confirmed the read-only account-feature, key-capable intercom, physical-key list and passage-history request forms; the tested account returned one supported intercom with valid empty key/history collections.
- Added a dedicated 60-second physical-key coordinator, a registered-key count sensor, a latest-passage timestamp sensor, a passage `EventEntity`, the `ufanet_intercom_key_passage` event and a matching visual device trigger.
- Persisted only a private timestamp/internal-key cursor so reloads do not replay old passages; the first successful poll establishes a baseline instead of generating historical events.
- Kept key names transient and limited them to an actual passage event; `external_id`, full history, names and event timestamps are excluded from diagnostics.
- Updated event and autosave device lookup to the current Home Assistant device-registry API.
- Kept the feature read-only: key creation, rename, deletion and BLE access are not implemented.

## 0.26.0

- Live-confirmed `DELETE /api/v0/fcm/` against the probe-owned virtual device and restored the same registration immediately with HTTP 200 responses.
- Added automatic unregister for the strictly validated integration-owned `Home Assistant_<UUID>` when switching from FCM to polling or removing the ConfigEntry; ordinary reloads and Home Assistant restarts preserve the registration.
- Kept polling operational when unregister fails, persisted a bounded cleanup retry, and added an automatically closing Home Assistant Repair warning plus token-free cleanup diagnostics.
- Added schema validation and safe regeneration for damaged private FCM state without exposing credentials or device IDs.
- Fixed standalone probe cleanup so `--verify-unregister` closes its Ufanet HTTP session without stopping an MCS listener that was never started.

## 0.25.5

- Moved the packaged Lovelace card file check out of Home Assistant's event loop.
- Moved Firebase configuration path resolution, including filesystem canonicalization, into the executor together with the existing local JSON read.
- Kept update discovery and installation exclusively under GitHub Releases and HACS; the integration does not implement a self-updater.

## 0.25.4

- Moved archive export directory creation, duplicate lookup, file metadata checks and partial-file cleanup out of Home Assistant's event loop.
- Replaced the non-seekable preview pipe with an anonymous seekable Linux `memfd`, allowing `ffmpeg` to decode MP4 files whose metadata is stored after the media payload without exposing the tokenized URL or writing a named source file.
- Retained the first-frame fallback and per-call permanent-error suppression introduced in 0.25.3.

## 0.25.3

- Added a first-decodable-frame fallback when the preferred one-second preview frame is unavailable.
- Stopped repeating permanent validation/decoding failures for the same call every five minutes; transient download failures retain their bounded retry behavior.
- Added token-free payload-signature and retry-suppression diagnostics so invalid HTTPS media responses can be distinguished without exposing response bodies or URLs.

## 0.25.2

- Securely rewrote provider-issued HTTP call-preview URLs to HTTPS before any network request, without permitting an HTTP fallback.
- Reused the same HTTPS-only normalizer for explicit Preview-video responses and blocked automatic redirects while the integration downloads private preview bytes.
- Added a token-free `preview_https_upgraded` diagnostic plus distinct `unsupported_scheme`, `missing_host` and `embedded_credentials` failure codes.

## 0.25.1

- Added fixed privacy-safe `last_error_code` diagnostics for last-call image failures: `invalid_url`, `empty_preview`, `size_limit`, `download_error`, `decode_error`, `ffmpeg_unavailable` or `unexpected_error`.
- Displayed the human-readable failure reason separately from the exception type in the custom card, without logging or exposing the tokenized preview URL.
- Kept the strict absolute-HTTPS requirement unchanged so diagnostic improvements cannot weaken media-token transport security.

## 0.25.0

- Removed tokenized Ufanet `preview_url` and `archive_url` values from the Last call sensor state and `ufanet_intercom_call` event; capability-only `has_preview` and `has_archive` flags remain.
- Updated the custom card to open the cached Last call image through Home Assistant's authenticated image proxy; preview-video URLs are now requested through an authenticated response service only after an explicit click.
- Added token-free last-call image health to downloadable and card diagnostics, including ffmpeg availability, extraction counters and safe exception types.
- Added an auto-closing Repairs warning when local ffmpeg is unavailable or JPEG extraction repeatedly fails.
- Stopped returning raw ffmpeg stderr from archive-export failures and added privacy regression coverage for states, events, diagnostics, card source and logs.

## 0.24.0

- Added a native **Last call image** entity that privately downloads the confirmed call preview, extracts one JPEG frame through local `ffmpeg`, and keeps only the JPEG in memory.
- Tokenized preview URLs are not passed to `ffmpeg`, exposed in image state, persisted to disk, or added to diagnostics.
- Added an importable incoming-call notification blueprint for the Home Assistant Companion app with a configurable image preparation delay and no door-opening action.

## 0.23.0

- Added a native **Incoming call** binary sensor for every intercom with call history.
- The sensor turns on for 30 seconds after a confirmed `call-history` event and retriggers the timer for a subsequent call.
- The same entity works with polling and FCM because both paths continue to use authoritative call-history events; no raw FCM payload is exposed.

## 0.22.0

- Added an FCM watchdog that distinguishes listener task startup from a confirmed MCS connection and recreates terminal or stalled listeners with exponential backoff.
- Call-history polling now stays at the configured interval until FCM is healthy, switches to the 300-second safety interval after connection, and returns automatically after a disconnect.
- Added an automatically resolving Home Assistant Repair warning for prolonged FCM outages.
- Expanded privacy-preserving diagnostics with actual listener health, watchdog/fallback state, reconnect and failure counters, and connection timestamps.

## 0.21.0

- Added an **Incoming call** device trigger for every Ufanet intercom in Home Assistant's visual automation editor.
- The trigger reuses the confirmed, privacy-preserving `ufanet_intercom_call` event and works with both FCM and polling; FCM provides the lower-latency path.

## 0.20.1

- Added explicit token-free FCM startup diagnostics for Firebase registration, Ufanet device registration and the headless listener.
- The Lovelace diagnostics tab now shows which FCM startup stage succeeded instead of only reporting a combined active flag.

## 0.20.0

- Added a selectable call update mode: existing polling remains the default, while advanced users can enable an experimental headless FCM listener.
- FCM uses a user-owned local `firebase_config.json`, reacts to `reason=sip`, refreshes authoritative `call-history` immediately and retains a 300-second safety poll.
- The integration does not embed Firebase application values or parse/store APKs; the existing local extraction utility remains the explicit setup path.
- FCM/Firebase credentials, push payloads and the local config path are excluded from diagnostics and ConfigEntry data.
- Added token-free FCM health counters to diagnostics and the Lovelace diagnostics tab.
- Hardened probe sanitization for sender/message/call identifiers, removed brute-forceable hashes of short sensitive values, and documented four first-request call-history correlations (0.446–0.916 seconds).

## 0.19.2

- Hardened call-history response validation: malformed object responses without a `results` field now raise `UfanetResponseError` instead of being treated as an empty history.
- Added regression coverage for Ufanet/UCAMS authentication, archive handling, call autosave, MP4 export and cleanup, privacy diagnostics, integration lifecycle and coordinators.
- Added atomic MP4 export/deduplication tests, path-safety and retention tests, and explicit diagnostics redaction checks.
- CI now enforces at least 85% coverage across critical backend modules; the release suite contains 140 tests and currently exceeds 93% coverage.
- No Ufanet endpoint contract, door-control behavior, or user configuration migration is required from 0.19.1.

## 0.19.1

- Added the MIT License.
- Set copyright holder to `alphazulu`.
- Finalized HACS/GitHub metadata for `https://github.com/alphazulu/ufanet-intercom-home-assistant`.
- Set Home Assistant/HACS code owner to `@alphazulu`.
- No runtime/API behavior changes from 0.19.0.

## 0.19.0

- Repository/HACS packaging layout.
- Generic community intercom brand asset.
- Release self-check that validates Python, JSON, JavaScript and card method references.
- GitHub validation workflow templates and issue forms.
- Added `media_source` as an explicit Home Assistant dependency.

## 0.18.0

- Optional automatic MP4 export around new intercom calls.
- Post-call settle/retry logic and hashed call deduplication.
- Recent-call recovery after integration restart.
- Diagnostics tab in the unified Lovelace card.
- Runtime-status response action.

## 0.17.1

- Fixed missing `_loadIntegrationSettings()` frontend method.

## 0.17.0

- Options Flow with automatic config-entry reload.
- Config-entry and device diagnostics.
- Card reads integration settings unless overridden in YAML.

## 0.16.0

- Export media library.
- Manual delete and cleanup actions.
- Automatic cleanup by retention age and maximum total size.

## 0.15.1

- Replaced unsupported arbitrary UCAMS MP4 URLs with local HLS → ffmpeg remux into Home Assistant Media.

## 0.15.0

- LIVE intercom dashboard: camera status, door button, latest call and jump to archive.

## 0.14.0

- Temporary guest-key creation/list/revoke with live-confirmed minute durations.

## 0.13.0

- Accepted shared-access revoke with live-confirmed `access_id`/`contract_object_id` flow.

## 0.12.2

- Stable unified LIVE / Archive / Guests custom card baseline and persistent local generated-invite store.

## 0.3.0–0.12.1

- Archive ranges/URL actions, native archive entities, custom timeline card, zoom/pan, call markers, guest access and invite persistence evolved across these releases.

## 0.1.0–0.2.0

- Initial Ufanet intercom integration, reauthentication fix, last-call sensor and `ufanet_intercom_call` events.
