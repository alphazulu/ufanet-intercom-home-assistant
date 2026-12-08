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

function createCard(tag = "ufanet-archive-card") {
  const Card = registry.get(tag);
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

  const intercom = createCard("ufanet-intercom-card");
  let liveStarts = 0;
  intercom._ensureLiveCard = async () => { liveStarts += 1; };
  intercom._loadIntegrationSettings = async () => {};
  intercom._resolveLiveEntity = async () => {};
  intercom._hass = {};
  intercom.setConfig({ device_id: "intercom" });
  assert.match(intercom.shadowRoot.innerHTML, /id="more-tabs"[^>]*>\s*.*id="tab-sessions"/s);
  assert.equal(intercom._activeTab, "live");
  assert.equal(intercom.constructor.getStubConfig().default_tab, "live");
  assert.equal(liveStarts, 0, "wait for an incoming archive link before starting LIVE");
  await intercom._initialize();
  assert.equal(liveStarts, 1);
  intercom.setConfig({ device_id: "intercom", default_tab: "archive" });
  assert.equal(intercom._activeTab, "archive", "preserve the dashboard's explicit tab");
  assert.equal(card.constructor.getStubConfig().default_tab, "archive");
  assert.equal(liveStarts, 1);

  const moreItem = {};
  const moreMenu = { hidden: false, contains: (element) => element === moreItem };
  const moreAttributes = {};
  const moreLabel = {};
  let moreSelected = false;
  const moreTrigger = {
    setAttribute: (name, value) => { moreAttributes[name] = value; },
    classList: { toggle: (_, active) => { moreSelected = active; } },
    focus: () => { intercom.shadowRoot.activeElement = moreTrigger; },
  };
  intercom.shadowRoot.activeElement = moreItem;
  intercom.shadowRoot.getElementById = (id) => ({
    "more-tabs": moreMenu,
    "more-tabs-trigger": moreTrigger,
    "more-tabs-label": moreLabel,
  })[id];
  intercom._setActiveTab("billing", false);
  assert.equal(moreLabel.textContent, "Счета");
  assert.equal(moreSelected, true);
  assert.equal(moreMenu.hidden, true);
  assert.equal(moreAttributes["aria-expanded"], "false");
  assert.equal(intercom.shadowRoot.activeElement, moreTrigger);
  intercom._setDisclosureOpen("more-tabs", true);
  assert.equal(moreMenu.hidden, false);
  assert.equal(moreAttributes["aria-expanded"], "true");

  const liveProtocol = createCard();
  liveProtocol._liveEntityId = "camera.fixture";
  liveProtocol._activeTab = "live";
  const protocolLabel = {};
  const protocolSelect = {};
  const protocolState = { attributes: { live_protocol: "hls" } };
  liveProtocol.shadowRoot.getElementById = (id) => ({
    "live-protocol-control": protocolLabel, "live-protocol": protocolSelect,
  })[id];
  let refreshed = 0;
  liveProtocol._refreshLivePanel = async () => { refreshed += 1; };
  let finishSwitch;
  liveProtocol._hass = {
    states: { "camera.fixture": protocolState },
    callWS: (request) => {
      assert.equal(request.service, "set_live_protocol");
      assert.equal(request.service_data.entity_id, "camera.fixture");
      assert.equal(request.service_data.protocol, "rtsp");
      return new Promise((resolve) => { finishSwitch = resolve; });
    },
  };
  liveProtocol._renderLiveProtocol();
  assert.equal(protocolLabel.hidden, false);
  assert.equal(protocolSelect.value, "hls");
  const changing = liveProtocol._setLiveProtocol("rtsp");
  assert.equal(protocolSelect.disabled, true);
  protocolState.attributes.live_protocol = "rtsp";
  finishSwitch();
  await changing;
  assert.equal(protocolSelect.disabled, false);
  assert.equal(protocolSelect.value, "rtsp");
  assert.equal(refreshed, 1);
  protocolState.attributes = {};
  liveProtocol._renderLiveProtocol();
  assert.equal(protocolLabel.hidden, true);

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

  const authorizedSource = fs.readFileSync(
    path.join(path.dirname(process.argv[2]), "ufanet-authorized-devices-card.js"), "utf8",
  );
  const extensionErrors = [];
  let retries = 0;
  context.console = { error: (...args) => extensionErrors.push(args) };
  context.setTimeout = (callback) => {
    retries += 1;
    callback();
  };
  vm.runInNewContext(authorizedSource, context);
  await new Promise((resolve) => setImmediate(resolve));
  vm.runInNewContext(authorizedSource, context);
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(retries, 0, "legacy and current resources can load the same extension");
  assert.deepEqual(extensionErrors, []);

  const billingSource = fs.readFileSync(
    path.join(path.dirname(process.argv[2]), "ufanet-billing-card.js"), "utf8",
  );
  const makeElement = () => ({
    children: [],
    append(child) { this.children.push(child); },
  });
  context.document.createElement = makeElement;
  vm.runInNewContext(billingSource, context);
  const BillingCard = registry.get("ufanet-billing-card");
  const billingData = { contracts: [], invoices: [], payment_portal: "https://example.test/" };
  const billingText = { lastCheck: "Last automatic check", noCheck: "Automatic check pending" };
  const unverifiedBills = makeElement();
  BillingCard.prototype._renderBilling(unverifiedBills, billingData, billingText, "en");
  assert.equal(unverifiedBills.children[0].textContent, "Automatic check pending");
  const verifiedBills = makeElement();
  BillingCard.prototype._renderBilling(
    verifiedBills, { ...billingData, last_success: "2026-01-02T03:04:05+00:00" }, billingText, "en",
  );
  assert.match(verifiedBills.children[0].textContent, /^Last automatic check .*2026/);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
