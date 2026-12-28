const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
class Element {
  constructor() {
    this.children = [];
    this.isConnected = true;
    this.classList = { toggle() {} }; this.style = {};
  }
  append(node) { this.children.push(node); }
  replaceChildren() { this.children = []; }
  addEventListener(type, handler) { this[type] = handler; }
  setAttribute() {}
  attachShadow() { this.shadowRoot = new Element(); }
}
const classes = {};
const sandbox = {
  HTMLElement: Element,
  document: { createElement: () => new Element() },
  window: {},
  customElements: { get: tag => classes[tag], define: (tag, cls) => { classes[tag] = cls; } },
  Intl, Date,
};
vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), sandbox);
const texts = node => [node.textContent, ...node.children.flatMap(texts)];
async function run() {
  const Card = classes["ufanet-contract-details-card"];
  const card = new Card();
  let calls = [];
  const address = "Example City, Example Street, 1";
  const hass = {
    user: { id: "owner", is_admin: true },
    language: "en",
    config: { time_zone: "UTC" },
    callWS: async command => {
      calls.push(command);
      if (command.service === "get_contract_details") return { response: {
        complete: true, alerts: [{ title: "Test A" }], contracts: [
          { title: "Test A", address, balance: "0", recommended: "300", available: true, services: [{ name: "Internet", cost: "300", status_code: 0, period_end: 1800000000 }] },
          { title: "Test B", address: "Example City, Other Street, 2", balance: "10", recommended: "0", available: true, services: [] },
        ],
      }};
      return { response: { contracts: [{ title: "Test A", balance: "0" }, { title: "Test B", balance: "10" }, { title: "Test C", balance: "12" }] }};
    },
  };
  const findButton = (node, label) => node.textContent === label
    ? node : node.children.map(child => findButton(child, label)).find(Boolean);
  for (const tag of ["ufanet-billing-card", "ufanet-notifications-card"]) {
    const panel = new classes[tag]();
    panel.localName = tag;
    panel.setConfig({});
    panel.hass = hass;
    await findButton(panel.shadowRoot, "Load").click();
    await findButton(panel.shadowRoot, "Refresh").click();
    assert.equal(calls[0].service_data.force, undefined);
    assert.equal(calls[1].service_data.force, tag === "ufanet-billing-card" ? true : undefined);
    calls = [];
  }
  card.setConfig({ config_entry_id: "fixture" });
  card.hass = hass;
  await card._load();
  let view = texts(card.shadowRoot);
  assert(view.includes("Test A") && view.includes("Test B") && view.includes("Test C"));
  assert(view.indexOf("Test A") < view.indexOf("Test B"));
  assert(view.includes("Service details unavailable"));
  assert.equal(calls[0].service_data.config_entry_id, "fixture");

  card.setConfig({ address: " EXAMPLE CITY , EXAMPLE STREET, 1   " });
  await card._load();
  view = texts(card.shadowRoot);
  assert(view.includes("Test A"));
  assert(!view.includes("Test B") && !view.includes("Test C"));

  // The common case: one contract, no optional filter or account selection.
  card.setConfig({});
  card.hass = { ...hass, user: { id: "single", is_admin: true }, callWS: async command =>
    command.service === "get_contract_details"
      ? { response: { complete: true, alerts: [], contracts: [{ title: "Single account", address, balance: "8", available: true, recommended: "0", services: [] }] } }
      : { response: { contracts: [{ title: "Single account", balance: "8" }] } },
  };
  await card._load();
  view = texts(card.shadowRoot);
  assert(view.includes("Single account") && !view.includes("Test A"));
  assert(view.includes("Contracts: 1 · Needs attention: 0"));

  card.hass = { ...hass, user: { id: "normal", is_admin: false } };
  view = texts(card.shadowRoot);
  const oldCalls = calls.length;
  await card._load();
  assert.equal(calls.length, oldCalls);
  assert(!view.includes("Test A"));
  assert(view.includes("Available to Home Assistant administrators."));
  const History = classes["ufanet-billing-history-card"];
  const history = new History();
  const data = { complete: true, months: {"2026-12": {charges:"10", payments:"15", refunds:"0"}},
    total: {charges:"10", payments:"15", refunds:"0"}, contracts: [{
      title:"Example contract", address:"Example address", available:true, charges:"10",payments:"15",refunds:"0",
      months:{"2026-12": {opening:"0",closing:"5",charges:"10",payments:"15",operations:[{type:"charge",title:"Internet",sum:"10",date:1798329600000}]}}
    }] };
  history.setConfig({});
  history.hass = {...hass, callWS: async cmd => {
    assert.equal(cmd.service, "get_billing_history");
    assert.equal(cmd.service_data.months, 12);
    return {response:data};
  }};
  await history._load();
  const viewHistory = texts(history.shadowRoot);
  assert(viewHistory.includes("Balance history"));
  assert(viewHistory.includes("Internet"));
  history.hass = {...hass, user:{id:"other",is_admin:false}};
  assert(!texts(history.shadowRoot).includes("Internet"));
  history.hass = { ...hass, callWS: async () => ({ response: {
    complete: false, unavailable_reason: "portal_login",
  } }) };
  await history._load(true);
  assert(texts(history.shadowRoot).some(value => value?.includes("declined this account")));
  assert(!texts(history.shadowRoot).includes("Example contract"));
  console.log("PASS contracts and history: single/multiple accounts, filter, admin guard");
}
run().catch(error => { console.error(error); process.exitCode = 1; });
