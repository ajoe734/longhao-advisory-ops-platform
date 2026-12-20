// Run after building apps/admin. Exercise the shipped App and replace only HTTP.
// jsdom does not expose Web Crypto's digest or TextEncoder. Use Node's implementations.
import assert from "node:assert/strict";
import { createHash, webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const base = "/api/v1/compliance";
const lookup = base + "/command-receipts:lookup";
const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const actor = id(1), tenant = id(2), maker = id(3), materialId = id(4);
const path = "/materials/" + materialId;
const at = "2026-12-01T10:00:00Z";
const asset = n => ({ asset_id: id(n), label: "合成附件", sha256: createHash("sha256").update(String(n)).digest("hex") });
const draft = {
  revision: 1, revision_sha256: "a".repeat(64), state: "draft", title: "合成素材",
  created_by: actor, created_at: at, purpose: "event", audience: "members", channel: "event",
  source_ref: "event-1", content: "合成內文", content_evidence: asset(7), service_scope: "existing_services",
  decisions: [], submitted_at: null, effective_at: null,
};
function material(row, version, action) {
  return { id: materialId, tenant_id: tenant, created_by: row.created_by, created_at: at, updated_at: at,
    version, versions: [row], effective_revision: row.state === "approved" ? 1 : null,
    allowed_actions: action ? [action] : [], uses: [], metrics_by_source: [] };
}
const submit = { operation: "submit_compliance_material", label: "送審 v1", route: path + "/submissions",
  view: material(draft, 1, "submit_compliance_material"), role: "marketing", uploads: 0,
  saved: () => material({ ...draft, state: "submitted", submitted_at: at }, 2) };

async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, scenario = submit) {
  const { window } = new JSDOM(html, { url: "https://example.invalid/admin/?as=operator#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => window.close());
  window.TextEncoder = TextEncoder;
  Object.defineProperty(window.crypto, "subtle", { value: webcrypto.subtle });
  const user = { key: "operator", actor_id: actor, actor_type: "human", group: "合成", label: "合成人員",
    roles: [scenario.role], authorization: "synthetic-operator" };
  const other = { ...user, key: "other", actor_id: id(5), authorization: "synthetic-other" };
  const posts = [], uploads = [], reads = [], queries = [];
  const model = { current: scenario.view, lookup: () => Response.json({ kind: "unknown" }),
    headers: { "X-Actor-Id": actor, "X-Tenant-Id": tenant } };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ tenant_id: tenant, items: [user, other] });
    if (init.headers.get("Authorization") !== user.authorization) return new Response(null, { status: 403 });
    if (url === "/internal/platform/world/assets") {
      uploads.push(JSON.parse(init.body));
      return Response.json(asset(10 + uploads.length), { status: 201 });
    }
    if (url === lookup) {
      queries.push({ method: init.method, body: JSON.parse(init.body), cache: init.cache,
        key: init.headers.get("Idempotency-Key"), version: init.headers.get("If-Match") });
      return model.lookup();
    }
    if (init.method === "POST") {
      posts.push({ url, body: JSON.parse(init.body), version: init.headers.get("If-Match"),
        key: init.headers.get("Idempotency-Key") });
      throw new TypeError("response lost");
    }
    reads.push(url);
    if (url === base + "/materials") return Response.json({ items: [
      { id: materialId, title: draft.title, latest_revision: 1, state: "draft" },
    ], next_cursor: null }, { headers: model.headers });
    if (typeof model.current === "function") return model.current();
    return Response.json(model.current, { headers: model.headers });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const text = () => find(".compliance-workspace").textContent;
  const button = label => [...window.document.querySelectorAll("button")].find(b =>
    typeof label === "string" ? b.textContent === label : label.test(b.textContent));
  const click = async label => {
    await until(() => button(label));
    button(label).click();
  };
  await click(scenario.policy ? "制度版本" : scenario.create ? "新增素材" : /^合成素材/);
  await until(() => button(scenario.label));
  for (const details of window.document.querySelectorAll("details:has(form)")) details.open = true;
  const form = button(scenario.label).form;
  for (const [name, value] of Object.entries(scenario.fields ?? {})) form.elements.namedItem(name).value = value;
  button(scenario.label).click();
  await until(() => button("查詢原筆"));
  assert.equal(posts.length, 1);
  assert.equal(uploads.length, scenario.uploads);
  assert.ok(find('[data-state="unknown"]').textContent.includes(posts[0].key));
  return { window, model, posts, uploads, reads, queries, button, find, text, click };
}

test("SUBMIT identical newer aggregate cannot confirm the original key", async t => {
  const { model, posts, reads, queries, button, click, text } = await mount(t);
  model.current = submit.saved();
  const before = reads.length;
  await click("重新載入");
  await until(() => reads.length > before && text().includes(at) && !text().includes("載入中"));
  assert.ok(text().includes(posts[0].key), "GET must leave the original command unknown");
  assert.ok(button("查詢原筆"));
  assert.equal(queries.length, 0);
  assert.equal(posts.length, 1);
});
