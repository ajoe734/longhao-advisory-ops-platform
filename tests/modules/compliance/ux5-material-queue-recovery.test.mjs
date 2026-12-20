// Exercise the built App, identity selection, router and Materials. Only HTTP is synthetic.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM, VirtualConsole } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const materials = "/api/v1/compliance/materials";
const actor = { key: "operator", actor_id: "10000000-0000-4000-8000-000000000001", actor_type: "human",
  group: "合成", label: "合成行銷", authorization: "synthetic-operator", roles: ["marketing"] };
const tenant = "20000000-0000-4000-8000-000000000001";
const row = { id: "30000000-0000-4000-8000-000000000001", title: "合成素材", latest_revision: 2,
  effective_revision: 1, state: "draft" };
const page = { items: [row], next_cursor: null };

function mount(t, ...responses) {
  const errors = [], reads = [], writes = [];
  const virtualConsole = new VirtualConsole();
  virtualConsole.on("jsdomError", error => errors.push(error.message));
  virtualConsole.on("error", error => errors.push(String(error)));
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true, virtualConsole,
  });
  t.after(() => {
    window.close();
    assert.deepEqual(writes, []);
    assert.deepEqual(errors, []);
  });
  window.fetch = async (url, init = {}) => {
    if (init.method && init.method !== "GET") {
      writes.push([init.method, url]);
      return new Response(null, { status: 500 });
    }
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
    reads.push(url);
    if (init.headers.get("Authorization") !== actor.authorization) return new Response(null, { status: 403 });
    const next = responses.shift();
    if (typeof next === "number") return new Response(null, { status: next });
    return Response.json(next, { headers: { "X-Actor-Id": actor.actor_id, "X-Tenant-Id": tenant } });
  };
  const find = selector => window.document.querySelector(".compliance-workspace " + selector);
  const button = name => [...window.document.querySelectorAll(".compliance-workspace button")]
    .find(control => control.textContent === name);
  function click(name) {
    const control = button(name);
    assert.ok(control && !control.disabled, name);
    control.click();
  }
  async function until(check) {
    for (let i = 0; i < 150; i++) {
      assert.deepEqual(errors, []);
      if (check()) return;
      await delay(10);
    }
    assert.fail(`${check} — workspace=${!!find("nav")}, reload=${!!button("重新載入")}, GET=${reads.length}, writes=${writes.length}`);
  }
  window.eval(script);
  return { find, button, click, until, reads };
}

async function expectFailure(ui) {
  await ui.until(() => ui.find('[role="alert"]'));
  assert.equal(ui.find('[role="alert"]').textContent, "無法取得素材清單，請重新載入。");
  assert.doesNotMatch(ui.find("section").textContent, /尚無素材|新增素材|下一頁/);
  assert.equal(ui.find("li button"), null);
}

test("valid empty queue allows creation and reload", async t => {
  const ui = mount(t, { items: [], next_cursor: null }, page);
  await ui.until(() => ui.find("section")?.textContent.includes("尚無素材。"));
  assert.equal(ui.find('[role="alert"]'), null);
  assert.ok(ui.button("新增素材"));
  ui.click("重新載入");
  await ui.until(() => ui.button("合成素材 · v2 · 草稿 · 可用 v1"));
  assert.deepEqual(ui.reads, [materials, materials]);
});

for (const [name, broken] of [
  ["missing items", { next_cursor: null }],
  ["null row", { items: [null], next_cursor: null }],
]) {
  test("material queue reload · " + name, async t => {
    const ui = mount(t, broken, page);
    await expectFailure(ui);
    assert.deepEqual(ui.reads, [materials]);
    ui.click("重新載入");
    await ui.until(() => ui.button("合成素材 · v2 · 草稿 · 可用 v1"));
    assert.ok(ui.button("新增素材"));
    assert.equal(ui.find('[role="alert"]'), null);
    assert.deepEqual(ui.reads, [materials, materials]);
  });
}
