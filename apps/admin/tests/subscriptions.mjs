// Run from repository root with tsx and jsdom. Uses TestClient over stdio.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createRequire, register } from "node:module";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
const { JSDOM } = createRequire(import.meta.url)("jsdom");
register("data:text/javascript," + encodeURIComponent(
  "export function load(u,o,next){return u.endsWith('.css')?{format:'module',source:'',shortCircuit:true}:next(u,o)}"
), import.meta.url);
const { window } = new JSDOM('<main></main>', { url: "https://synthetic.invalid/admin/" });
Object.assign(globalThis, { window, document: window.document, HTMLElement: window.HTMLElement, Node: window.Node });
const { createElement } = await import("react");
const { createRoot } = await import("react-dom/client");
const { SCREENS } = await import("../src/screens/index.ts");
const { authorizedFetch, fetchDevIdentities } = await import("../src/shell/runtime.ts");
const root = createRoot(document.querySelector("main"));
const bridge = spawn("python3", ["apps/admin/tests/subscription_bridge.py"], { stdio: ["pipe", "pipe", "inherit"] });
const exit = new Promise(resolve => bridge.on("close", resolve));
const lines = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
// jsdom has no layout. Record scroll requests and leave viewport checks to Edge.
const scrolls = [];
window.HTMLElement.prototype.scrollIntoView = function (options) {
  scrolls.push([this.id, options.block]);
};
const posts = [];
globalThis.fetch = async (path, options = {}) => {
  const headers = Object.fromEntries(new Headers(options.headers));
  const method = options.method ?? "GET";
  bridge.stdin.write(JSON.stringify({ method, path, headers, body: options.body }) + "\n");
  const result = JSON.parse((await lines.next()).value);
  if (method === "POST") posts.push({ path, headers, body: JSON.parse(options.body), status: result.status });
  return Response.json(result.body, { status: result.status, headers: result.etag ? { ETag: result.etag } : {} });
};
async function until(predicate) {
  for (let i = 0; i < 500; i++) {
    if (predicate()) return;
    await delay(20);
  }
  assert.fail(document.body.textContent);
}
const button = text => [...document.querySelectorAll("button")].find(row => row.textContent === text);
function fill(input, value) {
  Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, value);
  input.dispatchEvent(new window.Event("input", { bubbles: true }));
}
try {
  const identity = (await fetchDevIdentities()).find(row => row.key === "member-a");
  const props = { identity, fetcher: authorizedFetch(identity) };
  root.render(createElement(SCREENS["UI-03"], { ...props, path: "/applications", template: "/applications" }));
  await until(() => button("選擇模型訊號訂閱"));
  const lookup = document.querySelector(".lookup input");
  fill(lookup, "   ");
  const lookupError = () => document.getElementById(lookup.getAttribute("aria-describedby"));
  for (let attempt = 1; attempt <= 2; attempt++) {
    button("開啟").focus();
    button("開啟").click();
    await until(() => scrolls.length === attempt);
    assert.match(lookupError().textContent, /請輸入訂閱申辦 ID/);
    assert.equal(window.location.hash, "");
    assert.equal(document.activeElement, lookup);
    assert.deepEqual(scrolls.at(-1), [lookupError().id, "center"]);
  }
  fill(lookup, "application-1");
  await until(() => !lookupError());
  button("開啟").click();
  assert.equal(window.location.hash, "#/applications/application-1");
  window.location.hash = "";
  button("選擇模型訊號訂閱").click();
  const models = () => document.querySelectorAll("input[type=checkbox]");
  await until(() => models().length >= 2);
  assert.ok(button("建立申辦").disabled);
  models()[0].click();
  models()[1].click();
  await until(() => document.body.textContent.includes("每月合計 2400.00 TWD"));
  const preceding = document.querySelector("fieldset input");
  // Edge drops focus to BODY when the submitting fieldset becomes disabled.
  document.activeElement.blur();
  assert.equal(document.activeElement, document.body);
  fill(preceding, "bad-contract");
  button("建立申辦").click();
  const alert = () => document.querySelector('[role="alert"]');
  await until(alert);
  assert.equal(posts[1].status, 422);
  assert.match(alert().textContent, /原契約 ID.*UUID.*留空/);
  assert.doesNotMatch(alert().textContent, /object Object|bad-contract/);
  assert.equal(preceding.value, "bad-contract");
  assert.equal(preceding.getAttribute("aria-invalid"), "true");
  assert.equal(document.getElementById(preceding.getAttribute("aria-describedby")), alert());

  assert.equal(preceding.matches(":disabled"), false);
  assert.equal(document.activeElement, preceding);
  assert.deepEqual(scrolls.at(-1), ["preceding-contract-error", "center"]);

  fill(preceding, "still-invalid");
  await until(() => !alert());
  button("建立申辦").click();
  lookup.focus();
  await until(alert);
  assert.equal(posts[2].status, 422);
  assert.equal(document.activeElement, lookup);
  assert.equal(scrolls.length, 3);

  const unknown = "12345678-1234-4234-8234-123456789abc";
  fill(preceding, " " + unknown + " ");
  await until(() => !alert());
  button("建立申辦").click();
  await until(alert);
  assert.equal(posts[3].body.preceding_contract_id, unknown);
  assert.equal(posts[3].status, 404);
  assert.match(alert().textContent, /preceding_contract_unavailable：找不到可升級的現有契約。（[0-9a-f-]+）/);
  assert.notEqual(preceding.getAttribute("aria-invalid"), "true");

  fill(preceding, "   ");
  await until(() => !alert());
  button("建立申辦").click();
  await until(() => window.location.hash.startsWith("#/applications/"));
  assert.deepEqual(posts[0].body, { action: "select", portfolio_refs: ["model-a", "model-b"] });
  assert.match(posts[0].headers["if-match"], /^"\d+"$/);
  assert.equal(posts[4].status, 201);
  assert.equal(posts[4].body.preceding_contract_id, null);
  assert.ok(posts[1].body.handoff_id);
  assert.equal(posts[4].body.handoff_id, posts[1].body.handoff_id);
  assert.equal(new Set(posts.slice(1).map(post => post.headers["idempotency-key"])).size, 4);
  assert.deepEqual(Object.keys(posts[1].body).sort(), ["handoff_id", "plan_id", "preceding_contract_id"]);
  root.render(createElement(SCREENS["UI-04"], { ...props, path: window.location.hash.slice(1), template: "/applications/:id" }));
  await until(() => button("放棄本次申辦"));
  assert.match(document.body.textContent, /2400.00 TWD/);
  assert.ok(button("建立契約客簽"));
  button("放棄本次申辦").click();
  await until(() => document.body.textContent.includes("已放棄"));
  assert.match(posts[5].headers["if-match"], /^"\d+"$/);
  assert.ok(posts.every(post => post.headers["idempotency-key"]));
  assert.deepEqual(posts.map(post => post.status), [200, 422, 422, 404, 201, 200]);
  const { request } = await import("../src/features/subscriptions/api.ts");
  const { describe } = await import("../src/screens/common.tsx");
  await assert.rejects(request(props.fetcher, "/subscriptions/applications", {
    body: { plan_id: "standard_member", handoff_id: unknown }, key: "subscription-unexpected-handoff",
  }), failure => {
    assert.equal(failure.status, 422);
    assert.match(describe(failure), /unexpected_match_handoff：該方案不使用模型匹配交接。（[0-9a-f-]+）/);
    return true;
  });
  console.log("PASS UI-03/04", posts.map(post => [post.path, post.status]));
} finally {
  root.unmount();
  bridge.stdin.end();
  assert.equal(await exit, 0);
  window.close();
}
