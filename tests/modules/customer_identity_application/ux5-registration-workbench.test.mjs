// Real App, hash routing, workbench, queue, receipt and command client.
// Replay this run's composed ASGI responses at the transport boundary.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = new URL("../../../apps/admin/", import.meta.url);
const admin = createRequire(new URL("package.json", root));
const { JSDOM } = admin("jsdom");
const { build } = admin("vite");
const [bundle] = await build({
  root: fileURLToPath(root), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "App" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const records = JSON.parse(execFileSync("python3", [
  fileURLToPath(new URL("test_ux5_registration_work_items.py", import.meta.url)),
], { cwd: new URL("../../../", import.meta.url), env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, encoding: "utf8" }));
const operator = "cms-operator";
const original = records[operator];
const { id, customer_id: customer, answer_sha256: digest } = original.detail;
const list = "/api/v1/legendflow/registrations";
const scoped = list + "?customer_id=" + customer;
const read = list + "/" + id;
const card = "/api/v1/customers/" + customer + "/360";
const work = "/api/v1/work-items";
const link = original.work.items.find(item => item.open_path.includes(id)).open_path;
const other = "00000000-0000-4000-8000-000000000099";
const problem = status => Response.json({ code: status === 409 ? "registration_list_changed" : "failed",
  correlation_id: "ref-" + status, detail: "private-error" }, { status });
const json = row => Response.json(row, { headers: { ETag: '"' + row.version + '"' } });

function login(t, actor = operator, path = "/work", overrides = {}) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=" + actor + "#" + path, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { document } = window;
  const find = selector => document.querySelector(selector);
  const button = label => [...document.querySelectorAll("button")].find(item => item.textContent.trim() === label);
  const text = () => find("main").textContent;
  const reads = [], writes = [], unexpected = [];
  const identities = Object.keys(records).map(key => ({
    key, label: key, group: "合成", actor_type: "human", actor_id: key,
    roles: [key.replaceAll("-", "_")], authorization: "synthetic-" + key,
  }));
  window.confirm = () => true;
  window.scrollTo = () => {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M01", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    const key = identities.find(row => init.headers.get("Authorization") === row.authorization)?.key;
    const data = records[key];
    if (!data) { unexpected.push("identity"); return problem(401); }
    if (init.method && init.method !== "GET") {
      writes.push({ url, ...init });
      return overrides.post?.() ?? problem(503);
    }
    reads.push({ url, key, include: init.headers.get("X-Include-Open-Corrections") });
    if (url === work) return Response.json(overrides.work ?? data.work);
    if (url === card) return overrides.card?.() ?? json(data.context);
    if (url === read) return overrides.detail?.(key) ?? json(data.detail);
    if (url.startsWith(list + "?")) return overrides.page?.(url) ?? Response.json(data.page);
    unexpected.push(url);
    return problem(404);
  };
  t.after(() => { window.close(); assert.deepEqual(unexpected, []); });
  window.eval(script);
  async function until(check) {
    for (let i = 0; i < 250; i++) {
      if (check()) return;
      await delay(10);
    }
    assert.fail("No match for " + check + " — " + text());
  }
  function change(input, value) {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value").set.call(input, value);
    input.dispatchEvent(new window.Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  }
  async function open() {
    await until(() => button("開啟工作"));
    find('[id="registration:' + id + '"] > button').click();
    await until(() => window.location.hash === "#" + link && text().includes(digest));
  }
  return { window, find, button, text, reads, writes, until, change, open };
}

for (const actor of Object.keys(records)) {
  test(actor + " opens the original from My Work and the same customer queue without ID entry", async t => {
    const ui = login(t, actor);
    await ui.open();
    assert.deepEqual(ui.reads.map(r => r.url), [work, card, read]);
    assert.equal(ui.reads.at(-1).include, "true");
    assert.ok(ui.text().includes(original.detail.event_id));
    assert.equal(!!ui.button("提出更正要求"), actor === operator);
    ui.button("查看本戶收件清單").click();
    await ui.until(() => ui.find("tbody tr button"));
    assert.equal(ui.reads.at(-1).url, scoped);
    assert.equal(!!ui.find('select[name="has_open_correction"]'), actor === operator);
    assert.ok(!ui.text().includes(digest));
    ui.find('button[aria-label="開啟收件 ' + id + '"]').click();
    await ui.until(() => ui.text().includes(digest));
    assert.deepEqual(ui.reads.slice(-2).map(r => r.url), [card, read]);
    ui.button("返回原工作清單").click();
    await ui.until(() => ui.button("開啟工作"));
    assert.equal(ui.reads.at(-1).url, work);
    assert.ok(ui.reads.every(r => r.key === actor));
    assert.deepEqual(ui.writes, []);
  });
}
