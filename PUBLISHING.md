# Publishing checklist

Repository identity is finalized:

- GitHub: `https://github.com/alphazulu/ufanet-intercom-home-assistant`
- Code owner: `@alphazulu`
- License: MIT
- Copyright: `Copyright (c) 2026 alphazulu`

## Validate

Run locally:

```bash
python scripts/release_check.py --strict-hacs
```

GitHub Actions also runs the release self-check, HACS validation and Home Assistant Hassfest.

The release self-check requires the same version in **all** release-facing locations:

- `custom_components/ufanet_intercom/manifest.json`;
- `INTEGRATION_VERSION` in `const.py`;
- Lovelace `CARD_VERSION` in `ufanet-archive-card.js`;
- main archive-card cache-bust in `__init__.py`;
- physical-keys extension cache-bust in `__init__.py`;
- key-history extension cache-bust in `__init__.py`;
- standalone private-camera extension cache-bust in `__init__.py`;
- billing and notification cards' cache-bust in `__init__.py`;
- authorized-devices extension cache-bust in `authorized_devices.py`;
- the Lovelace resource URL documented in `README.md`;
- the Lovelace resource URL documented in `README_RU.md`.

The release gate also parses **every packaged frontend JavaScript file** with `node --check` when Node.js is available and verifies `_callResponseService(...)` references from all frontend files against `services.yaml`. The base-card class method-reference check remains scoped to the base card because packaged extensions intentionally monkey-patch the prototype.

This broader check was introduced for 0.31.0 because that release added packaged KEYS/history and authorized-device extensions. It now also covers the standalone private-camera extension added for 0.32.0; a stale extension cache-bust must fail release preparation rather than silently shipping an older browser resource.

When a release adds or confirms private API behavior, update the detailed EN/RU API page, the EN/RU verification matrix, relevant data-model/example pages, user-facing feature documentation and CHANGELOG in the same release work. Do not upgrade an evidence label to **Confirmed** without a live test.

The project may use **Experimental** for a user-facing interpretation deliberately exposed during validation while its semantics are unproven. Such a field must be explicitly provisional and harmless, or removed/renamed before publication.

For the current physical-key work, the `external_id` question is resolved by live testing: `external_id` is **Confirmed** as the backend selector used for per-key passage history, while a direct comparison showed that it does **not** match the number printed on the tested physical key. The previously Experimental public `number` field has therefore been removed. Provider identifiers remain private runtime data and must not be reintroduced as a guessed printed-key number.

For state-changing features, distinguish three separate checks:

1. the request shape matches the observed client contract;
2. the provider accepts the request;
3. the intended physical/account side effect is actually observed.

Do not treat (1) or (2) alone as proof of (3). When the integration has a post-write read-back verification path, successful read-back is part of the release evidence rather than an optional diagnostic.

## Historical 0.32.0 release

Version **v0.32.0** was published on 2026-09-15 after the release candidate passed the required live-validation gates, privacy/documentation review and exact-head CI. In addition to the v0.31.0 scope, it includes account-wide standalone UCAMS camera discovery, privacy-safe devices, live/snapshot entities, archive controls and services, motion events/timeline markers, MP4 export/library management and capability-driven Lovelace UI.

The release retained the documented boundaries: iOS actionable notification delivery is not claimed as live-confirmed; physical-key deletion is outside the published scope; unobserved provider-specific enrollment failure payloads are not inferred. Existing release tags remain immutable.

This baseline is historical context only. Future releases must repeat the same evidence, version-synchronization and explicit-approval process for their own target version and exact release SHA.

## Published v0.33.0

Version **v0.33.0** was published on 2026-12-07 at commit `b893e282b3c3415cf9123136aaa7f97ead9a373f`. Tests, HACS, Hassfest and the release self-check passed on that commit. The test run reported 952 passing tests and 100% Python statement and branch coverage. [GitHub release](https://github.com/alphazulu/ufanet-intercom-home-assistant/releases/tag/v0.33.0) · [Test run](https://github.com/alphazulu/ufanet-intercom-home-assistant/actions/runs/47811101270)

After upgrading a running Home Assistant 2026.11.2 instance, the integration loaded, FCM connected and the archive was ready. All six served Lovelace modules matched the release. The **Keys**, **Bills**, **Notifications** and **Devices** tabs opened in a fresh browser session. The accompanying checks read balances, invoices, journal messages and key passages. Dashboard links for camera notifications were tested separately. End-to-end Companion delivery of the new blueprint remains experimental.

## Historical v0.32.1 hotfix

Version **[v0.32.1](https://github.com/alphazulu/ufanet-intercom-home-assistant/releases/tag/v0.32.1)** was published on 2026-12-07. The release tag points to commit `96ce5fac1e970072c4413766c5d499af171c4dd4`, which passed Tests, both coverage gates, the standalone-module coverage floor, HACS/Hassfest and the release self-check. The hotfix addresses HACS review findings without changing the provider API contract: time zones are loaded asynchronously through Home Assistant before archive/call/motion conversion, and all guest/shared-access services are administrator-only. The backend permission test covers reading, creating, forgetting and revoking access credentials.

The [pre-publication draft](docs/releases/0.32.1-draft.md) is retained as a historical snapshot. Earlier live evidence remains scoped to its tested scenarios and account; publication of this hotfix does not establish a new live validation. Future release preparation still requires successful checks on the exact candidate SHA and separate publication approval.

## Live-validation gate

After updating frontend files on a test Home Assistant instance, check the Lovelace resource registry for each changed module. Fetch the registered URLs and compare the served files with the build. Open the saved dashboard in a fresh browser session and exercise the changed controls against the live component.

A green CI run is necessary but not sufficient for features that depend on real provider pushes or physical side effects. If the active development PR contains a `REQUIRED VALIDATION BEFORE ANY RELEASE` checklist, every item must be either:

- live-confirmed and recorded in the PR/documentation; or
- explicitly reviewed and waived/accepted with a documented reason.

Validation/RC branches must not be tagged or published directly. The physical-key enrollment requirement is now satisfied by a real new-key test with sanitized evidence in `docs/api/key_enrollment_live_2026-09-09.md`; do not regress this evidence standard or replace it with reconstructed-client assumptions.

The physical-key rename success path already has controlled live evidence, including eventual-consistent read-back and automatic read-only verification retries. Do not regress that safety model by adding automatic write retries.

The Android-observed delete-key endpoint remains outside release scope unless it receives a separate safety design and controlled live validation. Notification actions with physical door control retain their documented real-call safety evidence and the explicit second-device live-test waiver; do not reinterpret that waiver as iOS validation or as permission to remove the cross-device runtime guards.

## Release

For every release, use a SemVer tag matching `manifest.json` and publish a GitHub Release rather than only creating a tag. An Unreleased planning heading or draft release notes are not authorization to publish.

Before tagging, verify that:

- the matching CHANGELOG section exists;
- all documentation links/examples refer to the release being published;
- no validation document claims **Confirmed** for an untested provider behavior;
- any remaining **Experimental** behavior is explicitly documented and accepted in final release review, or removed/renamed;
- all hard live-validation gates in the active release PR are resolved;
- the release commit is the exact commit reviewed/tested for publication;
- all release-facing versions/cache-bust values listed above were bumped together only after explicit release-preparation approval;
- `python scripts/release_check.py --strict-hacs` succeeds on that exact SHA;
- Tests and HACS/Hassfest succeed on that exact SHA;
- the final GitHub Release notes match the actual release candidate rather than an older validation snapshot.

Existing release tags are immutable and must not be moved to repair documentation after publication; documentation-only corrections go to `main`, while a corrected release artifact requires a new patch version.

Merge, tag and GitHub Release are separate release actions. Do not perform them without explicit user approval after validation.

For HACS custom-repository installation, users can add this repository as category **Integration**. A separate ZIP is optional for manual installers.

## HACS default listing

As of 2026-12-07, the HACS default inclusion request remains open and its release and validation links point to v0.32.1. Install v0.33.0 through a custom repository while the default listing awaits review. [HACS default inclusion PR #10406](https://github.com/hacs/default/pull/10406)

If submitting to the HACS default repositories, verify the current HACS publication requirements, ensure HACS Action and Hassfest pass without ignored checks, publish a GitHub Release, and review branding/trademark requirements.
