// Build apps/admin first. Drive the shipped App → AccessScreen → PeopleWorkbench.
// Only the network and the user's answers to native prompts are simulated.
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
const operator = { key: "operator", actor_id: id(1), actor_type: "human", group: "合成", label: "合成承辦",
  roles: ["hr_operator", "hr_supervisor"], authorization: "synthetic-operator" };
const other = { ...operator, key: "other", actor_id: id(2), label: "合成接手", authorization: "synthetic-other" };
const policy = { status: "TBD", mode: "synthetic", version: "synthetic-1", pending_company_decisions: [] };
const A = { staff_id: id(3), name: "合成人員甲", employment: "active", roles: ["analyst"],
  revision: 3, qualification_required: false, review_due_at: null };
const B = { ...A, staff_id: id(4), name: "合成人員乙" };
const at = "2026-12-20T00:00:00Z";
const effective = "2026-12-20T08:00";
const staffPath = person => "/api/v1/people/staff/" + person.staff_id;

function detail(staff, n) {
  const history = [n, n + 1].map(i => ({
    id: id(i), staff_id: staff.staff_id, kind: "transfer", revision: 1, state: "requested",
    reason: "合成原案", evidence_id: id(i + 10), policy_version: policy.version, details: { roles: ["analyst"] },
    effective_at: at, proposed_at: at, maker_id: id(5), checker_id: null, decided_at: null, decision_reason: null,
  }));
  return { staff, policy, history, allowed_changes: ["transfer", "training", "qualification"], can_review: true };
}

async function until(predicate) {
  for (let i = 0; i < 200; ++i) {
    if (predicate()) return;
    await delay(10);
  }
  assert.fail(String(predicate));
}

function choose(select, value) {
  assert.ok([...select.options].some(option => option.value === value));
  select.value = value;
  select.dispatchEvent(new select.ownerDocument.defaultView.Event("change", { bubbles: true }));
}

function fill(form, values) {
  form.closest("details").open = true;
  const { HTMLInputElement, Event } = form.ownerDocument.defaultView;
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  for (const [name, value] of Object.entries(values)) {
    const field = form.elements.namedItem(name);
    setter.call(field, value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
    assert.equal(field.value, value);
  }
}

async function mount(t) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/admin/access", runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const model = { items: [A, B], tenant: id(6), confirm: true, [staffPath(A)]: detail(A, 10), [staffPath(B)]: detail(B, 20) };
  const reads = [], posts = [], uploads = [], prompts = [];
  window.confirm = message => { prompts.push(message); return model.confirm; };
  window.fetch = async (url, init = {}) => {
    if (url === "/internal/platform/world/assets") {
      uploads.push(url);
      return Response.json({ asset_id: id(60) });
    }
    if (init.method === "POST") {
      const headers = new Headers(init.headers);
      posts.push({ url, body: init.body, version: headers.get("If-Match"), key: headers.get("Idempotency-Key") });
      return model.post?.() ?? new Response(null, { status: 503 });
    }
    if (url === "/health/ready") return Response.json({ modules: [] });
    if (url === "/internal/platform/dev-identities") return Response.json({ tenant_id: model.tenant, items: [operator, other] });
    reads.push(url);
    if (url === "/api/v1/people/staff") return Response.json({ items: model.items, policy });
    const value = model[url];
    if (typeof value === "function") return value();
    if (typeof value === "number") return new Response(null, { status: value });
    return Response.json(value);
  };
  const find = selector => window.document.querySelector(selector);
  const picker = () => find(".people-stack > label select");
  const proposal = () => find(".panel.people-stack form:has(select)");
  const decision = changeId => [...window.document.querySelectorAll(".panel.people-stack details")]
    .find(row => row.textContent.includes("異動編號 " + changeId))?.querySelector("form");
  const loaded = person => find(".panel.people-stack")?.textContent.includes("人員 ID " + person.staff_id);
  const visit = async person => {
    choose(picker(), person.staff_id);
    await until(() => loaded(person));
    assert.equal(picker().value, person.staff_id);
  };
  t.after(() => {
    t.diagnostic(`People GET ${reads.length}, business POST ${posts.length}, synthetic evidence ${uploads.length}, prompts ${prompts.length}`);
    assert.equal(uploads.length, 0);
    assert.equal(posts.length, model.expectedPosts ?? 0);
  });
  window.eval(script);
  await until(() => loaded(A));
  return { window, model, reads, posts, prompts, find, picker, proposal, decision, loaded, visit };
}

test("confirm A → B → A restores only A's editable proposal and no evidence", async t => {
  const { window, proposal, visit, prompts, reads } = await mount(t);
  const form = proposal();
  fill(form, { reason: "甲的調職理由", effective_at: effective, evidence_id: id(31) });
  form.querySelector("[value=analyst]").click();
  form.querySelector("[value=sales]").click();
  await visit(B);
  assert.equal(proposal().elements.reason.value, "");
  assert.equal(proposal().querySelectorAll(":checked[type=checkbox]").length, 0);
  await visit(A);
  assert.deepEqual(reads, ["/api/v1/people/staff", staffPath(A), staffPath(B), staffPath(A)]);
  assert.equal(proposal().elements.reason.value, "甲的調職理由");
  assert.equal(proposal().elements.effective_at.value, effective);
  assert.deepEqual([...proposal().querySelectorAll("input:checked")].map(node => node.value), ["analyst", "sales"]);
  assert.equal(proposal().elements.evidence_id.value, "");
  assert.ok(proposal().closest("details").open);
  assert.equal(prompts.length, 1);
  assert.equal(window.sessionStorage.length, 0);
});

test("cancel stays on A without a read or loss of live inputs", async t => {
  const { model, proposal, picker, prompts, reads } = await mount(t);
  model.confirm = false;
  const form = proposal();
  fill(form, { reason: "尚未送出", evidence_id: id(31) });
  choose(picker(), B.staff_id);
  await delay(10);
  assert.equal(picker().value, A.staff_id);
  assert.ok(proposal() === form);
  assert.equal(form.elements.reason.value, "尚未送出");
  assert.equal(form.elements.evidence_id.value, id(31));
  assert.equal(prompts.length, 1);
  assert.deepEqual(reads, ["/api/v1/people/staff", staffPath(A)]);
});

test("review reasons stay with their own change, apart from the proposal and B", async t => {
  const { decision, proposal, visit, prompts } = await mount(t);
  fill(decision(id(10)), { reason: "第一筆待核" });
  fill(decision(id(11)), { reason: "第二筆待核" });
  fill(proposal(), { reason: "另案提議" });
  await visit(B);
  assert.equal(decision(id(20)).elements.reason.value, "");
  fill(decision(id(20)), { reason: "乙的核決" });
  await visit(A);
  assert.equal(decision(id(10)).elements.reason.value, "第一筆待核");
  assert.equal(decision(id(11)).elements.reason.value, "第二筆待核");
  assert.equal(proposal().elements.reason.value, "另案提議");
  await visit(B);
  assert.equal(decision(id(20)).elements.reason.value, "乙的核決");
  assert.equal(prompts.length, 3);
});

test("a kind change never carries shared fields to the next proposal and can be cancelled", async t => {
  const { model, proposal, prompts, visit } = await mount(t);
  const kind = () => proposal().querySelector("select");
  fill(proposal(), { reason: "調職", effective_at: effective, evidence_id: id(32) });
  choose(kind(), "training");
  assert.equal(proposal().elements.reason.value, "");
  assert.equal(proposal().elements.effective_at.value, "");
  assert.equal(proposal().elements.evidence_id.value, "");
  fill(proposal(), { course_code: "course-T", reason: "訓練" });
  model.confirm = false;
  choose(kind(), "transfer");
  assert.equal(kind().value, "training");
  assert.equal(proposal().elements.course_code.value, "course-T");
  model.confirm = true;
  choose(kind(), "transfer");
  assert.equal(proposal().elements.reason.value, "調職");
  assert.equal(proposal().elements.effective_at.value, effective);
  assert.equal(proposal().elements.evidence_id.value, "");
  choose(kind(), "training");
  await visit(B);
  await visit(A);
  assert.equal(kind().value, "training");
  assert.equal(proposal().elements.course_code.value, "course-T");
  assert.equal(proposal().elements.reason.value, "訓練");
  assert.equal(prompts.length, 5);
});
