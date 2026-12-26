// Exercise the built App, identity selection, router and Materials. Only HTTP is synthetic.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { isReview, materialUrl, reviewOf } from "./ux5-usage-review-fixture.mjs";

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
const first = { ...page, next_cursor: "page+two/=" };
const nextUrl = materials + "?cursor=page%2Btwo%2F%3D";
const firstLabel = "合成素材 · v2 · 草稿 · 核准 v1 · 有效期待核對";

function mount(t, ...responses) {
  const errors = [], reads = [], writes = [];
  const details = new Map();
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
    if (init.headers.get("Authorization") !== actor.authorization) return new Response(null, { status: 403 });
    if (isReview(url)) {
      const next = reviewOf(details.get(materialUrl(url)), materialUrl(url).split("/").at(-1));
      return typeof next === "number" ? new Response(null, { status: next }) : Response.json(next, { headers: { "X-Actor-Id": actor.actor_id, "X-Tenant-Id": tenant } });
    }
    reads.push(url);
    const next = details.has(url) ? details.get(url) : responses.shift();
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
  return { find, button, click, until, reads, window, details };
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
  await ui.until(() => ui.button(firstLabel));
  assert.deepEqual(ui.reads, [materials, materials]);
});

for (const [name, broken] of [
  ["missing items", { next_cursor: null }],
  ["null row", { items: [null], next_cursor: null }],
  ["array-like items", { items: { length: 0 }, next_cursor: null }],
  ["invalid cursor", { ...page, next_cursor: {} }],
  ["unencodable cursor", { ...page, next_cursor: "\ud800" }],
  ...[
    ["blank id", { id: " " }], ["invalid path segment", { id: "../other" }],
    ["object title", { title: {} }], ["blank title", { title: " " }],
    ["missing latest revision", { latest_revision: undefined }], ["zero revision", { latest_revision: 0 }],
    ["fractional effective revision", { effective_revision: 1.5 }], ["object effective revision", { effective_revision: {} }],
    ["non-text state", { state: [] }], ["inherited state key", { state: "__proto__" }],
  ].map(([name, patch]) => [name, { ...page, items: [{ ...row, ...patch }] }]),
]) {
  test("material queue reload · " + name, async t => {
    const ui = mount(t, broken, page);
    await expectFailure(ui);
    assert.deepEqual(ui.reads, [materials]);
    ui.click("重新載入");
    await ui.until(() => ui.button(firstLabel));
    assert.ok(ui.button("新增素材"));
    assert.equal(ui.find('[role="alert"]'), null);
    assert.deepEqual(ui.reads, [materials, materials]);
  });
}

test("broken second page hides every row, retries the same cursor and supports returning to page one", async t => {
  const future = { ...row, id: "30000000-0000-4000-8000-000000000002", title: "後頁素材",
    state: "future", effective_revision: null };
  const ui = mount(t, first, { ...first, items: [future, null] }, { items: [future], next_cursor: null }, first);
  await ui.until(() => ui.button(firstLabel));
  ui.click("下一頁");
  await expectFailure(ui);
  assert.ok(ui.button("回第一頁"));
  ui.click("重新載入");
  await ui.until(() => ui.find("li button"));
  assert.equal(ui.find("li button").textContent, "後頁素材 · v2 · 未知狀態");
  assert.equal(ui.find("li button").disabled, false);
  assert.ok(ui.button("新增素材"));
  assert.equal(ui.button("下一頁"), undefined);
  assert.equal(ui.find('[role="alert"]'), null);
  ui.click("回第一頁");
  await ui.until(() => ui.button(firstLabel));
  assert.equal(ui.button("回第一頁"), undefined);
  assert.ok(ui.button("下一頁"));
  assert.deepEqual(ui.reads, [materials, nextUrl, nextUrl, materials]);
});

for (const status of [401, 403]) {
  test("malformed queue followed by denied GET " + status + " and reauthorization", async t => {
    const ui = mount(t, { items: [null], next_cursor: null }, status, page);
    await expectFailure(ui);
    ui.click("重新載入");
    await ui.until(() => ui.find('[data-state="denied"]'));
    assert.match(ui.find('[data-state="denied"]').textContent, /目前無權讀取素材/);
    assert.equal(ui.button("新增素材"), undefined);
    assert.equal(ui.find("li button"), null);
    assert.equal(ui.find("form"), null);
    ui.click("重新載入");
    await ui.until(() => ui.button(firstLabel));
    assert.equal(ui.find('[data-state="denied"]'), null);
    assert.deepEqual(ui.reads, [materials, materials, materials]);
  });
}

test("failed page keeps the selected draft and asks before reloading its detail", async t => {
  const returned = { ...row, latest_revision: 1, state: "returned", effective_revision: null };
  const ui = mount(t, { ...first, items: [returned] }, { next_cursor: null }, { items: [], next_cursor: null });
  const path = materials + "/" + row.id;
  ui.details.set(path, {
    id: row.id, version: 3, tenant_id: tenant, created_by: actor.actor_id, effective_revision: null,
    allowed_actions: ["revise_compliance_material"], uses: [], metrics_by_source: [],
    versions: [{ revision: 1, revision_sha256: "a".repeat(64), state: returned.state, title: row.title,
      created_by: actor.actor_id, purpose: "event", audience: "members", channel: "event", source_ref: "event-1",
      content: "合成內文", content_evidence: { asset_id: "asset", sha256: "b".repeat(64), label: "合成附件" },
      service_scope: "existing_services", decisions: [] }],
  });
  const prompts = [];
  ui.window.confirm = message => prompts.push(message) === 2;
  const title = () => ui.find('.compliance-form [name="title"]');
  const label = "合成素材 · v1 · 退回補正";
  await ui.until(() => ui.button(label));
  ui.click(label);
  await ui.until(title);
  ui.find("details:has(form) summary").click();
  title().value = "尚未送出的補正";
  ui.click("下一頁");
  await expectFailure(ui);
  ui.click("重新載入");
  assert.match(prompts[0], /尚未送出/);
  assert.equal(title().value, "尚未送出的補正");
  assert.deepEqual(ui.reads, [materials, path, nextUrl]);
  ui.click("重新載入");
  await ui.until(() => ui.find("section")?.textContent.includes("尚無素材。") && title());
  assert.equal(prompts.length, 2);
  assert.equal(title().value, "尚未送出的補正");
  assert.deepEqual(ui.reads.slice(3).sort(), [path, nextUrl].sort());
});
