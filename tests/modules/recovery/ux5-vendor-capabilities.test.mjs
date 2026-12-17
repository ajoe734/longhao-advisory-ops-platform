// Run npm --prefix apps/admin run build first. The vendor response body passes through verbatim.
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

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for " + check);
}

async function openCase(t) {
  const bridge = spawn("python3", ["-B", "-u", "tests/modules/recovery/test_ux5_vendor_capabilities.py"], {
    cwd: new URL("../../../", import.meta.url), stdio: ["pipe", "pipe", "inherit"],
    env: { ...process.env, PYTHONPATH: ".:apps/api/src", LONGHAO_DECISION_SQLITE_PATH: ":memory:" },
  });
  const closed = once(bridge, "close");
  t.after(async () => {
    bridge.stdin.end();
    assert.equal((await closed)[0], 0);
  });
  const lines = createInterface({ input: bridge.stdout })[Symbol.asyncIterator]();
  const receive = async () => JSON.parse((await lines.next()).value);
  const { id, actors } = await receive();
  const { window } = new JSDOM(html, {
    url: "https://synthetic.invalid/admin/?as=owner#/operations/jobs",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const { document } = window;
  window.innerWidth = 1440;
  window.innerHeight = 900;
  document.head.append(Object.assign(document.createElement("style"), { textContent: css }));
  window.confirm = () => true;
  const calls = [];
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: actors });
    if (url.startsWith("/api/v1/operations/recovery?")) {
      return Response.json({ items: [], next_after: null, counts: { waiting: 0, unknown: 0, succeeded: 0, failed: 0 } });
    }
    const request = { method: init.method ?? "GET", url, headers: Object.fromEntries(init.headers), content: init.body };
    bridge.stdin.write(JSON.stringify(request) + "\n");
    const reply = await receive();
    calls.push({ ...request, status: reply.status, data: JSON.parse(reply.body) });
    return new Response(reply.body, { status: reply.status, headers: reply.headers });
  };
  window.eval(script);
  const find = selector => document.querySelector(selector);
  const button = label => [...document.querySelectorAll(".screen button")].find(b => b.textContent === label);
  const click = async label => {
    await until(() => button(label)?.disabled === false);
    button(label).click();
  };
  const change = (element, value) => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value").set.call(element, value);
    element.dispatchEvent(new window.Event(element.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  };
  await click("供應商風險與合約");
  await until(() => find("#vendor-id"));
  change(find("#vendor-id"), id);
  await click("查詢供應商原案");
  await until(() => find("#vendor-detail")?.textContent === "尚未送審 · v0");
  return { id, calls, button, click, find };
}

test("S21.2 opens the submit command from an unmodified HTTP view", async t => {
  const ui = await openCase(t);
  assert.equal(ui.calls[0].url, "/api/v1/operations/vendor-engagements/" + ui.id);
  assert.equal(ui.calls[0].status, 200);
  assert.ok(ui.button("送審供應商方案"), ui.find(".work-actions")?.textContent);
  assert.deepEqual(ui.calls[0].data.allowed_actions, ["submit"]);
});
