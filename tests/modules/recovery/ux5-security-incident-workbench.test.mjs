// Run npm --prefix apps/admin run build first. No listening socket or live providers.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const read = path => readFileSync(new URL("dist/" + path, admin), "utf8");
const html = read("index.html");
const script = read(html.match(/src="\/admin\/([^"]+)"/)[1]);
const css = read(html.match(/href="\/admin\/([^"]+)"/)[1]);
const prefix = "/api/v1/operations/security-incidents/";
const identities = ["owner", "checker", "other", "foreign"].map(key => ({
  key, actor_id: crypto.randomUUID(), actor_type: "human", label: key, group: "合成",
  roles: key === "checker" ? ["compliance_supervisor"] : ["contract_operator", "delivery_operator"],
  authorization: "synthetic-" + key,
}));

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for " + check);
}

function change(element, value) {
  const win = element.ownerDocument.defaultView;
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value").set.call(element, value);
  element.dispatchEvent(new win.Event(element.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
}

async function mount(t, respond) {
  const { window } = new JSDOM(html, {
    url: "https://synthetic.invalid/admin/?as=owner#/operations/jobs",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  window.innerWidth = 1440;
  window.innerHeight = 900;
  document.head.append(Object.assign(document.createElement("style"), { textContent: css }));
  const requests = [], prompts = [];
  window.confirm = message => { prompts.push(message); return true; };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (url.startsWith("/api/v1/operations/recovery?")) {
      return Response.json({ items: [], next_after: null, counts: { waiting: 0, unknown: 0, succeeded: 0, failed: 0 } });
    }
    const headers = init.headers;
    const actor = identities.find(i => i.authorization === headers.get("Authorization"))?.key;
    const request = { url, actor, method: init.method ?? "GET", body: init.body, cache: init.cache,
      type: headers.get("Content-Type"), etag: headers.get("If-Match"), key: headers.get("Idempotency-Key"),
      tenant: headers.has("X-Tenant-Id"), correlation: headers.has("X-Correlation-Id") };
    requests.push(request);
    return respond(request);
  };
  window.eval(script);
  const find = selector => document.querySelector(selector);
  const button = name => [...document.querySelectorAll(".screen button")].find(b => b.textContent === name);
  const text = () => find(".screen")?.textContent ?? "";
  const click = async name => {
    await until(() => button(name) && !button(name).disabled);
    button(name).click();
  };
  const enter = async () => {
    await until(() => find("#recovery-queue"));
    assert.ok(button("資安事件"), "missing S21.3 incident entry");
    await click("資安事件");
    await until(() => find("#incident-id"));
  };
  await until(() => find(".identity select")?.value === "owner" && find("#recovery-queue"));
  return { window, document, requests, prompts, find, button, text, click, enter };
}

test("1440 · filtered recovery queue opens S21.3 without prefetch and restores keyboard focus", async t => {
  const { window, document, find, button, enter, requests } = await mount(t);
  change(find(".recovery-filters select"), "delivery");
  await enter();
  assert.equal(window.innerWidth, 1440);
  assert.equal(find("#recovery-queue"), null);
  assert.equal(document.activeElement, find("#incident-id"));
  assert.equal(window.getComputedStyle(find(".work-layout")).display, "grid");
  const back = button("返回恢復清單");
  back.focus();
  assert.equal(document.activeElement, back);
  // jsdom has no native Enter default. Dispatch keyboard activation with detail 0.
  if (back.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }))) {
    back.click();
  }
  await until(() => find("#recovery-queue"));
  assert.equal(find(".recovery-filters select").value, "delivery");
  assert.equal(document.activeElement, button("資安事件"));
  assert.deepEqual(requests, []);
});
