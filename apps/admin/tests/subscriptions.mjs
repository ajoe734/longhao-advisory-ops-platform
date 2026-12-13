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
try {
  const identity = (await fetchDevIdentities()).find(row => row.key === "member-a");
  const props = { identity, fetcher: authorizedFetch(identity) };
  root.render(createElement(SCREENS["UI-03"], { ...props, path: "/applications", template: "/applications" }));
  await until(() => button("選擇模型訊號訂閱"));
  button("選擇模型訊號訂閱").click();
  const models = () => document.querySelectorAll("input[type=checkbox]");
  await until(() => models().length >= 2);
  assert.ok(button("建立申辦").disabled);
  models()[0].click();
  models()[1].click();
  await until(() => document.body.textContent.includes("每月合計 2400.00 TWD"));
  button("建立申辦").click();
  await until(() => window.location.hash.startsWith("#/applications/"));
  assert.deepEqual(posts[0].body, { action: "select", portfolio_refs: ["model-a", "model-b"] });
  assert.match(posts[0].headers["if-match"], /^"\d+"$/);
  assert.equal(posts[1].status, 201);
  assert.deepEqual(Object.keys(posts[1].body).sort(), ["handoff_id", "plan_id", "preceding_contract_id"]);
  root.render(createElement(SCREENS["UI-04"], { ...props, path: window.location.hash.slice(1), template: "/applications/:id" }));
  await until(() => button("放棄本次申辦"));
  assert.match(document.body.textContent, /2400.00 TWD/);
  assert.ok(button("建立契約客簽"));
  button("放棄本次申辦").click();
  await until(() => document.body.textContent.includes("已放棄"));
  assert.match(posts[2].headers["if-match"], /^"\d+"$/);
  assert.ok(posts.every(post => post.headers["idempotency-key"] && post.status < 300));
  console.log("PASS UI-03/04", posts.map(post => [post.path, post.status]));
} finally {
  root.unmount();
  bridge.stdin.end();
  assert.equal(await exit, 0);
  window.close();
}
