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
const checker = { ...maker, key: "checker", actor_id: id(7), label: "覆核人", roles: ["hr_supervisor"],
  authorization: "synthetic-checker" };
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

function tab(t, kind, identity = maker) {
  const posts = [];
  const view = { staff, policy, history: [], allowed_changes: [kind], can_review: false, effective_access: [] };
  let window;
  t.after(() => window?.close());
  async function open() {
    const storage = window ? Object.entries(window.sessionStorage) : [];
    window?.dispatchEvent(new window.Event("pagehide"));
    window?.close();
    window = new JSDOM(html, { url: "https://example.invalid/admin/?as=" + identity.key + "#/admin/access",
      runScripts: "outside-only", pretendToBeVisual: true }).window;
    for (const [key, value] of storage) window.sessionStorage.setItem(key, value);
    window.fetch = async (url, init = {}) => {
      if (url === "/health/ready") return Response.json({ modules: [] });
      if (url === "/internal/platform/dev-identities") return Response.json({ tenant_id: id(6), items: [maker, checker] });
      const headers = new Headers(init.headers);
      assert.ok(headers.get("Authorization") === identity.authorization);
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
  assert.ok(select);
  select.value = [...select.options].find(option => option.textContent.includes(rule.purpose)).value;
  select.dispatchEvent(new doc.defaultView.Event("change", { bubbles: true }));
  const fields = { reason: "合成限時授權", evidence_id: evidence, effective_at: "2026-12-20T08:00",
    valid_until: "2026-12-20T08:30" };
  if (kind === "delegate") fields.delegator_id = id(7);
  const setter = Object.getOwnPropertyDescriptor(doc.defaultView.HTMLInputElement.prototype, "value").set;
  for (const [name, value] of Object.entries(fields)) {
    const input = form.elements.namedItem(name);
    setter.call(input, value);
    input.dispatchEvent(new doc.defaultView.Event("input", { bubbles: true }));
  }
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

test("no policy, unknown role and nondelegable combinations cannot be submitted", async t => {
  const { open, posts, view } = tab(t, "delegate");
  for (const access_rules of [undefined, [], [delivery], [{ ...sales, role: "hr_supervisor" }]]) {
    view.policy = { ...policy, access_rules };
    const doc = await open();
    assert.match(doc.body.textContent, /目前無符合政策的授權範圍/);
    assert.equal(doc.querySelector(".people-form"), null);
  }
  view.policy = policy;
  const doc = await open();
  const choices = doc.querySelector('[name="access_rule"]');
  assert.match(choices.textContent, /customer_followup/);
  assert.doesNotMatch(choices.textContent, /delivery_check/);
  assert.equal(posts.length, 0);
});

test("excess duration is blocked locally, correction uses the displayed limit", async t => {
  const { open, posts } = tab(t, "grant");
  const doc = await open();
  const form = fill(doc, "grant", delivery);
  await until(() => form.textContent.includes("30 分鐘"));
  form.elements.valid_until.value = "2026-12-20T08:31";
  form.requestSubmit();
  await until(() => form.querySelector("[role=alert]"));
  assert.equal(posts.length, 0);
  form.elements.valid_until.value = "2026-12-20T08:30";
  assert.ok(form.checkValidity());
  form.requestSubmit();
  await until(() => posts.length === 1);
  assert.equal(JSON.parse(posts[0].body).details.resource_id, delivery.resource);
});

test("a report version is required unless tenant scope is explicitly selected", async t => {
  const { open, posts, view } = tab(t, "grant");
  const signer = { ...sales, role: "analyst_signer", purpose: "analyst_report",
    classification: "research_confidential", resource: "report_version" };
  view.policy = { ...policy, access_rules: [signer, { ...signer, resource: "tenant" }] };
  const doc = await open();
  const form = fill(doc, "grant", signer);
  await until(() => form.elements.resource_id);
  assert.equal(form.checkValidity(), false);
  form.elements.resource_id.value = id(12);
  form.requestSubmit();
  await until(() => posts.length === 1);
  assert.equal(JSON.parse(posts[0].body).details.resource_id, id(12));
});

test("checker sees exact scope and active status, stale approval is disabled but return remains", async t => {
  const { open, posts, view } = tab(t, "grant", checker);
  const row = { kind: "grant", id: id(8), staff_id: staff.staff_id, maker_id: maker.actor_id, revision: 1,
    state: "requested", proposed_at: "2026-12-19T00:00:00Z", effective_at: "2026-12-20T00:00:00Z",
    policy_version: policy.version, reason: "合成授權", evidence_id: evidence,
    details: { role: sales.role, purpose: sales.purpose, classification: sales.classification,
      resource_id: sales.resource, valid_until: "2026-12-20T00:30:00Z" } };
  view.allowed_changes = [];
  view.can_review = true;
  view.history = [row];
  view.policy = { ...policy, version: "synthetic-scope-2", access_rules: undefined };
  const stale = await open();
  assert.ok(stale.querySelector("button[value=approve]").disabled);
  assert.equal(stale.querySelector("button[value=return]").disabled, false);
  assert.ok(stale.body.textContent.includes(sales.resource));
  assert.ok(stale.body.textContent.includes(sales.purpose));
  view.policy = { ...policy, access_rules: undefined };
  const current = await open();
  const approve = current.querySelector("button[value=approve]");
  approve.closest("details").open = true;
  approve.form.elements.reason.value = "合成覆核";
  approve.click();
  await until(() => posts.length === 1);
  assert.equal(posts[0].url, "/api/v1/people/changes/" + row.id + "/decision");
  assert.equal(posts[0].version, '"1"');
  assert.deepEqual(JSON.parse(posts[0].body), { decision: "approve", reason: "合成覆核" });
  view.staff = { ...staff, revision: 4 };
  view.history = [{ ...row, revision: 2, state: "approved", checker_id: checker.actor_id,
    decided_at: row.effective_at, decision_reason: "合成覆核" }];
  view.effective_access = [row.id];
  const restored = await open();
  await until(() => restored.body.textContent.includes("查到相符"));
  assert.match(restored.body.textContent, /目前生效/);
  view.effective_access = [];
  const expired = await open();
  assert.match(expired.body.textContent, /目前未生效/);
  assert.equal(posts.length, 1);
});

test("a persisted pre-version command can only match its original synthetic v1 history", async t => {
  const { open, posts, view } = tab(t, "grant");
  const signer = { ...sales, role: "analyst_signer", purpose: "analyst_report",
    classification: "research_confidential", resource: "tenant" };
  view.policy = { ...policy, version: "ux4-people-synthetic-v1", access_rules: [signer] };
  const doc = await open();
  fill(doc, "grant", signer).requestSubmit();
  await until(() => posts.length === 1 && doc.body.textContent.includes(posts[0].key));
  const storage = doc.defaultView.sessionStorage;
  const key = storage.key(0);
  const previous = JSON.parse(storage.getItem(key));
  const body = JSON.parse(previous.body);
  assert.equal(body.details.resource_id, null);
  // PR #169 stored this exact binding, before policy_version was a request field.
  delete body.policy_version;
  storage.setItem(key, JSON.stringify({ ...previous, body: JSON.stringify(body) }));
  const row = { ...body, id: id(8), staff_id: staff.staff_id, maker_id: maker.actor_id, revision: 1,
    state: "requested", proposed_at: body.effective_at, checker_id: null, decided_at: null, decision_reason: null };
  view.staff = { ...staff, revision: 4 };
  view.history = [{ ...row, policy_version: "synthetic-scope-2" }];
  const mismatch = await open();
  await until(() => mismatch.body.textContent.includes(posts[0].key));
  view.history = [{ ...row, policy_version: view.policy.version }];
  const matched = await open();
  await until(() => matched.body.textContent.includes("查到相符"));
  assert.equal(matched.defaultView.sessionStorage.length, 0);
  assert.equal(posts.length, 1);
});
