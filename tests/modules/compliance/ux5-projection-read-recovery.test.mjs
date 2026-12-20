// Run after the admin build. The App, router, identity selector and native forms
// come from dist. Only HTTP is synthetic. No development server is needed.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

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
};
const material = {
  id: "m1", tenant_id: "tenant", created_by: "maker", version: 2, versions: [revision],
  effective_revision: null, allowed_actions: ["decide_compliance_material"], uses: [], metrics_by_source: [],
};
const policy = {
  ...revision, service_scope: scope, document: "contract", change_summary: "合成修訂",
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
