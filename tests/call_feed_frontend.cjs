const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(process.argv[2], 'utf8');
const marker = '// Read-only unified recent-call feed.';
assert(source.includes(marker));
const tags = new Map();
class Node {
  constructor(tag='root') { this.tag=tag; this.children=[]; this.textContent=''; this.listeners={}; }
  append(node) { this.children.push(node); }
  replaceChildren() { this.children=[]; }
  addEventListener(type, cb) { this.listeners[type]=cb; }
  all(tag) { return [...(this.tag===tag?[this]:[]), ...this.children.flatMap(n=>n.all(tag))]; }
}
class HTMLElement extends Node { constructor(){super(); this.isConnected=true;} attachShadow(){this.shadowRoot=new Node();} }
const context = { HTMLElement, customElements:{get:name=>tags.get(name), define:(name,value)=>tags.set(name,value)}, window:{}, document:{createElement:tag=>new Node(tag)}, setTimeout, clearTimeout, Intl, Date };
vm.runInNewContext(source.slice(source.indexOf(marker)),context);
const Card=tags.get('ufanet-call-feed-card');
const tick=()=>new Promise(resolve=>setTimeout(resolve,0));
(async()=>{
  const card=new Card(); const calls=[]; let event; let unsub=0;
  const hass={user:{id:'admin',is_admin:true},language:'en',config:{time_zone:'UTC'},connection:{subscribeEvents:async(cb,type)=>{assert.equal(type,'ufanet_intercom_call');event=cb;return()=>unsub++;}},callWS:async(body)=>{calls.push(body);return {response:{events:[{id:'one',called_at:'2026-07-01T10:00:00Z',intercom:'<img onerror=bad>'}],partial:false}}}};
  card.setConfig({limit:40}); card.hass=hass; await tick();
  assert.equal(calls.length,1); assert.equal(calls[0].service_data.load_history,false);
  assert.equal(card.shadowRoot.all('strong')[0].textContent,'<img onerror=bad>');
  assert.equal(card.shadowRoot.all('button').length,1);
  card.shadowRoot.all('button')[0].listeners.click(); await tick();
  assert.equal(calls.length,2); assert.equal(calls[1].service_data.load_history,true);
  event({data:{preview_url:'secret'}}); await new Promise(resolve=>setTimeout(resolve,420));
  assert.equal(calls.length,3); assert.equal(calls[2].service_data.load_history,false);
  card.hass={...hass,states:{changed:true}}; await tick(); assert.equal(calls.length,3);
  card.hass={...hass,user:{id:'user',is_admin:false}}; await tick();
  assert.equal(unsub,1); assert.equal(card.shadowRoot.all('strong').length,0); assert.equal(card.shadowRoot.all('button').length,0);
  card.disconnectedCallback(); await tick(); assert.equal(calls.length,3);
  console.log('PASS unified call feed frontend: cached initial/event, explicit history, admin and disconnect');
})().catch(err=>{console.error(err);process.exitCode=1;});
