// Run after the admin build. The App, router, identity selector and native forms
// come from dist. Only HTTP is synthetic. No development server is needed.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { emptyReview, isReview, materialUrl } from "./ux5-usage-review-fixture.mjs";
import { assessment } from "./ux5-policy-fixture.mjs";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const path = "/materials/m1";
const scope = "model_signal_subscription";
const evidence = (id) => ({ asset_id: "asset-" + id, sha256: String(id).repeat(64), label: "合成附件" });
const revision = {
  revision: 1, revision_sha256: "a".repeat(64), state: "submitted", title: "合成素材",
  created_by: "maker", purpose: "event", audience: "members", channel: "event", source_ref: "event-1",
  content: "合成內文", content_evidence: evidence(0), service_scope: "existing_services", decisions: [],
  valid_from: "2025-01-01T00:00:00Z", valid_until: "2099-12-31T00:00:00Z",
};
const material = {
  id: "m1", tenant_id: "tenant", created_by: "maker", version: 2, versions: [revision],
  effective_revision: null, allowed_actions: ["decide_compliance_material"], uses: [], metrics_by_source: [],
};
const policy = {
  ...revision, ...assessment, service_scope: scope, document: "contract", change_summary: "合成修訂",
  document_evidence: evidence(0), training_evidence: evidence(8), filing_receipt: null, decision: null,
};
const line = { service_scope: scope, document: "contract", company_status: "TBD", versions: [policy] };
const board = { version: 2, allowed_actions: ["decide_compliance_policy"], lines: [line],
  service_gates: { items: [{ service_scope: scope, company_status: "TBD" }] } };
const fields = { decision: "approve", reason: "合成依據", evidence: "第一次附件" };
const receipt = { decision: "approve", reason: fields.reason, actor_id: "operator", evidence: evidence(1) };
const failure = status => new Response(null, { status, headers: { "X-Correlation-Id": "ref-" + status } });
async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, route, initial, response) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const actor = { key: "operator", actor_id: "operator", group: "合成", label: "合成人員",
    authorization: "synthetic-operator", roles: ["compliance_supervisor"] };
  const ui = { current: initial, posts: [], reads: [] };
  window.fetch = async (url, init = {}) => {
    if (init.method === "POST") {
      ui.posts.push({ url, key: init.headers.get("Idempotency-Key"), body: JSON.parse(init.body) });
      if (url === "/internal/platform/world/assets") return Response.json(evidence(1), { status: 201 });
      return response();
    }
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
    if (init.headers.get("Authorization") !== actor.authorization) return failure(403);
    if (url === "/api/v1/compliance/materials") return Response.json({
      items: [{ id: "m1", title: revision.title, state: revision.state, latest_revision: 1 }], next_cursor: null,
    });
    if (isReview(url) && materialUrl(url) === "/api/v1/compliance" + route) {
      return typeof ui.current === "number" ? failure(ui.current) : Response.json(emptyReview(material));
    }
    if (url !== "/api/v1/compliance" + route) return failure(404);
    ui.reads.push(route);
    return typeof ui.current === "number" ? failure(ui.current) : Response.json(ui.current);
  };
  const find = selector => window.document.querySelector(selector);
  const button = name => [...window.document.querySelectorAll("button")].find(b => b.textContent.startsWith(name));
  const click = async name => {
    await until(() => button(name));
    button(name).click();
  };
  const text = () => find(".compliance-workspace")?.textContent ?? "";
  window.eval(script);
  await until(() => button(revision.title));
  await click(route === path ? revision.title : "制度版本");
  return Object.assign(ui, { find, button, click, text });
}

const policies = "/policies";
async function recover(t, route, broken, restored, expected) {
  const ui = await mount(t, route, broken);
  await until(() => ui.text().includes("無法取得原筆，請重新查詢。"));
  assert.equal(ui.find(".compliance-form"), null);
  ui.current = restored;
  await ui.click("重新載入");
  await until(() => ui.text().includes(expected));
  assert.doesNotMatch(ui.text(), /無法取得原筆/);
  assert.deepEqual(ui.reads, [route, route]);
  assert.deepEqual(ui.posts, []);
}

test("null policy line keeps the workspace and recovers by GET", t =>
  recover(t, policies, { ...board, lines: [null] }, board, policy.change_summary));

const gate = board.service_gates.items[0];
const usage = {
  id: "use-1", placement_ref: "合成位置", used_at: "2026-12-01T00:00:00Z",
  revision: 1, revision_sha256: revision.revision_sha256, source_ref: revision.source_ref,
  purpose: revision.purpose, channel: revision.channel, audience: revision.audience,
  cost_twd_cents: 0, opportunities: 0, conversions: 0, evidence: evidence(2),
  approval_evidence: evidence(3), policy_versions: [], actor_id: "operator", mode: "synthetic",
};
for (const [name, patch] of [
  ["missing line fields", { lines: [{}] }],
  ["null gate", { service_gates: { items: [null] } }],
  ["non-boolean display gate", { service_gates: { items: [{ ...gate, customer_display_allowed: "false" }] } }],
  ["non-array versions", { lines: [{ ...line, versions: {} }] }],
  ["null revision", { lines: [{ ...line, versions: [null] }] }],
  ["incomplete training evidence", { lines: [{ ...line, versions: [{ ...policy, training_evidence: {} }] }] }],
  ["invalid decision", { lines: [{ ...line, versions: [{ ...policy, decision: {} }] }] }],
  ["object summary", { lines: [{ ...line, versions: [{ ...policy, change_summary: {} }] }] }],
]) {
  test("policy GET recovery · " + name, t => recover(t, policies, { ...board, ...patch, version: 99 },
    { ...board, lines: [{ ...line, company_status: "future", versions: [] }] }, "待提出版本"));
}

for (const [name, patch] of [
  ["array-like versions", { versions: { length: 1 } }],
  ["null historical version", { versions: [null, revision] }],
  ["missing content", { versions: [{ ...revision, content_evidence: null }] }],
  ["null decision", { versions: [{ ...revision, decisions: [null] }] }],
  ["object evidence label", { versions: [{ ...revision, content_evidence: { ...evidence(0), label: {} } }] }],
  ["null use", { uses: [null] }],
  ["missing approval evidence", { uses: [{ ...usage, approval_evidence: null }] }],
  ["missing references", { uses: [{ ...usage, policy_versions: null }] }],
  ["null policy reference", { uses: [{ ...usage, policy_versions: [null] }] }],
  ["null metric", { metrics_by_source: [null] }],
]) {
  test("material GET recovery · " + name, t => recover(t, path, { ...material, ...patch, version: 99 },
    { ...material, versions: [{ ...revision, state: "future" }], uses: [usage] }, usage.placement_ref));
}

for (const status of [401, 403]) {
  test("malformed policy followed by denied GET " + status, async t => {
    const ui = await mount(t, policies, { ...board, lines: [null] });
    await until(() => ui.text().includes("無法取得原筆"));
    ui.current = status;
    await ui.click("重新載入");
    await until(() => ui.find('[data-state="denied"]'));
    assert.equal(ui.find(".compliance-form"), null);
    assert.deepEqual(ui.posts, []);
    assert.deepEqual(ui.reads, [policies, policies]);
  });
}

async function decide(t, route, response) {
  const ui = await mount(t, route, route === policies ? board : material, response);
  const label = route === policies ? "提交制度覆核" : "提交覆核決定";
  await until(() => ui.button(label));
  const button = ui.button(label);
  for (const [name, value] of Object.entries(fields)) button.form.elements.namedItem(name).value = value;
  button.form.requestSubmit(button);
  return ui;
}

for (const [route, saved, broken] of [
  [policies, { ...board, version: 3, lines: [{ ...line, versions: [{ ...policy, state: "approved", decision: receipt }] }] },
    { service_gates: { items: [null] } }],
  [path, { ...material, version: 3, versions: [{ ...revision, state: "approved", decisions: [receipt] }], effective_revision: 1 },
    { uses: [null] }],
]) {
  test(route + " intact decision response confirms the same submission", async t => {
    const ui = await decide(t, route, () => Response.json(saved));
    await until(() => ui.text().includes("已保存"));
    assert.equal(ui.find('[data-state="unknown"]'), null);
    assert.equal(ui.posts.length, 2);
  });

  test(route + " malformed 200 keeps the original key across failed and successful reload", async t => {
    const ui = await decide(t, route, () => Response.json({ ...saved, ...broken }));
    await until(() => ui.find('[data-state="unknown"]'));
    const key = ui.posts[1].key;
    assert.ok(key);
    for (const [current, marker] of [[{ ...saved, ...broken }, "無法取得原筆"], [saved, "asset-1"]]) {
      ui.current = current;
      await ui.click("重新載入");
      await until(() => ui.text().includes(marker) && ui.find('[data-state="unknown"]'));
      assert.ok(ui.find('[data-state="unknown"]').textContent.includes(key));
      assert.doesNotMatch(ui.text(), /已保存|原命令已確認/);
    }
    assert.deepEqual(ui.posts.map(post => post.url), ["/internal/platform/world/assets", "/api/v1/compliance" + route + "/decisions"]);
    assert.equal(ui.posts[1].body.evidence_asset_id, "asset-1");
  });
}

test("412 with a broken read waits for a valid comparison without resubmitting", async t => {
  let respond;
  const pending = new Promise(resolve => { respond = resolve; });
  const ui = await decide(t, policies, () => pending);
  ui.current = { ...board, lines: [null] };
  respond(failure(412));
  await until(() => ui.text().includes("無法取得原筆") && ui.button("查詢原筆"));
  ui.current = { ...board, version: 4 };
  await ui.click("查詢原筆");
  await until(() => ui.find('[data-state="changed"]'));
  assert.match(ui.text(), /版本 .*2.*版本 .*4/);
  assert.equal(ui.posts.length, 2);
});
