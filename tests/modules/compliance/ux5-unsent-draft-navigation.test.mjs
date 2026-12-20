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
const evidence = (id) => ({ asset_id: "asset-" + id, sha256: String(id).repeat(64), label: "合成附件" });
const revision = {
  revision: 1, revision_sha256: "a".repeat(64), state: "submitted", title: "合成素材",
  created_by: "maker", purpose: "event", audience: "members", channel: "event", source_ref: "event-1",
  content: "合成內文", content_evidence: evidence(0), service_scope: "existing_services", decisions: [],
};
async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

const tenant = "10000000-0000-4000-8000-000000000001";
const revise = "revise_compliance_material";
const decide = "decide_compliance_material";
async function mount(t, action = revise) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const identities = ["operator", "other"].map((key, i) => ({
    key, actor_id: "20000000-0000-4000-8000-00000000000" + i, group: "合成", label: key,
    authorization: "synthetic-" + key, roles: [action === revise ? "marketing" : "compliance_supervisor"],
  }));
  const state = action === revise ? "returned" : "submitted";
  const items = ["A", "B"].map(id => ({ id, title: "素材" + id, latest_revision: 1, state }));
  const rows = Object.fromEntries(items.map(({ id, title }) => [id, {
    id, version: 2, tenant_id: tenant, created_by: "maker", allowed_actions: [action],
    versions: [{ ...revision, state, title }], effective_revision: null, uses: [], metrics_by_source: [],
  }]));
  const reads = [], posts = [], uploads = [], prompts = [];
  const model = { rows, reads, posts, uploads, prompts, leave: true };
  window.confirm = message => { prompts.push(message); return model.leave; };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (url === "/internal/platform/world/assets") {
      uploads.push(JSON.parse(init.body));
      return Response.json(evidence(1), { status: 201 });
    }
    if (init.method === "POST") {
      posts.push(JSON.parse(init.body));
      return new Response(null, { status: 503 });
    }
    const actor = identities.find(row => row.authorization === init.headers.get("Authorization"));
    const route = url.replace("/api/v1/compliance/materials", "");
    reads.push([actor.key, route]);
    const result = route ? rows[route.slice(1)] : { items, next_cursor: null };
    if (typeof result === "number") return new Response(null, { status: result });
    return Response.json(result, { headers: { "X-Actor-Id": actor.actor_id, "X-Tenant-Id": tenant } });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = id => [...window.document.querySelectorAll("button")].find(b => b.textContent.startsWith("素材" + id + " ·"));
  const field = name => find('.compliance-form [name="' + name + '"]');
  function edit(name, value) {
    const input = field(name);
    input.value = value;
    input.dispatchEvent(new window.Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  }
  async function open(id) {
    await until(() => button(id));
    button(id).click();
    await until(() => [...window.document.querySelectorAll("h3")].some(h => h.textContent === "素材" + id));
    find("details:has(form) summary")?.click();
  }
  await open("A");
  return Object.assign(model, { open, field, edit, find, button, window });
}

test("補正 A → B → A 保留同版文字，兩筆互不覆蓋", async t => {
  const ui = await mount(t);
  ui.edit("content", "  A 草稿\n");
  await ui.open("B");
  assert.equal(ui.field("content").value, revision.content);
  ui.edit("content", "B 草稿");
  await ui.open("A");
  assert.equal(ui.field("content").value, "  A 草稿\n");
  await ui.open("B");
  assert.equal(ui.field("content").value, "B 草稿");
  assert.equal(ui.prompts.length, 3);
  assert.deepEqual(ui.reads, ["", "/A", "/B", "/A", "/B"].map(route => ["operator", route]));
  assert.deepEqual([ui.posts, ui.uploads], [[], []]);
});
