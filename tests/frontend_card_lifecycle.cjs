const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(process.argv[2], "utf8");
const registry = new Map();
const context = {
  HTMLElement: class {},
  URLSearchParams,
  customElements: {
    get: (name) => registry.get(name),
    define: (name, value) => registry.set(name, value),
    whenDefined: (name) => Promise.resolve(registry.get(name)),
  },
  window: {},
  document: { createElement: () => ({}), querySelectorAll: () => [] },
  queueMicrotask,
};
vm.runInNewContext(source, context);

function createCard() {
  const Card = registry.get("ufanet-archive-card");
  Card.prototype.attachShadow = function () {
    this.shadowRoot = {
      getElementById: () => null,
      querySelector: () => null,
      querySelectorAll: () => [],
    };
  };
  return new Card();
}

async function main() {
  const card = createCard();
  card.setConfig({ device_id: "previous", live_entity: "camera.previous" });
  card._openDoorEntityId = "button.previous";
  card._lastCallEntityId = "sensor.previous";
  card._player = {};
  card.setConfig({ device_id: "current", live_entity: "camera.current", default_tab: "live" });
  card._hass = {
    states: {},
    callWS: async () => [
      { device_id: "previous", entity_id: "button.previous", unique_id: "1_open_door_1" },
      { device_id: "current", entity_id: "button.current", unique_id: "2_open_door_1" },
      { device_id: "current", entity_id: "camera.current", unique_id: "2_camera_synthetic" },
    ],
  };
  await card._resolveLiveEntity();
  assert.equal(card._openDoorEntityId, "button.current");
  assert.equal(card._lastCallEntityId, null);
  assert.equal(card._player, null);

  card._loadIntegrationSettings = async () => {};
  card._refreshRanges = async () => { throw new Error("Archive unavailable"); };
  let tab;
  card._setActiveTab = (name) => { tab = name; };
  await card._initialize();
  assert.equal(card._initialized, true);
  assert.equal(tab, "live");

  const linked = createCard();
  linked._deviceId = "fixture";
  linked._initialized = true;
  linked._setActiveTab = (name) => { linked._activeTab = name; };
  const opened = [];
  linked._refreshRanges = async () => { linked._ranges = [{ from: 100, duration: 50 }]; };
  linked._loadEpoch = async (value) => { opened.push(value); };
  let linkStatus;
  linked._setStatus = (message) => { linkStatus = message; };
  context.window.location = { search: "?ufanet_device=another&ufanet_view=archive&ufanet_at=105" };
  assert.equal(linked._applyCameraLink(), false);
  context.window.location.search = "?ufanet_device=fixture&ufanet_view=archive&ufanet_at=105";
  assert.equal(linked._applyCameraLink(), true);
  await linked._initializeArchive();
  assert.deepEqual(opened, [100], "the lead time stays inside the correct archive range");
  assert.equal(linked._applyCameraLink(), false);
  context.window.location.search = "?ufanet_device=fixture&ufanet_view=archive&ufanet_at=150";
  assert.equal(linked._applyCameraLink(), true);
  await linked._initializeArchive();
  assert.match(linkStatus, /недоступна/);
  assert.deepEqual(opened, [100], "no unrelated recording is selected");
  context.window.location.search = "?ufanet_device=fixture&ufanet_view=live";
  assert.equal(linked._applyCameraLink(), true);
  assert.equal(linked._activeTab, "live");
  assert.equal(linked._pendingCameraEpoch, null);
  context.window.location.search = "";

  const interrupted = createCard();
  interrupted.setConfig({ device_id: "fixture" });
  interrupted._callResponseService = async () => ({
    url: "https://example.test/recording.m3u8",
    start_utc: "2026-01-01T12:00:00Z",
  });
  let finishPlayerSetup;
  const playerSetup = new Promise((resolve) => { finishPlayerSetup = resolve; });
  interrupted._ensureHlsPlayer = () => playerSetup;
  const archiveLoading = interrupted._loadStart("2026-01-01T12:00:00Z");
  await Promise.resolve();
  interrupted._activeTab = "live";
  finishPlayerSetup();
  await archiveLoading;
  assert.equal(interrupted._currentEpoch, null, "an old archive link cannot start playback in LIVE");
  assert.equal(interrupted._player, null);

  const detached = createCard();
  detached.setConfig({ device_id: "intercom" });
  const panels = new Set(["panel-live"]);
  detached.shadowRoot.getElementById = (id) => panels.has(id) ? {} : null;
  let installs = 0;
  detached._installPhysicalKeyPanel = () => {
    installs += 1;
    panels.add("panel-keys");
  };
  detached.connectedCallback();
  detached.connectedCallback();
  assert.equal(installs, 1, "late physical-key extension mounts when the card connects");

  const keysSource = fs.readFileSync(
    path.join(path.dirname(process.argv[2]), "ufanet-physical-keys-card.js"), "utf8",
  );
  vm.runInNewContext(keysSource, context);
  await new Promise((resolve) => setImmediate(resolve));

  const physical = new (registry.get("ufanet-intercom-card"))();
  const refresh = {};
  const rename = {};
  physical._deviceId = "current";
  physical._hass = { user: { is_admin: true } };
  physical.shadowRoot.getElementById = (id) => id === "refresh-physical-keys" ? refresh : null;
  physical.shadowRoot.querySelectorAll = () => [rename];
  physical._resolvePhysicalKeyEnrollmentEntity = async () => {};
  const key = { key_ref: "key", name: "Old", created_at: "2026-01-01" };
  context.window.prompt = () => "New";
  context.window.confirm = () => true;
  let finishRename;
  let finishRefresh;
  const calls = [];
  physical._callResponseService = async (service) => {
    calls.push(service);
    if (service === "rename_physical_key") {
      return await new Promise((resolve) => { finishRename = resolve; });
    }
    if (calls.length === 2) {
      return await new Promise((resolve) => { finishRefresh = resolve; });
    }
    return { keys: [{ ...key, name: "New" }] };
  };
  const saving = physical._renamePhysicalKey(key);
  assert.equal(refresh.disabled, false, "refresh stays available during rename");
  assert.equal(rename.disabled, true, "concurrent renames are blocked");
  const loading = physical._refreshPhysicalKeys(true);
  assert.equal(refresh.disabled, true);
  finishRename({ verified: true, name: "New", renamed: true });
  await saving;
  finishRefresh({ keys: [key] });
  await loading;
  assert.deepEqual(calls, ["rename_physical_key", "list_physical_keys", "list_physical_keys"]);
  assert.equal(physical._physicalKeysSnapshot.keys[0].name, "New", "old read cannot win after rename");
  assert.equal(refresh.disabled, false);
  assert.equal(rename.disabled, false);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
