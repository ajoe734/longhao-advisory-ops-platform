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
  const { model, proposal, prompts, visit, window } = await mount(t);
  const kind = () => proposal().querySelector("select");
  fill(proposal(), { reason: "調職", effective_at: effective, evidence_id: id(32) });
  kind().focus();
  assert.ok(window.document.activeElement === kind());
  choose(kind(), "training");
  assert.ok(window.document.activeElement === kind(), "the keyboard remains on the type selector");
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

test("declining a review switch keeps the same row, discard resets only one form", async t => {
  const { model, prompts, decision, proposal, picker, visit } = await mount(t);
  const row = decision(id(10));
  fill(row, { reason: "核決理由" });
  model.confirm = false;
  choose(picker(), B.staff_id);
  assert.equal(picker().value, A.staff_id);
  assert.ok(decision(id(10)) === row);
  assert.equal(row.elements.reason.value, "核決理由");
  model.confirm = true;
  fill(proposal(), { reason: "將捨棄的提案", evidence_id: id(33) });
  await visit(B);
  await visit(A);
  const discard = form => [...form.querySelectorAll("button")].find(button => button.textContent === "捨棄本表單草稿").click();
  fill(proposal(), { evidence_id: id(34) });
  discard(proposal());
  await until(() => proposal().elements.reason.value === "");
  assert.equal(proposal().elements.evidence_id.value, "");
  assert.equal(decision(id(10)).elements.reason.value, "核決理由");
  discard(decision(id(10)));
  await until(() => decision(id(10)).elements.reason.value === "");
  await visit(B);
  await visit(A);
  assert.equal(decision(id(10)).elements.reason.value, "");
  assert.equal(proposal().elements.reason.value, "");
  assert.equal(prompts.length, 2);
});

test("A → delayed B → A ignores the late response even if fetch ignores abort", async t => {
  const { model, picker, proposal, visit, reads, loaded, prompts } = await mount(t);
  const late = Promise.withResolvers();
  model[staffPath(B)] = () => late.promise;
  fill(proposal(), { reason: "仍在甲" });
  choose(picker(), B.staff_id);
  await until(() => reads.includes(staffPath(B)) && !proposal());
  await visit(A);
  late.resolve(Response.json(detail(B, 20)));
  await delay(30);
  assert.ok(loaded(A));
  assert.equal(proposal().elements.reason.value, "仍在甲");
  assert.equal(prompts.length, 1);
  assert.equal(reads.length, 4);
});

test("credential, evidence and delegated access require a new selection even under the same policy", async t => {
  const { model, proposal, visit } = await mount(t);
  choose(proposal().querySelector("select"), "qualification");
  fill(proposal(), { reason: "資格核對", credential_id: id(35), evidence_id: id(36), valid_until: effective });
  await visit(B);
  const view = model[staffPath(A)];
  const rule = { role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
    resource: "report_version", max_seconds: 3600, delegable: true };
  view.allowed_changes.push("delegate");
  view.policy = { ...policy, access_rules: [rule] };
  await visit(A);
  assert.equal(proposal().elements.reason.value, "資格核對");
  assert.equal(proposal().elements.valid_until.value, effective);
  assert.equal(proposal().elements.credential_id.value, "");
  assert.equal(proposal().elements.evidence_id.value, "");
  choose(proposal().querySelector("select"), "delegate");
  const access = proposal().elements.access_rule;
  choose(access, access.options[1].value);
  await until(() => proposal().elements.resource_id);
  fill(proposal(), { delegator_id: id(37), resource_id: id(38), reason: "另案代理", evidence_id: id(39) });
  await visit(B);
  await visit(A);
  assert.equal(proposal().elements.reason.value, "另案代理");
  assert.equal(proposal().elements.access_rule.value, "");
  assert.equal(proposal().elements.delegator_id.value, "");
  assert.equal(proposal().elements.resource_id, undefined);
  assert.equal(proposal().elements.evidence_id.value, "");
  assert.equal(proposal().checkValidity(), false);
  await visit(B);
  view.policy = { ...policy, access_rules: [{ ...rule, delegable: false }] };
  await visit(A);
  assert.equal(proposal().querySelector("option[value=delegate]"), null);
  assert.equal(proposal().elements.reason.value, "資格核對");
});

test("removing actions clears inaccessible drafts even if the same version is granted later", async t => {
  const { model, decision, proposal, visit } = await mount(t);
  fill(proposal(), { reason: "調職舊稿" });
  fill(decision(id(10)), { reason: "舊審查" });
  await visit(B);
  const view = model[staffPath(A)];
  view.allowed_changes = ["training"];
  view.can_review = false;
  await visit(A);
  assert.equal(proposal().elements.reason.value, "");
  assert.equal(decision(id(10)), null);
  await visit(B);
  model[staffPath(A)] = detail(A, 10);
  await visit(A);
  assert.equal(proposal().elements.reason.value, "");
  assert.equal(decision(id(10)).elements.reason.value, "");
});

test("a fresh staff revision and a new policy cannot replay drafts", async t => {
  const { model, decision, proposal, visit } = await mount(t);
  const view = model[staffPath(A)];
  for (const change of ["revision", "policy"]) {
    fill(proposal(), { reason: "舊版提案" });
    fill(decision(id(10)), { reason: "舊版核決" });
    await visit(B);
    if (change === "revision") view.staff = { ...A, revision: A.revision + 1 };
    else view.policy = { ...policy, version: "synthetic-2" };
    await visit(A);
    assert.equal(proposal().elements.reason.value, "");
    assert.equal(decision(id(10)).elements.reason.value, "");
  }
});

test("review drafts recheck change revision, evidence, maker and requested state", async t => {
  const { model, decision, visit } = await mount(t);
  const view = model[staffPath(A)];
  fill(decision(id(10)), { reason: "第一筆" });
  fill(decision(id(11)), { reason: "第二筆" });
  await visit(B);
  view.history[0].revision++;
  view.history[1].evidence_id = id(40);
  await visit(A);
  assert.equal(decision(id(10)).elements.reason.value, "");
  assert.equal(decision(id(11)).elements.reason.value, "");
  fill(decision(id(10)), { reason: "再核對" });
  fill(decision(id(11)), { reason: "另一筆" });
  await visit(B);
  view.history[0].maker_id = operator.actor_id;
  view.history[1].state = "returned";
  await visit(A);
  assert.equal(decision(id(10)), null);
  assert.equal(decision(id(11)), null);
});

for (const denial of ["403", "tenant"]) {
  test(denial + " on return hides the directory and clears the login's drafts", async t => {
    const { model, window, find, loaded, decision, proposal, visit, picker } = await mount(t);
    fill(proposal(), { reason: "甲限定" });
    fill(decision(id(10)), { reason: "甲的核決" });
    await visit(B);
    fill(proposal(), { reason: "乙限定" });
    if (denial === "403") model[staffPath(A)] = 403;
    else model.tenant = id(99);
    choose(picker(), A.staff_id);
    await until(() => find('.people-stack [data-state="denied"]') && !picker());
    assert.equal(find(".people-form"), null);
    model[staffPath(A)] = detail(A, 10);
    model.tenant = id(6);
    window.location.hash = "#/admin/access?retry";
    await until(() => loaded(A));
    assert.equal(proposal().elements.reason.value, "");
    assert.equal(decision(id(10)).elements.reason.value, "");
    await visit(B);
    assert.equal(proposal().elements.reason.value, "");
  });
}

test("new login and switching back do not recover the previous actor's inputs", async t => {
  const { window, find, proposal, decision, loaded, reads } = await mount(t);
  for (const actor of [other, operator]) {
    fill(proposal(), { reason: "本次登入限定" });
    fill(decision(id(11)), { reason: "本次核決" });
    const count = reads.length;
    choose(find(".identity select"), actor.key);
    await until(() => reads.length > count && loaded(A));
    assert.equal(proposal().elements.reason.value, "");
    assert.equal(decision(id(11)).elements.reason.value, "");
    assert.equal(window.sessionStorage.length, 0);
    assert.ok(!JSON.stringify(window.localStorage).includes("本次"));
  }
});

test("same login route remount obeys the shared keep and discard prompt", async t => {
  const { window, model, prompts, proposal, decision, reads, loaded } = await mount(t);
  fill(proposal(), { reason: "換頁保留" });
  fill(decision(id(11)), { reason: "換頁核決" });
  for (const keep of [true, false]) {
    model.confirm = keep;
    const count = reads.length;
    window.location.hash = "#/admin/access?keep=" + keep;
    await until(() => reads.length > count && loaded(A));
    assert.equal(proposal().elements.reason.value, keep ? "換頁保留" : "");
    assert.equal(decision(id(11)).elements.reason.value, keep ? "換頁核決" : "");
  }
  assert.equal(prompts.length, 2);
  assert.equal(window.sessionStorage.length, 0);
});

test("only an explicit submit writes the restored proposal, unknown envelope survives navigation intact", async t => {
  const { window, model, proposal, visit, posts, prompts, find } = await mount(t);
  fill(proposal(), { reason: "核對原命令", effective_at: effective, evidence_id: id(41) });
  proposal().querySelector("[value=analyst]").click();
  await visit(B);
  await visit(A);
  assert.equal(posts.length, 0);
  assert.equal(proposal().checkValidity(), false);
  fill(proposal(), { evidence_id: id(42) });
  assert.ok(proposal().checkValidity());
  model.expectedPosts = 1;
  proposal().requestSubmit();
  await until(() => find('[data-state="unknown"]'));
  const [request] = posts;
  assert.equal(request.url, staffPath(A) + "/changes");
  assert.equal(request.version, '"3"');
  assert.match(request.key, /^people:/);
  assert.deepEqual(JSON.parse(request.body), { kind: "transfer", effective_at: "2026-12-20T00:00:00.000Z",
    reason: "核對原命令", evidence_id: id(42), details: { roles: ["analyst"] } });
  const storage = window.sessionStorage;
  assert.equal(storage.length, 1);
  const key = storage.key(0);
  const original = storage.getItem(key);
  assert.equal(JSON.parse(original).body, request.body);
  await visit(B);
  assert.equal(find('[data-state="unknown"]'), null);
  fill(proposal(), { reason: "乙保留" });
  await visit(A);
  await until(() => find('[data-state="unknown"]')?.textContent.includes(request.key));
  assert.equal(proposal().elements.reason.value, "");
  assert.ok(proposal().querySelector("[type=submit]").disabled);
  await visit(B);
  assert.equal(proposal().elements.reason.value, "乙保留");
  assert.equal(prompts.length, 2, "the submitted command is never offered as an unsent draft");
  assert.deepEqual(Object.entries(storage), [[key, original]]);
});

test("a verified return submits only its own reason once and never repopulates the cleared form", async t => {
  const { model, posts, visit, decision, find, window } = await mount(t);
  fill(decision(id(10)), { reason: "請補件" });
  await visit(B);
  await visit(A);
  assert.equal(posts.length, 0);
  model.expectedPosts = 1;
  model.post = () => {
    const view = model[staffPath(A)];
    const receipt = { ...view.history[0], revision: 2, state: "returned", checker_id: operator.actor_id,
      decision_reason: "請補件", decided_at: at };
    view.staff = { ...A, revision: 4 };
    view.history[0] = receipt;
    return Response.json(receipt);
  };
  decision(id(10)).querySelector("[value=return]").click();
  await until(() => find(".panel.people-stack")?.textContent.includes("退回原因已記錄。"));
  assert.equal(posts[0].url, "/api/v1/people/changes/" + id(10) + "/decision");
  assert.equal(posts[0].version, '"1"');
  assert.deepEqual(JSON.parse(posts[0].body), { decision: "return", reason: "請補件" });
  assert.equal(decision(id(10)), null);
  assert.equal(window.sessionStorage.length, 0);
  await visit(B);
  model[staffPath(A)] = detail(A, 10);
  await visit(A);
  assert.equal(decision(id(10)).elements.reason.value, "");
});

test("a rejected command leaves its editable inputs available for a confirmed switch", async t => {
  const { model, visit, proposal, find, window } = await mount(t);
  model.post = () => new Response(null, { status: 422 });
  model.expectedPosts = 1;
  fill(proposal(), { reason: "待修正", evidence_id: id(44), effective_at: effective });
  proposal().requestSubmit();
  await until(() => find(".panel.people-stack [role=alert]"));
  assert.equal(window.sessionStorage.length, 0);
  await visit(B);
  await visit(A);
  assert.equal(proposal().elements.reason.value, "待修正");
  assert.equal(proposal().elements.evidence_id.value, "");
});

test("evidence alone warns before removal, unchanged defaults and cleared inputs do not prompt", async t => {
  const { model, proposal, prompts, picker, visit } = await mount(t);
  choose(proposal().querySelector("select"), "training");
  assert.equal(proposal().elements.course_code.value, "analyst_report");
  fill(proposal(), { reason: "暫填" });
  fill(proposal(), { reason: "" });
  await visit(B);
  assert.equal(prompts.length, 0);
  fill(proposal(), { evidence_id: id(45) });
  model.confirm = false;
  choose(picker(), A.staff_id);
  assert.equal(picker().value, B.staff_id);
  assert.equal(proposal().elements.evidence_id.value, id(45));
  assert.match(prompts[0], /證據/);
  assert.doesNotMatch(prompts[0], /保留草稿/);
  model.confirm = true;
  await visit(A);
  await visit(B);
  assert.equal(proposal().elements.evidence_id.value, "");
  assert.equal(prompts.length, 2);
});

test("412 comparison remains separate until explicit reapply, then a reason is an unsent draft again", async t => {
  const { model, window, decision, visit, posts } = await mount(t);
  const button = label => [...window.document.querySelectorAll("button")].find(item => item.textContent === label);
  model.expectedPosts = 1;
  model.post = () => {
    const view = model[staffPath(A)];
    view.staff = { ...A, revision: 4 };
    view.history[0].revision = 2;
    return new Response(null, { status: 412 });
  };
  fill(decision(id(10)), { reason: "核對新版" });
  decision(id(10)).querySelector("[value=approve]").click();
  await until(() => button("比較差異"));
  await visit(B);
  await visit(A);
  assert.equal(decision(id(10)), null);
  assert.equal(button("重新套入仍有效內容"), undefined);
  button("比較差異").click();
  await until(() => button("重新套入仍有效內容"));
  button("重新套入仍有效內容").click();
  await until(() => decision(id(10)));
  assert.equal(decision(id(10)).elements.reason.value, "核對新版");
  await visit(B);
  await visit(A);
  assert.equal(decision(id(10)).elements.reason.value, "核對新版");
  assert.equal(posts[0].version, '"1"');
  assert.deepEqual(JSON.parse(posts[0].body), { decision: "approve", reason: "核對新版" });
  assert.equal(window.sessionStorage.length, 0);
});
