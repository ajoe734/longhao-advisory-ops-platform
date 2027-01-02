// Run with tsx --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/delivery.mjs and jsdom.
import assert from "node:assert/strict";
import { createRequire, register } from "node:module";
import { setTimeout as delay } from "node:timers/promises";
const { JSDOM } = createRequire(import.meta.url)("jsdom");
register("data:text/javascript," + encodeURIComponent(
  "export function load(u,o,next){return u.endsWith('.css')?{format:'module',source:'',shortCircuit:true}:next(u,o)}"
), import.meta.url);
const { window } = new JSDOM('<main></main>', { url: "https://synthetic.invalid/admin/" });
Object.assign(globalThis, { window, document: window.document, HTMLElement: window.HTMLElement, Node: window.Node });
const { createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { PublicationScreen, DeliveriesScreen } = await import("../src/screens/research.tsx");
const root = createRoot(document.querySelector("main"));
const tenant_id = crypto.randomUUID();
const staff = role => ({ actor_type: "human", actor_id: crypto.randomUUID(), roles: [role] });
const publication = { id: crypto.randomUUID(), tenant_id, report_version_id: crypto.randomUUID(),
  signature_id: crypto.randomUUID(), audience_snapshot_id: crypto.randomUUID(), allowed_actions: [], state: "published", recipient_count: 2 };
const now = new Date().toISOString();
const first = {
  id: crypto.randomUUID(), publication_id: publication.id, customer_id: "aaa00000-0000-4000-8000-000000000001", version: 4,
  tenant_id, content_sha256: "a".repeat(64), attempt_count: 1, created_at: now, updated_at: now,
  state: "unknown", channel: "legendflow", allowed_actions: ["reconcile_delivery"], last_error_code: "provider_result_unknown",
};
const other = { ...first, id: crypto.randomUUID(), customer_id: "bbb00000-0000-4000-8000-000000000002", state: "delivered", allowed_actions: [],
  last_error_code: null, receipts: [{ id: "receipt-1", state: "read", applied: true, asset_id: "evidence-1" }] };
const scoped = { ...other, purpose: "service", report_version_id: publication.report_version_id, link_check_available: true };
const commands = [];
const receiptReads = [];
const fetcher = async (url, init) => {
  if (init.method === "POST") {
    commands.push({ url, init });
    return Response.json(first);
  }
  if (url.includes("/publications?")) return Response.json({ items: [publication], as_of: now });
  if (url === "/api/v1/publications/" + publication.id) return Response.json(publication);
  assert.match(url, /\/deliveries\?/);
  receiptReads.push(url);
  if (url.includes("check_delivery_id=")) {
    return Response.json({ items: [{ ...scoped, link_status: "not_entitled", link_checked_at: now }], as_of: now });
  }
  if (url.includes("customer_id=")) return Response.json({ items: [scoped], as_of: now });
  if (url.includes("cursor=")) {
    assert.equal(new URL(url, window.location).searchParams.get("as_of"), now);
    return Response.json({ items: [other], as_of: now });
  }
  return Response.json({ items: [first, { ...first, id: "unrelated", publication_id: "unrelated" }], as_of: now, next_cursor: "next" });
};
const buttons = text => [...document.querySelectorAll("button")].filter(row => row.textContent.trim() === text);
async function wait(check) {
  for (let i = 0; i < 100; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(document.body.textContent);
}
function enter(input, value) {
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
  input.dispatchEvent(new window.Event("input", { bubbles: true }));
}
const props = { fetcher, identity: staff("service_agent"), path: "/publications", template: "/publications" };
root.render(createElement(PublicationScreen, props));
await wait(() => buttons("追蹤逐會員交付").length);
buttons("追蹤逐會員交付")[0].click();
assert.equal(window.location.hash, "#/deliveries?publication=" + publication.id);
root.render(createElement(DeliveriesScreen, { ...props, search: window.location.hash.split("?")[1] }));
const detail = "查看原始回執與對帳";
await wait(() => buttons(detail).length === 2);
assert.deepEqual(receiptReads, ["/api/v1/deliveries?limit=50",
  "/api/v1/deliveries?" + new URLSearchParams({ limit: "50", cursor: "next", as_of: now })]);
assert.doesNotMatch(document.body.textContent, /unrelated/);
enter(document.querySelector("input"), "bbb");
await wait(() => buttons(detail).length === 1);
buttons(detail)[0].click();
await wait(() => document.body.textContent.includes("evidence-1"));
assert.equal(buttons("查詢供應商並對帳")[0].disabled, true);
// The ordinary receipt has no check grant. Reopen just this delivery,
// then require an explicit check before showing a result or time.
assert.equal(buttons("查核原報告連結").length, 0);
buttons("開啟原交付與連結查核")[0].click();
assert.equal(window.location.hash, "#/deliveries?" + new URLSearchParams({
  publication: publication.id, customer_id: other.customer_id, delivery: other.id,
}));
root.render(createElement(DeliveriesScreen, { ...props, search: window.location.hash.split("?")[1] }));
await wait(() => buttons("查核原報告連結").length === 1 && !buttons("查核原報告連結")[0].disabled);
assert.equal(receiptReads.length, 3);
assert.equal(receiptReads[2], "/api/v1/deliveries?" + new URLSearchParams({
  limit: "50", publication_id: publication.id, customer_id: other.customer_id,
}));
assert.doesNotMatch(document.body.textContent, /原報告連結檢查時點/);
buttons("查核原報告連結")[0].click();
await wait(() => document.body.textContent.includes("舊連結權益不足"));
assert.match(document.body.textContent, /原報告連結檢查時點/);
assert.equal(receiptReads.length, 4);
assert.equal(receiptReads[3], "/api/v1/deliveries?" + new URLSearchParams({
  check_delivery_id: other.id, publication_id: publication.id,
}));
assert.equal(commands.length, 0);
root.render(createElement(DeliveriesScreen, { ...props, key: "operator", identity: staff("delivery_operator"), search: "?delivery=" + first.id }));
await wait(() => document.querySelector("#m09-reason") && document.body.textContent.includes(first.id));
assert.match(document.body.textContent, /provider_result_unknown/);
enter(document.querySelector("#m09-reason"), "check original");
await wait(() => !buttons("查詢供應商並對帳")[0].disabled);
buttons("查詢供應商並對帳")[0].click();
await wait(() => commands.length);
assert.equal(commands.length, 1);
assert.equal(commands[0].url, "/api/v1/deliveries/" + first.id + "/reconciliation");
assert.equal(commands[0].init.headers["If-Match"], '"4"');
assert.ok(commands[0].init.headers["Idempotency-Key"]);
assert.deepEqual(JSON.parse(commands[0].init.body), { reason_code: "check original" });
const original = { ...publication, version: 3, allowed_actions: ["link_publication_correction"] };
const replacement = { ...publication, signature_id: crypto.randomUUID(), id: crypto.randomUUID(), report_version_id: crypto.randomUUID() };
const lookup = async (url, init) => {
  if (init.method === "POST") commands.push({ url, init });
  if (url.includes("limit=")) return Response.json({ items: [original], as_of: now });
  return Response.json(url.endsWith(replacement.id) ? replacement : original);
};
root.render(createElement(PublicationScreen, { ...props, fetcher: lookup, template: "/publications/:id",
  identity: { ...staff("analyst"), roles: ["analyst", "analyst_reviewer"] }, path: "/publications/" + original.id }));
await wait(() => document.querySelector("#replacement-publication-id"));
const field = document.querySelector("#replacement-publication-id");
enter(field, replacement.id);
enter(document.querySelector("#correction-reason"), "correct");
await wait(() => !buttons("查詢替代發布")[0].disabled);
buttons("查詢替代發布")[0].click();
await wait(() => !buttons("建立更正連結")[0].disabled);
enter(field, original.id);
await wait(() => buttons("建立更正連結")[0].disabled);
enter(field, replacement.id);
await wait(() => !buttons("建立更正連結")[0].disabled);
buttons("建立更正連結")[0].click();
await wait(() => commands.length === 2);
assert.equal(commands[1].url, "/api/v1/publications/" + original.id + "/correction-links");
assert.equal(commands[1].init.headers["If-Match"], '"3"');
assert.equal(JSON.parse(commands[1].init.body).replacement_report_version_id, replacement.report_version_id);
root.unmount();
console.log("PASS publication -> member -> original receipt and scoped reconciliation, correction lookup (jsdom)");
