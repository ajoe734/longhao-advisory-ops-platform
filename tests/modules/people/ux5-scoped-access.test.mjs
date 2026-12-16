// Build apps/admin first. Exercise the shipped App and form, substituting only HTTP.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const maker = { key: "maker", actor_id: id(1), actor_type: "human", group: "合成", label: "申請人",
  roles: ["hr_operator"], authorization: "synthetic-maker" };
const staff = { staff_id: id(2), name: "合成對象", employment: "active", roles: ["analyst"],
  revision: 3, qualification_required: false, review_due_at: null };
const sales = { role: "sales", purpose: "customer_followup", classification: "customer_confidential",
  resource: id(3), max_seconds: 3600, delegable: true };
const delivery = { role: "delivery_operator", purpose: "delivery_check", classification: "internal",
  resource: id(4), max_seconds: 1800, delegable: false };
const policy = { status: "TBD", mode: "synthetic", version: "synthetic-scope-1", pending_company_decisions: [],
  access_rules: [delivery, sales] };
const path = "/staff/" + staff.staff_id;
const evidence = id(5);

async function until(predicate) {
  for (let i = 0; i < 150; i++) {
    if (predicate()) return;
    await delay(10);
  }
  assert.fail(String(predicate));
}

function tab(t, kind) {
  const posts = [];
  const view = { staff, policy, history: [], allowed_changes: [kind], can_review: false, effective_access: [] };
  let window;
  t.after(() => window?.close());
  async function open() {
    const storage = window ? Object.entries(window.sessionStorage) : [];
    window?.dispatchEvent(new window.Event("pagehide"));
    window?.close();
    window = new JSDOM(html, { url: "https://example.invalid/admin/?as=maker#/admin/access",
      runScripts: "outside-only", pretendToBeVisual: true }).window;
    for (const [key, value] of storage) window.sessionStorage.setItem(key, value);
    window.fetch = async (url, init = {}) => {
      if (url === "/health/ready") return Response.json({ modules: [] });
      if (url === "/internal/platform/dev-identities") return Response.json({ tenant_id: id(6), items: [maker] });
      const headers = new Headers(init.headers);
      assert.ok(headers.get("Authorization") === maker.authorization);
      if (init.method === "POST") {
        posts.push({ url, key: headers.get("Idempotency-Key"), version: headers.get("If-Match"), body: init.body });
        throw new TypeError("synthetic response lost");
      }
      if (url === "/api/v1/people/staff") return Response.json({ items: [staff], policy: view.policy });
      assert.equal(url, "/api/v1/people" + path);
      return Response.json(view);
    };
    window.eval(script);
    const doc = window.document;
    await until(() => doc.querySelector(".panel.people-stack"));
    return doc;
  }
  return { open, posts, view };
}

function fill(doc, kind, rule) {
  const form = doc.querySelector(".people-form");
  form.closest("details").open = true;
  const select = form.elements.namedItem("access_rule");
  if (select) {
    select.value = [...select.options].find(option => option.textContent.includes(rule.purpose)).value;
    select.dispatchEvent(new doc.defaultView.Event("change", { bubbles: true }));
  }
  const fields = { reason: "合成限時授權", evidence_id: evidence, effective_at: "2026-12-20T08:00",
    valid_until: "2026-12-20T08:30" };
  if (kind === "delegate") fields.delegator_id = id(7);
  for (const [name, value] of Object.entries(fields)) form.elements.namedItem(name).value = value;
  return form;
}

for (const [kind, rule] of [["grant", delivery], ["delegate", sales]]) {
  test(kind + " sends only the selected policy scope and recovers the original across reload", async t => {
    const { open, posts, view } = tab(t, kind);
    const doc = await open();
    const form = fill(doc, kind, rule);
    await delay(10);
    assert.ok(form.checkValidity());
    form.requestSubmit();
    await until(() => posts.length === 1);
    const [post] = posts;
    const body = JSON.parse(post.body);
    assert.deepEqual(body.details, { role: rule.role, purpose: rule.purpose, classification: rule.classification,
      resource_id: rule.resource, valid_until: "2026-12-20T00:30:00.000Z",
      ...(kind === "delegate" ? { delegator_id: id(7) } : {}) });
    assert.equal(body.policy_version, policy.version);
    assert.equal(body.kind, kind);
    assert.equal(post.url, "/api/v1/people" + path + "/changes");
    assert.equal(post.version, '"3"');
    assert.match(post.key, /^people:/);
    await until(() => doc.body.textContent.includes(post.key));
    const row = { ...body, id: id(8), staff_id: staff.staff_id, maker_id: maker.actor_id, revision: 1,
      state: "requested", proposed_at: body.effective_at, checker_id: null, decided_at: null, decision_reason: null };
    view.staff = { ...staff, revision: 4 };
    view.policy = { ...policy, version: "synthetic-scope-2" };
    for (const wrong of [{ ...row, policy_version: view.policy.version },
      { ...row, details: { ...body.details, resource_id: id(9) } }]) {
      view.history = [wrong];
      const pending = await open();
      await until(() => pending.body.textContent.includes(post.key));
      assert.ok(pending.querySelector("button[type=submit]").disabled);
      const [stored] = Object.values(pending.defaultView.sessionStorage);
      assert.equal(JSON.parse(stored).body, post.body);
    }
    view.history = [row];
    const confirmed = await open();
    await until(() => confirmed.body.textContent.includes("查到相符"));
    assert.equal(confirmed.defaultView.sessionStorage.length, 0);
    assert.equal(posts.length, 1);
  });
}
