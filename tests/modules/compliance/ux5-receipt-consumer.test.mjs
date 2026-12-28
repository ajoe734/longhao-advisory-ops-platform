// Run after building apps/admin. Exercise the shipped App and replace only HTTP.
// jsdom does not expose Web Crypto's digest or TextEncoder. Use Node's implementations.
import assert from "node:assert/strict";
import { createHash, webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { assessment, assessmentFields } from "./ux5-policy-fixture.mjs";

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
const asset = (n, content = String(n)) => ({ asset_id: id(n), label: "合成附件", sha256: createHash("sha256").update(content).digest("hex") });
// Fixed revision hashes from service.py::_digest on the _revise / _propose inputs.
const draft = {
  revision: 1, revision_sha256: "05b928a0953fb80e5913361726af2c8023da58e1de8fb2b3d045e9c977c0a42c", state: "draft", title: "合成素材",
  created_by: actor, created_at: at, purpose: "event", audience: "members", channel: "event",
  source_ref: "event-1", content: "合成內文", content_evidence: asset(7, "合成內文"), service_scope: "existing_services",
  decisions: [], submitted_at: null, effective_at: null,
  valid_from: "2025-12-31T16:00:00.000Z", valid_until: "2099-12-30T16:00:00.000Z",
};
function material(row, version, action) {
  return { id: materialId, tenant_id: tenant, created_by: row.created_by, created_at: at, updated_at: at,
    version, versions: [row], effective_revision: row.state === "approved" ? 1 : null,
    approval_period: row.state === "approved" ? "in_period" : null,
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
  if (scenario.create) window.crypto.randomUUID = () => id(99);
  window.TextEncoder = TextEncoder;
  Object.defineProperty(window.crypto, "subtle", { value: webcrypto.subtle });
  const user = { key: "operator", actor_id: actor, actor_type: "human", group: "合成", label: "合成人員",
    roles: [scenario.role], authorization: "synthetic-operator" };
  const other = { ...user, key: "other", actor_id: id(5), authorization: "synthetic-other" };
  const posts = [], uploads = [], reads = [], queries = [];
  const model = { current: scenario.view, lookup: () => Response.json({ kind: "unknown" }),
    headers: scenario.headers ?? { "X-Actor-Id": actor, "X-Tenant-Id": tenant } };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ tenant_id: tenant, items: [user, other] });
    if (init.headers.get("Authorization") !== user.authorization) return new Response(null, { status: 403 });
    if (url === "/internal/platform/world/assets") {
      uploads.push(JSON.parse(init.body));
      const content = scenario.fields?.content ? uploads.at(-1).content : undefined;
      return Response.json(asset(10 + uploads.length, content), { status: 201 });
    }
    if (url === lookup) {
      queries.push({ method: init.method, body: JSON.parse(init.body), cache: init.cache,
        claims: init.headers.has("X-Actor-Id") || init.headers.has("X-Tenant-Id"),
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
      { id: scenario.listId ?? materialId, title: draft.title, latest_revision: 1, state: "draft" },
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

// Fixed CREATE vector from uuid.uuid5(http._MATERIAL_NAMESPACE, tenant:actor:uc18:<id(99)>).
const created = "a7a4fefe-9751-5701-a38a-1e44a1abc9d8";
const fields = { title: "送出原稿", source_ref: "event-2", content: "合成版本二" };
const savedDraft = { ...draft, ...fields, content_evidence: asset(11, fields.content),
  revision_sha256: "c8fb9bdd9c76be1cb1078fc79b88779de759b90f82f5f3106d19be7d4209a731" };
const decision = { decision: "approve", reason: "原始理由", evidence: "合成覆核附件" };
const record = { decision: "approve", reason: decision.reason, evidence: asset(11), actor_id: actor, at };
const submitted = { ...draft, state: "submitted", created_by: maker, submitted_at: at };
const approved = { ...submitted, state: "approved", decisions: [record], effective_at: at };
const scope = "model_signal_subscription";
const selector = { service_scope: scope, document: "contract" };
const version = { ...selector, ...assessment, change_summary: "原制度", applicability: "適用範圍", system_impact: "影響",
  filing_note: "送件", revision: 1, revision_sha256: "7bc895c3ea8e1eed01afea711d48d672611f40a7083fa2a11add04fd4c194fea",
  created_at: at, created_by: maker, effective_at: null,
  state: "submitted", document_evidence: asset(6), training_evidence: asset(7), filing_receipt: null, decision: null };
function board(v, row, actions = []) {
  return { version: v, allowed_actions: actions, owned_documents: ["contract"],
    lines: [{ ...selector, company_status: "TBD", responsible_role: "compliance_reviewer", baseline_source: "基準",
      gap: "待核", versions: row ? [row] : [] }],
    service_gates: { items: [{ service_scope: scope, company_status: "TBD",
      customer_display_allowed: false, service_activation_allowed: false }] } };
}
const create = { operation: "create_compliance_material", role: "marketing", route: "/materials", create: true,
  label: "建立素材草稿", fields: { ...fields, purpose: draft.purpose, audience: draft.audience, channel: draft.channel,
    valid_from: "2026-01-01T00:00", valid_until: "2099-12-31T00:00" },
  uploads: 1, saved: () => ({ ...material(savedDraft, 1), id: created }) };
const revise = { operation: "revise_compliance_material", role: "marketing", route: path + "/versions",
  label: "建立補正版", fields, uploads: 1, view: material(draft, 1, "revise_compliance_material"),
  saved: () => ({ ...material(draft, 2), versions: [{ ...draft, state: "superseded" },
    { ...savedDraft, revision: 2, revision_sha256: "827e4deb37484be8d67f079b8255747bfaa5b0a9efcc85bac2ae31bc9e80504d" }] }) };
const decide = { operation: "decide_compliance_material", role: "compliance_reviewer", route: path + "/decisions",
  label: "提交覆核決定", fields: decision, uploads: 1, view: material(submitted, 2, "decide_compliance_material"),
  saved: () => material(approved, 3) };
const priorApproval = { ...approved, decisions: [{ ...record, actor_id: id(16), evidence: asset(8) }] };
const withdraw = { ...decide, role: "compliance_supervisor", label: "撤回核准版",
  fields: { reason: decision.reason, evidence: decision.evidence },
  view: material(priorApproval, 3, "withdraw_compliance_material"),
  saved: () => material({ ...priorApproval, state: "withdrawn",
    decisions: [...priorApproval.decisions, { ...record, decision: "withdraw" }] }, 4) };
const use = { operation: "record_compliance_material_use", role: "marketing", route: path + "/uses",
  label: "記錄 v1 合成使用", uploads: 1, view: material(priorApproval, 3, "record_compliance_material_use"),
  fields: { placement: "活動-01", cost: "675", opportunities: "7", conversions: "3", evidence: "使用紀錄" },
  saved: () => ({ ...material(priorApproval, 4), uses: [{ id: "d60b1bcf-6f19-5f5c-b187-fcca617b1afc",
    revision: 1, revision_sha256: draft.revision_sha256, source_ref: draft.source_ref, purpose: draft.purpose,
    audience: draft.audience, channel: draft.channel, used_at: at, mode: "synthetic", actor_id: actor,
    evidence: asset(11), approval_evidence: asset(8), policy_versions: [], placement_ref: "活動-01",
    cost_twd_cents: 675, opportunities: 7, conversions: 3 }] }) };
const propose = { operation: "propose_compliance_policy", role: "compliance_reviewer", policy: true,
  route: "/policies/versions", label: "建立制度版本並送審", uploads: 3, view: board(1, null, ["propose_compliance_policy"]),
  fields: { ...assessmentFields, summary: version.change_summary, applicability: version.applicability, impact: version.system_impact,
    filing_note: version.filing_note, document: "合成文件", training: "訓練", filing: "回執" },
  saved: () => board(2, { ...version, created_by: actor, document_evidence: asset(11),
    revision_sha256: "b03bc1177e5c2fe9014fbf261bdc61f2edd113decb8b66805f12d105a0104a1d",
    training_evidence: asset(12), filing_receipt: asset(13) }) };
const policyDecide = { operation: "decide_compliance_policy", role: "compliance_supervisor", policy: true,
  route: "/policies/decisions", label: "提交制度覆核", uploads: 1, view: board(2, version, ["decide_compliance_policy"]),
  fields: decision, saved: () => board(3, { ...version, state: "approved", effective_at: at, decision: record }) };

// _propose appends a version. Later decisions can change its state, never its frozen fields.
function laterPolicyBoard(scenario, actions = []) {
  const original = scenario.saved().lines[0].versions[0];
  const returned = { ...record, actor_id: id(16), decision: "return", reason: "請補過渡方案" };
  const current = board(7, scenario === propose ? { ...original, state: "returned", decision: returned } : original, actions);
  current.lines[0].versions.push({ ...version, revision: 2, change_summary: "目前制度",
    revision_sha256: "e73bdc49a254bb9c04d880966cdb78662be383c3a1c91e7bfbe482c6b2e02d79",
    state: "returned", decision: returned });
  return current;
}

function laterMaterial(saved) {
  const current = structuredClone(saved);
  const last = current.versions.at(-1);
  if (last.state === "draft") last.state = "superseded";
  if (last.state === "submitted") {
    last.state = "returned";
    last.decisions.push({ ...record, actor_id: id(16), decision: "return" });
  }
  current.versions.push({ ...draft, title: "目前素材", revision: last.revision + 1, created_by: current.created_by,
    revision_sha256: last.revision === 1 ? "34f4b225a1cbbfa99d03ac01528be866bb38fd11567221f42305219c428db859"
      : "726a0cc6e9af7e7e3e1567728bf559f37f60b889380a56c583eca52c982fe5f5" });
  return { ...current, version: 8 };
}

// Build the proposed HTTP response from the captured business POST only.
// No information from the lookup request participates in this fixture.
function accepted(scenario, post) {
  const { operation, policy, create } = scenario;
  const aggregate_id = create ? created : policy ? tenant : materialId;
  const expected_version = create ? 0 : JSON.parse(post.version) - Number(!!policy);
  const command = { name: "m14." + operation, aggregate_type: policy ? "compliance_policy" : "compliance_material",
    aggregate_id, expected_version, payload: post.body };
  // Include nested source and impact keys in the canonical command.
  const keys = new Set();
  JSON.stringify(command, (name, value) => { keys.add(name); return value; });
  const json = JSON.stringify(command, [...keys].sort());
  const { payload, ...metadata } = command;
  return { kind: "accepted", command: { ...metadata, operation, idempotency_key: post.key, actor_id: actor,
    tenant_id: tenant, fingerprint_basis: "canonical_command_json",
    command_fingerprint: createHash("sha256").update(json).digest("hex") },
    receipt: { aggregate_id, aggregate_version: expected_version + 1, replayed: true, event_ids: [id(90)] },
    result: scenario.saved() };
}

for (const scenario of [create, revise, submit, decide, withdraw, use, propose, policyDecide]) {
  test(scenario.label + " checks the original key, payload and version before a separate current GET", async t => {
    const { model, posts, uploads, reads, queries, button, find, text, click, window } = await mount(t, scenario);
    const post = posts[0];
    assert.equal(post.url, base + scenario.route);
    assert.equal(post.version, scenario.create ? null : JSON.stringify(String(scenario.view.version)));
    assert.match(post.key, /^uc18:/);
    const proof = accepted(scenario, post);
    const form = button(scenario.label).form;
    const edit = form.querySelector("textarea,input");
    if (edit) edit.value = "事後修改";
    form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    const before = reads.length;
    const response = Promise.withResolvers();
    model.lookup = () => response.promise;
    await click("查詢原筆");
    await until(() => queries.length === 1);
    assert.equal(reads.length, before);
    assert.deepEqual(queries[0], { method: "POST", cache: "no-store", key: null, version: null, claims: false,
      body: { operation: scenario.operation, idempotency_key: post.key, aggregate_id: proof.command.aggregate_id,
        expected_version: scenario.create ? 0 : scenario.view.version - Number(!!scenario.policy), payload: post.body } });
    assert.equal(window.sessionStorage.length, 0);
    assert.deepEqual(Object.keys(window.localStorage), ["longhao.admin.identity"]);
    assert.doesNotMatch(text(), /synthetic-operator|原命令已確認/);
    const current = Promise.withResolvers();
    model.current = () => current.promise;
    response.resolve(Response.json(proof));
    await until(() => reads.length > before || button("查詢原筆"));
    assert.equal(reads[before], base + (scenario.policy ? "/policies" : "/materials/" + proof.command.aggregate_id));
    assert.ok(!find(".compliance-form fieldset:enabled"));
    assert.doesNotMatch(text(), /原始理由|合成版本二|原制度|原命令已確認/);
    const latest = scenario.policy ? laterPolicyBoard(scenario) : laterMaterial(proof.result);
    model.current = latest;
    current.resolve(Response.json(latest, { headers: model.headers }));
    await until(() => text().includes("原命令已確認提交") && text().includes(scenario.policy ? "目前制度" : "目前素材"));
    assert.ok(!find('[data-state="unknown"]'));
    assert.ok(!button(scenario.label));
    assert.equal(posts.length, 1);
    assert.equal(uploads.length, scenario.uploads);
    assert.equal(queries.length, 1);
  });
}

async function stillUnknown(ui, respond) {
  const { queries, posts, reads, model, find, text, click } = ui;
  const n = queries.length, before = reads.length;
  model.lookup = respond;
  await click("查詢原筆");
  await until(() => queries.length > n && !find('[data-state="loading"]'));
  assert.equal(queries.length, n + 1);
  assert.deepEqual(queries[n], queries[0]);
  assert.ok(find('[data-state="unknown"]')?.textContent.includes(posts[0].key));
  assert.doesNotMatch(text(), /原命令已確認|已查到相符|回傳機密|synthetic-operator/);
  assert.equal(reads.length, before, "no fallback to a matching object");
  assert.equal(posts.length, 1);
}

for (const scenario of [propose, policyDecide]) {
  for (const [name, corrupt] of [
    ["missing revision", line => { line.versions = []; }],
    ["other scope", line => { line.service_scope = "dedicated_member_portfolio"; }],
    ["other document", line => { line.document = "disclosure"; }],
    ["duplicate document", (line, view) => { view.lines.push({ ...line, versions: [] }); }],
    ["duplicate revision", line => { line.versions.push(line.versions[0]); }],
    ["wrong revision", line => { line.versions[0].revision++; }],
    ["wrong digest", line => { line.versions[0].revision_sha256 = "f".repeat(64); }],
    ["different proposer", line => { line.versions[0].created_by = id(42); }],
    ["changed filing evidence", line => { line.versions[0].filing_receipt = asset(42); }],
  ]) {
    test("current policy target " + scenario.label + " rejects " + name, async t => {
      const ui = await mount(t, scenario);
      const proof = accepted(scenario, ui.posts[0]);
      ui.model.lookup = () => Response.json(proof);
      const view = structuredClone(proof.result);
      view.allowed_actions = [scenario.operation];
      view.service_gates.items[0].service_activation_allowed = true;
      corrupt(view.lines[0], view);
      ui.model.current = view;
      const before = ui.reads.length;
      await ui.click("查詢原筆");
      await until(() => ui.queries.length && !ui.find('[data-state="loading"]'));
      assert.deepEqual(ui.reads.slice(before), [base + "/policies"]);
      assert.ok(ui.find('[data-state="unknown"]')?.textContent.includes(ui.posts[0].key));
      assert.doesNotMatch(ui.text(), /原命令已確認|已允許/);
      assert.ok(!ui.find(".compliance-form fieldset:enabled"));
      ui.model.current = laterPolicyBoard(scenario, scenario === propose ? [propose.operation] : []);
      await ui.click("查詢原筆");
      await until(() => ui.text().includes("原命令已確認提交"));
      assert.deepEqual(ui.queries[1], ui.queries[0]);
      assert.match(ui.text(), /目前制度/);
      assert.doesNotMatch(ui.text(), /已允許/);
      assert.equal(!!ui.button(propose.label)?.matches(":enabled"), scenario === propose);
      assert.ok(!ui.button(policyDecide.label));
      assert.equal(ui.posts.length, 1);
      assert.equal(ui.uploads.length, scenario.uploads);
    });
  }
}

for (const scenario of [submit, decide, withdraw, use]) {
  for (const patch of [{ asset_id: id(42) }, { label: "替換過的附件名稱" }]) {
    test("frozen material attachment " + scenario.label + " rejects changed " + Object.keys(patch)[0], async t => {
      const ui = await mount(t, scenario);
      const proof = accepted(scenario, ui.posts[0]);
      const changed = structuredClone(proof);
      Object.assign(changed.result.versions[0].content_evidence, patch);
      ui.model.current = scenario.saved();
      await stillUnknown(ui, () => Response.json(changed));
      assert.ok(!ui.find(".compliance-form fieldset:enabled"));
      ui.model.lookup = () => Response.json(proof);
      await ui.click("查詢原筆");
      await until(() => ui.text().includes("原命令已確認提交"));
      assert.deepEqual(ui.queries[1], ui.queries[0]);
      assert.equal(ui.posts.length, 1);
      assert.equal(ui.uploads.length, scenario.uploads);
    });
  }
}

for (const [scenario, name, corrupt] of [
  [submit, "creation time", row => { row.created_at = "2026-11-01T10:00:00Z"; }],
  [withdraw, "original approval label", row => { row.decisions[0].evidence.label = "替換過的附件名稱"; }],
  [use, "matching copies of a different approval", (row, view) => {
    row.decisions[0].evidence.asset_id = view.uses[0].approval_evidence.asset_id = id(42);
  }],
]) {
  test("original material evidence rejects changed " + name + " before any current read", async t => {
    const ui = await mount(t, scenario);
    const proof = structuredClone(accepted(scenario, ui.posts[0]));
    corrupt(proof.result.versions[0], proof.result);
    ui.model.current = scenario.saved();
    await stillUnknown(ui, () => Response.json(proof));
    assert.equal(ui.uploads.length, scenario.uploads);
  });
}

async function rejectCurrentAndRetry(t, scenario, corrupt) {
  const ui = await mount(t, scenario);
  const proof = accepted(scenario, ui.posts[0]);
  const view = structuredClone(proof.result);
  view.allowed_actions = scenario.view?.allowed_actions ?? [submit.operation];
  corrupt(view);
  ui.model.lookup = () => Response.json(proof);
  ui.model.current = view;
  const before = ui.reads.length;
  await ui.click("查詢原筆");
  await until(() => ui.queries.length && !ui.find('[data-state="loading"]'));
  assert.ok(ui.find('[data-state="unknown"]')?.textContent.includes(ui.posts[0].key));
  assert.equal(ui.reads.length, before + 1);
  assert.ok(!ui.find(".compliance-form fieldset:enabled"));
  assert.doesNotMatch(ui.text(), /原命令已確認/);
  ui.model.current = proof.result;
  await ui.click("查詢原筆");
  await until(() => ui.text().includes("原命令已確認提交"));
  assert.ok(!ui.text().includes(ui.posts[0].key));
  assert.equal(ui.queries.length, 2);
  assert.deepEqual(ui.queries[1], ui.queries[0]);
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.uploads.length, scenario.uploads);
}

for (const [scenario, name, corrupt] of [
  [create, "draft attachment", view => { view.versions[0].content_evidence.label = "其他檔案"; }],
  [revise, "appended revision", view => { view.versions.pop(); }],
  [submit, "submitted attachment", view => { view.versions[0].content_evidence.asset_id = id(42); }],
  [submit, "submission time", view => { view.versions[0].submitted_at = null; }],
  [decide, "approval", view => { view.versions[0].decisions = []; }],
  [withdraw, "withdrawal", view => Object.assign(view, { ...withdraw.view, version: view.version })],
  [use, "use receipt", view => { view.uses = []; }],
  [use, "unique use ID", view => { view.uses.push(view.uses[0]); }],
  [policyDecide, "policy approval", view => { view.lines[0].versions[0].decision = null; }],
]) {
  test("current GET missing accepted " + name + " keeps the original key locked",
    t => rejectCurrentAndRetry(t, scenario, corrupt));
}

const laterReturn = { ...record, actor_id: id(16), decision: "return" };
const laterApproval = { ...record, actor_id: id(17), evidence: asset(17) };
const laterWithdrawal = { ...record, actor_id: id(18), decision: "withdraw", evidence: asset(18) };

for (const [scenario, name, corrupt] of [
  [create, "draft with submission time", view => { view.versions[0].submitted_at = at; }],
  [submit, "submission with a return decision", view => { view.versions[0].decisions.push(laterReturn); }],
  [propose, "proposal with an effective time", view => { view.lines[0].versions[0].effective_at = at; }],
]) {
  test("historical lifecycle rejects " + name + " before any GET", async t => {
    const ui = await mount(t, scenario);
    const proof = structuredClone(accepted(scenario, ui.posts[0]));
    corrupt(proof.result);
    ui.model.current = scenario.saved();
    await stillUnknown(ui, () => Response.json(proof));
    assert.equal(ui.uploads.length, scenario.uploads);
  });
}

for (const [scenario, name, corrupt] of [
  [policyDecide, "approved policy back to submitted", view => { view.lines[0].versions[0].state = "submitted"; }],
  [propose, "policy return without a decision", view => { view.lines[0].versions[0].state = "returned"; }],
  [submit, "submission back to draft", view => { view.versions[0].state = "draft"; }],
  [decide, "approval back to submitted", view => {
    view.versions[0].state = "submitted";
    view.effective_revision = null;
  }],
  [withdraw, "withdrawal back to approved", view => {
    view.versions[0].state = "approved";
    view.effective_revision = 1;
  }],
  [create, "submission at the same version", view => {
    Object.assign(view.versions[0], { state: "submitted", submitted_at: at });
  }],
  [revise, "replacement without a successor", view => { view.versions[1].state = "superseded"; }],
  [propose, "complete return at the same version", view => {
    Object.assign(view.lines[0].versions[0], { state: "returned", decision: laterReturn });
  }],
  [decide, "complete withdrawal at the same version", view => {
    view.versions[0].state = "withdrawn";
    view.versions[0].decisions.push(laterWithdrawal);
    view.effective_revision = null;
  }],
  [use, "missing active approval pointer", view => { view.effective_revision = null; }],
  [withdraw, "pointer to a withdrawn revision", view => { view.effective_revision = 1; }],
  [submit, "later approval without evidence", view => {
    view.version++;
    Object.assign(view.versions[0], { state: "approved", effective_at: at });
    view.effective_revision = 1;
  }],
  [submit, "later self-approval", view => {
    view.version++;
    Object.assign(view.versions[0], { state: "approved", effective_at: at, decisions: [record] });
    view.effective_revision = 1;
  }],
  [decide, "later withdrawal still marked active", view => {
    view.version++;
    view.versions[0].decisions.push(laterWithdrawal);
  }],
  [propose, "later approval with mismatched effective time", view => {
    view.version++;
    Object.assign(view.lines[0].versions[0], { state: "approved", decision: laterApproval, effective_at: null });
  }],
  [policyDecide, "later supersession without another approval", view => {
    Object.assign(view, laterPolicyBoard(policyDecide));
    view.lines[0].versions[0].state = "superseded";
  }],
]) {
  test("current lifecycle rejects " + name, t => rejectCurrentAndRetry(t, scenario, corrupt));
}

for (const [scenario, name, advance] of [
  [submit, "approval with use granted by the authorized GET", view => {
    Object.assign(view.versions[0], { state: "approved", effective_at: at, decisions: [laterApproval] });
    view.effective_revision = 1;
    view.approval_period = "in_period";
    view.allowed_actions = [use.operation];
  }],
  [use, "withdrawal retains historical use", view => {
    view.versions[0].state = "withdrawn";
    view.versions[0].decisions.push(laterWithdrawal);
    view.effective_revision = null;
  }],
  [decide, "a new approved material supersedes the original", view => {
    Object.assign(view, laterMaterial(view));
    view.versions[0].state = "superseded";
    Object.assign(view.versions[1], { state: "approved", submitted_at: at, effective_at: at, decisions: [laterApproval] });
    view.effective_revision = 2;
  }],
  [decide, "withdrawal of a replacement without reactivating the old approval", view => {
    Object.assign(view, laterMaterial(view));
    view.versions[0].state = "superseded";
    Object.assign(view.versions[1], { state: "withdrawn", submitted_at: at, effective_at: at,
      decisions: [laterApproval, laterWithdrawal] });
    view.effective_revision = null;
  }],
  [propose, "independent approval of a proposal", view => {
    Object.assign(view.lines[0].versions[0], { state: "approved", decision: laterApproval, effective_at: at });
  }],
  [policyDecide, "a new approved policy supersedes the original", view => {
    Object.assign(view, laterPolicyBoard(policyDecide));
    const rows = view.lines[0].versions;
    rows[0].state = "superseded";
    Object.assign(rows[1], { state: "approved", decision: laterApproval, effective_at: at });
  }],
]) {
  test("later lifecycle accepts " + name, async t => {
    const ui = await mount(t, scenario);
    const proof = accepted(scenario, ui.posts[0]);
    const view = structuredClone(proof.result);
    view.version++;
    advance(view);
    ui.model.lookup = () => Response.json(proof);
    ui.model.current = view;
    await ui.click("查詢原筆");
    await until(() => ui.text().includes("原命令已確認提交"));
    assert.equal(!!ui.button(use.label)?.matches(":enabled"), scenario === submit);
    assert.ok(!ui.text().includes(ui.posts[0].key));
    assert.equal(ui.posts.length, 1);
    assert.equal(ui.uploads.length, scenario.uploads);
  });
}

test("material ownership requires tenant_id on the current CREATE result",
  t => rejectCurrentAndRetry(t, create, view => { delete view.tenant_id; }));

test("material ownership denies a cross-tenant CREATE read and clears the original key", async t => {
  const ui = await mount(t, create);
  const proof = accepted(create, ui.posts[0]);
  ui.model.lookup = () => Response.json(proof);
  ui.model.current = { ...proof.result, tenant_id: id(52) };
  await ui.click("查詢原筆");
  await until(() => ui.find('[data-state="denied"]'));
  assert.doesNotMatch(ui.text(), /原命令已確認|送出原稿|合成版本二|uc18:/);
  await ui.click("重新載入");
  await ui.click("新增素材");
  await until(() => ui.button(create.label)?.matches(":enabled"));
  assert.ok(!ui.button("查詢原筆"));
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.uploads.length, 1);
  assert.equal(ui.queries.length, 1);
});

test("receipt UTC timestamps reject invalid calendar dates before any current read", async t => {
  const ui = await mount(t, submit);
  const proof = structuredClone(accepted(submit, ui.posts[0]));
  ui.model.current = submit.saved();
  for (const invalid of ["2026-02-30T10:00:00Z", "2026-02-29T10:00:00.012345Z", "2026-12-01T24:00:00Z",
    "0000-12-01T10:00:00Z", "2026-12-01T10:00:00.123Z", "2026-12-01T10:00:00.000000Z"]) {
    proof.result.updated_at = proof.result.versions[0].submitted_at = invalid;
    await stillUnknown(ui, () => Response.json(proof));
  }
  assert.equal(ui.uploads.length, 0);
});

test("receipt UTC timestamps also protect policy decisions with matching effective times", async t => {
  const ui = await mount(t, policyDecide);
  const proof = structuredClone(accepted(policyDecide, ui.posts[0]));
  const row = proof.result.lines[0].versions[0];
  row.effective_at = row.decision.at = "2026-04-31T10:00:00.123456Z";
  ui.model.current = policyDecide.saved();
  await stillUnknown(ui, () => Response.json(proof));
  assert.equal(ui.uploads.length, 1);
});

for (const time of [at, "2028-02-29T10:00:00.000001Z", "2028-02-29T10:00:00.123456Z"]) {
  test("receipt UTC timestamps accept service output " + time, async t => {
    const ui = await mount(t, submit);
    const proof = accepted(submit, ui.posts[0]);
    proof.result.updated_at = proof.result.versions[0].submitted_at = time;
    ui.model.lookup = () => Response.json(proof);
    ui.model.current = proof.result;
    await ui.click("查詢原筆");
    await until(() => ui.text().includes("原命令已確認提交"));
    assert.ok(ui.text().includes(time));
    assert.equal(ui.posts.length, 1);
  });
}

test("unknown, missing endpoint, malformed HTTP and lost lookup keep the same request locked", async t => {
  const ui = await mount(t, decide);
  const proof = accepted(decide, ui.posts[0]);
  ui.model.current = proof.result;
  for (const respond of [
    () => Response.json({ kind: "unknown" }),
    ...[202, 404, 405, 409, 412, 422, 500, 501, 503].map(status => () => Response.json(proof, { status })),
    () => new Response("回傳機密"),
    () => { throw new TypeError("回傳機密"); },
  ]) await stillUnknown(ui, respond);
  await ui.click("制度版本");
  await until(() => !ui.find('[data-state="unknown"]'));
  await ui.click("廣告與活動素材");
  await ui.click(/^合成素材/);
  await until(() => ui.button("查詢原筆"));
  assert.ok(ui.text().includes(ui.posts[0].key));
  ui.model.lookup = () => Response.json(proof);
  await ui.click("查詢原筆");
  await until(() => ui.text().includes("原命令已確認提交"));
  assert.deepEqual(ui.queries.at(-1), ui.queries[0]);
  assert.equal(ui.uploads.length, 1);
  assert.equal(ui.posts.length, 1);
});

test("an accepted label cannot substitute for the exact command, original payload, event or result", async t => {
  const ui = await mount(t, decide);
  const post = ui.posts[0];
  const proof = accepted(decide, post);
  ui.model.current = proof.result;
  const changed = accepted(decide, { ...post, body: { ...post.body, reason: "異文" } });
  for (const patch of [
    { name: "m14.other" }, { operation: submit.operation }, { aggregate_id: id(33) },
    { aggregate_type: "compliance_policy" }, { expected_version: 3 }, { idempotency_key: post.key + "-other" },
    { tenant_id: id(34) }, { actor_id: id(35) }, { fingerprint_basis: "raw_body" },
    { command_fingerprint: changed.command.command_fingerprint }, { command_fingerprint: undefined },
  ]) await stillUnknown(ui, () => Response.json({ ...proof, command: { ...proof.command, ...patch } }));
  for (const patch of [
    { aggregate_id: id(36) }, { aggregate_version: 4 }, { replayed: false }, { event_ids: undefined },
    { event_ids: [] }, { event_ids: ["invalid"] }, { event_ids: [id(90), id(91)] },
  ]) await stillUnknown(ui, () => Response.json({ ...proof, receipt: { ...proof.receipt, ...patch } }));
  for (const patch of [
    { version: 4 }, { id: id(37) }, { tenant_id: id(38) }, { created_by: id(39) }, { versions: [] },
    { allowed_actions: undefined }, { allowed_actions: ["decide_compliance_material"] },
    ...[{ actor_id: id(40) }, { reason: "回傳機密" }, { evidence: asset(42) }].map(update =>
      ({ versions: [{ ...approved, decisions: [{ ...record, ...update }] }] })),
  ]) await stillUnknown(ui, () => Response.json({ ...proof, result: { ...proof.result, ...patch } }));
  for (const response of [{ kind: "accepted" }, { ...proof, receipt: null }, { ...proof, result: null }]) {
    await stillUnknown(ui, () => Response.json(response));
  }
  assert.equal(ui.uploads.length, 1);
});

for (const [name, scenario, corrupt] of [
  ["missing content", submit, result => { delete result.versions[0].content; }],
  ["substituted content", decide, result => { result.versions[0].content = "回傳機密"; }],
  ["different frozen channel", withdraw, result => { result.versions[0].channel = "website"; }],
  ["wrong use ID", use, result => { result.uses[0].id = id(42); }],
  ["unexpected policy reference", use, result => { result.uses[0].policy_versions = [{}]; }],
  ["missing applicability", policyDecide, result => { delete result.lines[0].versions[0].applicability; }],
  ["changed training evidence", policyDecide, result => { result.lines[0].versions[0].training_evidence = asset(31); }],
]) {
  test("frozen evidence rejects " + name + " before any current read", async t => {
    const ui = await mount(t, scenario);
    const proof = structuredClone(accepted(scenario, ui.posts[0]));
    ui.model.current = scenario.saved();
    corrupt(proof.result);
    await stillUnknown(ui, () => Response.json(proof));
    assert.equal(ui.uploads.length, scenario.uploads);
  });
}

test("frozen evidence requires each policy document exactly once for a new service use", async t => {
  const row = { ...priorApproval, service_scope: scope,
    revision_sha256: "d4063d0a3648bdccef7a597a28902a627b23d1974bf58db0d98ad48e16afef96" };
  const refs = ["contract", "disclosure", "internal_control", "business_plan_v25"].map((document, i) =>
    ({ document, revision: i + 1, revision_sha256: asset(20 + i).sha256 }));
  const scenario = { ...use, view: material(row, 3, use.operation),
    saved: () => ({ ...material(row, 4), uses: [
      { ...use.saved().uses[0], revision_sha256: row.revision_sha256, policy_versions: refs },
    ] }) };
  const ui = await mount(t, scenario);
  const proof = accepted(scenario, ui.posts[0]);
  ui.model.current = scenario.saved();
  for (const invalid of [[], [...refs.slice(1), refs[1]], [{ ...refs[0], revision: 0 }, ...refs.slice(1)],
    [{ ...refs[0], revision_sha256: "invalid" }, ...refs.slice(1)]]) {
    const bad = structuredClone(proof);
    bad.result.uses[0].policy_versions = invalid;
    await stillUnknown(ui, () => Response.json(bad));
  }
  ui.model.lookup = () => Response.json(proof);
  await ui.click("查詢原筆");
  await until(() => ui.text().includes("原命令已確認提交"));
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.uploads.length, 1);
});

for (const [scenario, corrupt] of [
  [create, result => { result.versions[0].content = "回傳機密"; }],
  [revise, result => { result.versions[1].content_evidence.sha256 = "e".repeat(64); }],
  [submit, result => { result.versions[0].submitted_at = null; }],
  [withdraw, result => { result.effective_revision = 1; }],
  [use, result => { result.uses[0].cost_twd_cents++; }],
  [propose, result => { result.lines[0].versions[0].training_evidence = asset(14); }],
  [policyDecide, result => { result.lines[0].versions[0].decision.actor_id = id(14); }],
]) {
  test(scenario.label + " rejects contradictory historical evidence even with the original fingerprint", async t => {
    const ui = await mount(t, scenario);
    const proof = structuredClone(accepted(scenario, ui.posts[0]));
    corrupt(proof.result);
    await stillUnknown(ui, () => Response.json(proof));
    assert.equal(ui.uploads.length, scenario.uploads);
  });
}

for (const scenario of [decide, policyDecide]) {
  for (const stage of ["lookup", "current"]) {
    test(scenario.label + " " + stage + " denial clears the prior request and prevents disclosure on return", async t => {
      const ui = await mount(t, scenario);
      const proof = accepted(scenario, ui.posts[0]);
      // After denial a new authorized read must not inherit the previous version floor.
      ui.model.current = { ...proof.result, version: 6 };
      await ui.click("重新載入");
      await until(() => ui.text().includes("原始理由") && ui.button("查詢原筆"));
      const denial = () => new Response("回傳機密", { status: stage === "lookup" ? 401 : 403 });
      ui.model.lookup = stage === "lookup" ? denial : () => Response.json(proof);
      ui.model.current = denial;
      await ui.click("查詢原筆");
      await until(() => ui.find('[data-state="denied"]'));
      assert.doesNotMatch(ui.text(), /原始理由|回傳機密|合成內文|原制度|原命令已確認|uc18:/);
      ui.model.current = scenario.view;
      await ui.click("重新載入");
      if (!scenario.policy) await ui.click(/^合成素材/);
      await until(() => ui.button(scenario.label));
      assert.doesNotMatch(ui.text(), /原始理由|原命令已確認|uc18:/);
      assert.equal(ui.posts.length, 1);
      assert.equal(ui.queries.length, 1);
    });

    test(scenario.label + " changing identity during " + stage + " discards the old response", async t => {
      const ui = await mount(t, scenario);
      const proof = accepted(scenario, ui.posts[0]);
      const late = Promise.withResolvers();
      const before = ui.reads.length;
      ui.model.lookup = () => stage === "lookup" ? late.promise : Response.json(proof);
      ui.model.current = () => late.promise;
      await ui.click("查詢原筆");
      await until(() => stage === "lookup" ? ui.queries.length : ui.reads.length > before);
      const select = ui.find(".identity select");
      select.value = "other";
      select.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
      await until(() => ui.find('[data-state="denied"]'));
      late.resolve(Response.json(stage === "lookup" ? proof : proof.result, { headers: ui.model.headers }));
      await delay(30);
      assert.doesNotMatch(ui.text(), /原始理由|合成內文|原制度|原命令已確認|uc18:|查詢原筆/);
      assert.equal(ui.reads.length, before + Number(stage === "current"));
      assert.equal(ui.posts.length, 1);
      assert.equal(ui.uploads.length, 1);
    });
  }
}

test("cross-tenant policy receipts and cross-tenant current reads cannot publish results", async t => {
  const ui = await mount(t, policyDecide);
  const proof = accepted(policyDecide, ui.posts[0]);
  await stillUnknown(ui, () => Response.json({ ...proof, command: { ...proof.command, tenant_id: id(51) } }));
  ui.model.lookup = () => Response.json(proof);
  ui.model.headers["X-Tenant-Id"] = id(52);
  ui.model.current = board(9, { ...version, change_summary: "回傳機密" }, ["decide_compliance_policy"]);
  await ui.click("查詢原筆");
  await until(() => ui.find('[data-state="denied"]'));
  assert.doesNotMatch(ui.text(), /回傳機密|原制度|原命令已確認|uc18:/);
  assert.ok(!ui.find(".compliance-form"));
});

async function rejectOlderRead(ui, scenario, older, action) {
  const proof = accepted(scenario, ui.posts[0]);
  ui.model.lookup = () => Response.json(proof);
  ui.model.current = older;
  const before = ui.reads.length;
  await ui.click("查詢原筆");
  await until(() => ui.reads.length > before && !ui.find('[data-state="loading"]'));
  assert.equal(ui.reads[before], base + (scenario.policy ? "/policies" : "/materials/" + proof.command.aggregate_id));
  assert.ok(!ui.button(action), "a stale GET must not restore the action");
  assert.ok(ui.find('[data-state="unknown"]')?.textContent.includes(ui.posts[0].key));
  assert.doesNotMatch(ui.text(), /原命令已確認|已允許/);
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.uploads.length, scenario.uploads);
}

test("highest authorized version prevents SUBMIT recovery from reviving a withdrawn material", async t => {
  const ui = await mount(t, submit);
  const row = { ...priorApproval, created_by: actor };
  const withdrawn = material({ ...row, state: "withdrawn",
    decisions: [...row.decisions, { ...record, actor_id: id(17), decision: "withdraw" }] }, 4);
  ui.model.current = withdrawn;
  await ui.click("重新載入");
  await until(() => ui.text().includes("內部核准已撤回"));
  assert.ok(ui.text().includes(ui.posts[0].key));
  await rejectOlderRead(ui, submit, material(row, 3, use.operation), use.label);
  ui.model.current = withdrawn;
  await ui.click("查詢原筆");
  await until(() => ui.text().includes("原命令已確認提交"));
  assert.match(ui.text(), /內部核准已撤回/);
  assert.ok(!ui.button(use.label));
  assert.deepEqual(ui.queries[1], ui.queries[0]);
  assert.equal(ui.posts.length, 1);
});

test("highest authorized version survives switching tabs and stale policy reloads", async t => {
  const ui = await mount(t, propose);
  ui.model.current = board(6, { ...version, change_summary: "最新制度" });
  await ui.click("重新載入");
  await until(() => ui.text().includes("最新制度"));
  await ui.click("廣告與活動素材");
  await until(() => ui.button(/^合成素材/));
  const older = board(5, { ...version, state: "returned", change_summary: "舊制度" }, [propose.operation]);
  older.service_gates.items[0].service_activation_allowed = true;
  ui.model.current = older;
  await ui.click("制度版本");
  await until(() => ui.button("查詢原筆"));
  assert.doesNotMatch(ui.text(), /舊制度|已允許/);
  await rejectOlderRead(ui, propose, older, propose.label);
  ui.model.current = laterPolicyBoard(propose, [propose.operation]);
  await ui.click("查詢原筆");
  await until(() => ui.text().includes("原命令已確認提交"));
  assert.match(ui.text(), /目前制度/);
  assert.ok(!ui.button(propose.label).matches(":disabled"));
  assert.deepEqual(ui.queries[1], ui.queries[0]);
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.uploads.length, 3);
});

test("highest authorized version for CREATE follows the resolved material ID across readers", async t => {
  const ui = await mount(t, { ...create, listId: created });
  const view = { ...create.saved(), version: 2, versions: [{ ...savedDraft, state: "submitted", submitted_at: at }] };
  ui.model.current = view;
  await ui.click(/^合成素材/);
  await until(() => ui.text().includes("待法遵覆核"));
  await rejectOlderRead(ui, create, { ...create.saved(), allowed_actions: [submit.operation] }, submit.label);
  ui.model.current = view;
  await ui.click("查詢原筆");
  await until(() => ui.text().includes("原命令已確認提交") && ui.text().includes("待法遵覆核"));
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.uploads.length, 1);
});

test("highest authorized version of a different material does not block CREATE recovery", async t => {
  const ui = await mount(t, create);
  ui.model.current = material({ ...draft, title: "另一份素材" }, 9);
  await ui.click(/^合成素材/);
  await until(() => ui.text().includes("另一份素材"));
  ui.model.lookup = () => Response.json(accepted(create, ui.posts[0]));
  ui.model.current = create.saved();
  await ui.click("查詢原筆");
  await until(() => ui.text().includes("原命令已確認提交") && ui.text().includes(fields.title));
  assert.equal(ui.queries[0].body.aggregate_id, created);
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.uploads.length, 1);
});

test("failed or stale current reads never grant historical actions, only a fresh GET enables new work", async t => {
  const ui = await mount(t, propose);
  const proof = accepted(propose, ui.posts[0]);
  const gate = proof.result.service_gates.items[0];
  Object.assign(gate, { customer_display_allowed: true, service_activation_allowed: true, company_status: "approved" });
  ui.model.lookup = () => Response.json(proof);
  for (const current of [
    () => new Response(null, { status: 503 }), () => new Response(null, { status: 404 }),
    () => { throw new TypeError("回傳機密"); }, propose.view, { ...proof.result, allowed_actions: undefined },
  ]) {
    ui.model.current = current;
    const before = ui.reads.length;
    await ui.click("查詢原筆");
    await until(() => ui.reads.length > before && ui.button("查詢原筆"));
    assert.doesNotMatch(ui.text(), /原制度|原命令已確認|已允許|回傳機密/);
    assert.ok(!ui.find(".compliance-form"));
  }
  ui.model.current = laterPolicyBoard(propose, [propose.operation]);
  await ui.click("查詢原筆");
  await until(() => ui.text().includes("原命令已確認提交"));
  assert.ok(!ui.button(propose.label).matches(":disabled"));
  assert.match(ui.text(), /目前制度/);
  assert.doesNotMatch(ui.text(), /已允許/);
  assert.equal(ui.uploads.length, 3);
  assert.equal(ui.posts.length, 1);
});

for (const [scenario, remove] of [
  [create, result => { delete result.versions[0].revision_sha256; }],
  [submit, result => { result.versions[0].submitted_at = "invalid"; }],
  [decide, result => { delete result.versions[0].decisions[0].at; }],
  [use, result => { delete result.uses[0].approval_evidence; }],
  [propose, result => { delete result.lines[0].versions[0].created_at; }],
  [policyDecide, result => { result.lines.push(result.lines[0]); }],
]) {
  test(scenario.label + " incomplete or ambiguous historical result stays unknown", async t => {
    const ui = await mount(t, scenario);
    const proof = structuredClone(accepted(scenario, ui.posts[0]));
    remove(proof.result);
    await stillUnknown(ui, () => Response.json(proof));
  });
}

test("no verified identity projection leaves the key isolated and never trusts the selected row", async t => {
  const ui = await mount(t, { ...create, headers: {} });
  ui.model.current = { ...create.saved(), id: materialId };
  await ui.click(/^合成素材/);
  await until(() => ui.text().includes(fields.title));
  await ui.click("查詢原筆");
  await until(() => ui.text().includes(ui.posts[0].key) && !ui.text().includes("尚未查詢"));
  assert.equal(ui.queries.length, 0);
  assert.equal(ui.posts.length, 1);
  assert.equal(ui.uploads.length, 1);
  assert.doesNotMatch(ui.text(), /原命令已確認/);
});

test("a temporary 404 on normal reload must not discard an unknown policy command", async t => {
  const ui = await mount(t, policyDecide);
  ui.model.current = () => new Response(null, { status: 404 });
  await ui.click("重新載入");
  await until(() => ui.find('[data-state="denied"]'));
  assert.doesNotMatch(ui.text(), /原制度|uc18:/);
  ui.model.current = policyDecide.view;
  await ui.click("重新載入");
  await until(() => ui.button(policyDecide.label));
  assert.ok(ui.text().includes(ui.posts[0].key));
  assert.ok(ui.button(policyDecide.label).matches(":disabled"));
  assert.equal(ui.queries.length, 0);
  assert.equal(ui.posts.length, 1);
});

test("an older accepted lookup arriving after a reload cannot unlock a newer unknown query", async t => {
  const ui = await mount(t, policyDecide);
  const late = Promise.withResolvers();
  const proof = accepted(policyDecide, ui.posts[0]);
  ui.model.lookup = () => late.promise;
  await ui.click("查詢原筆");
  await until(() => ui.queries.length === 1);
  await ui.click("重新載入");
  await until(() => ui.button("查詢原筆"));
  await stillUnknown(ui, () => Response.json({ kind: "unknown" }));
  const before = ui.reads.length;
  late.resolve(Response.json(proof));
  await delay(30);
  assert.equal(ui.reads.length, before);
  assert.ok(ui.text().includes(ui.posts[0].key));
  assert.doesNotMatch(ui.text(), /原命令已確認/);
});
