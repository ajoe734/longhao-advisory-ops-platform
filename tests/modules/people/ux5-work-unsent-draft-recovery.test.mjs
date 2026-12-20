// Run after the admin build. Mount the real App, AccessScreen and PeopleWorkbench.
// Simulate HTTP responses and confirm native draft prompts.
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
  roles: ["hr_operator", "hr_supervisor", "research_supervisor"], authorization: "synthetic-operator" };
const other = { ...operator, key: "other", actor_id: id(2), label: "合成接手", authorization: "synthetic-other" };
const policy = { status: "TBD", mode: "synthetic", version: "ux4-people-synthetic-v1", pending_company_decisions: [] };
const person = { staff_id: id(3), name: "合成人員", employment: "active", roles: ["analyst_signer"],
  revision: 3, qualification_required: true, review_due_at: null };
const staffPath = "/staff/" + person.staff_id;
const at = "2026-12-15T00:00:00Z";
const initial = { id: id(4), staff_id: person.staff_id, kind: "transfer", details: { roles: ["analyst"] },
  reason: "合成原案", evidence_id: id(5), state: "requested", revision: 1, policy_version: policy.version,
  effective_at: at, proposed_at: at, maker_id: id(6), checker_id: null, decided_at: null, decision_reason: null };
const work = { tenant_id: id(7), report_version_id: id(8), title: "合成研究", instruments: ["TWSE:2330"],
  revision: 1, assignee_id: null, state: "ready_to_sign", signing_block: "PEOPLE_ROLE_OUT_OF_SCOPE",
  expires_at: "2027-01-01T00:00:00Z", allowed_actions: ["assign"], eligible_assignees: [person], history: [] };
const fields = { reason: "合成原理由", evidence_id: id(9) };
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

const second = { ...work, title: "合成迴避", report_version_id: id(10), assignee_id: operator.actor_id,
  allowed_actions: ["recuse", "assign"], signing_block: "PEOPLE_INSTRUMENT_CONFLICT" };
const path = "/work-items";
const list = (...items) => ({ items, policy });
const failure = status => new Response(null, { status });

async function mount(t) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/admin/access", runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const posts = [], reads = [];
  const view = { staff: person, history: [initial], allowed_changes: ["transfer"], can_review: true, policy };
  const model = { [path]: list(work, second), [staffPath]: view, "/staff": { items: [person], policy } };
  window.confirm = () => true;
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [] });
    if (url === "/internal/platform/dev-identities") return Response.json({ tenant_id: work.tenant_id, items: [operator, other] });
    const route = url.replace("/api/v1/people", "");
    if (init.method === "POST") {
      posts.push({ route, body: JSON.parse(init.body), version: init.headers.get("If-Match") });
      if (route !== "/changes/" + initial.id + "/decision") return model.post();
      const receipt = { ...initial, revision: 2, state: "returned", checker_id: operator.actor_id,
        decision_reason: "請補件", decided_at: at };
      view.history = [receipt];
      view.staff = { ...person, revision: 4 };
      return Response.json(receipt);
    }
    reads.push(route);
    const item = model[route];
    return typeof item === "function" ? item() : Response.json(item);
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll("button")].find(b => b.textContent === label);
  const form = (item = work) => [...window.document.querySelectorAll(".people-work")]
    .find(row => row.querySelector("h4").textContent === item.title)?.querySelector("form");
  await until(() => form() && form(second) && button("退回"));
  const refresh = async () => {
    const before = reads.length;
    fill(button("退回").form, { reason: "請補件" });
    button("退回").click();
    await until(() => reads.slice(before).includes(path));
    assert.deepEqual(posts, [{ route: "/changes/" + initial.id + "/decision", version: '"1"',
      body: { decision: "return", reason: "請補件" } }]);
  };
  return { window, model, posts, reads, find, button, form, refresh };
}

test("successful staff decision remounts research and restores only each report's reason", async t => {
  const { window, form, refresh, model, posts } = await mount(t);
  const old = form();
  fill(old, fields);
  choose(old.elements.assignee_id, person.staff_id);
  fill(form(second), { reason: "迴避理由", evidence_id: id(11) });
  const replacement = { ...person, staff_id: id(20) };
  model[path] = list(second, { ...work, eligible_assignees: [replacement] });
  await refresh();
  await until(() => form() && !old.isConnected);
  assert.equal(form().elements.reason.value, fields.reason);
  assert.equal(form(second).elements.reason.value, "迴避理由");
  for (const item of [work, second]) {
    assert.ok(form(item).closest("details").open);
    assert.equal(form(item).elements.evidence_id.value, "");
  }
  assert.deepEqual([...form().elements.assignee_id.options].map(o => o.value), ["", replacement.staff_id]);
  assert.equal(form().elements.assignee_id.value, "");
  assert.equal(window.sessionStorage.length, 0);
  assert.equal(posts.length, 1);
});

test("slow work refresh hides inputs, 503 retry restores only after a verified read", async t => {
  const { form, model, refresh, button, posts } = await mount(t);
  fill(form(), fields);
  const delayed = Promise.withResolvers();
  model[path] = () => delayed.promise;
  await refresh();
  assert.equal(form(), undefined);
  delayed.resolve(failure(503));
  await until(() => button("重新載入"));
  assert.equal(form(), undefined);
  assert.equal(posts.length, 1);
  model[path] = list(work);
  button("重新載入").click();
  await until(() => form());
  assert.equal(form().elements.reason.value, fields.reason);
  assert.equal(form().elements.evidence_id.value, "");
  assert.equal(posts.length, 1);
});

for (const [label, response] of [
  ["403", () => failure(403)],
  ["missing report", list(second)],
  ["permission withdrawn", list({ ...work, allowed_actions: [] }, second)],
  ["different action", list({ ...work, allowed_actions: ["recuse"] }, second)],
  ["different revision", list({ ...work, revision: 2 }, second)],
  ["new policy", { items: [work, second], policy: { ...policy, version: "next" } }],
]) {
  test(label + " permanently drops the previous reason even when the old view returns", async t => {
    const { window, model, form, refresh, find, posts } = await mount(t);
    fill(form(), fields);
    fill(form(second), { reason: "另一筆" });
    model[path] = response;
    await refresh();
    await until(() => label === "403" ? find('[data-state="denied"]') : form(second));
    assert.ok(!form() || form().elements.reason.value === "");
    assert.equal(posts.length, 1);
    model[path] = list(work, second);
    const previous = form(second);
    window.location.hash = "#/admin/access?return";
    await until(() => form() && form(second) !== previous);
    assert.equal(form().elements.reason.value, "");
    assert.equal(form(second).elements.reason.value, ["403", "new policy"].includes(label) ? "" : "另一筆");
    assert.equal(posts.length, 1);
  });
}

test("late old actor response cannot restore or overwrite a new actor's draft", async t => {
  const { window, model, form, refresh, find, posts } = await mount(t);
  fill(form(), fields);
  const delayed = Promise.withResolvers();
  model[path] = () => delayed.promise;
  await refresh();
  model[path] = list(work, second);
  choose(find(".identity select"), other.key);
  await until(() => form());
  assert.equal(form().elements.reason.value, "");
  fill(form(), { reason: "新承辦理由" });
  delayed.resolve(Response.json(list(second)));
  await delay(20);
  assert.equal(form().elements.reason.value, "新承辦理由");
  const previous = form();
  choose(find(".identity select"), operator.key);
  await until(() => form() && !previous.isConnected);
  assert.equal(form().elements.reason.value, "");
  assert.equal(posts.length, 1);
});

for (const status of [412, 503]) {
  test(status + " uses the original work lookup and preserves the other unsent reason", async t => {
    const { model, form, refresh, button, posts, reads, window } = await mount(t);
    fill(form(), fields);
    fill(form(second), { reason: "迴避保留" });
    await refresh();
    await until(() => form());
    assert.equal(form().elements.reason.value, fields.reason);
    fill(form(), { evidence_id: id(13) });
    model.post = () => failure(status);
    button("改派").click();
    assert.equal(posts.length, 1);
    choose(form().elements.assignee_id, person.staff_id);
    button("改派").click();
    await until(() => button("查詢原筆"));
    assert.equal(posts.length, 2);
    assert.deepEqual(posts[1], { route: path + "/" + work.report_version_id + "/actions", version: '"1"',
      body: { action: "assign", reason: fields.reason, assignee_id: person.staff_id, evidence_id: id(13) } });
    const count = reads.length;
    const history = status === 412 ? [] : [{ ...posts[1].body, actor_id: operator.actor_id, at,
      previous_assignee_id: null, revision: 2 }];
    model[path] = list({ ...work, revision: 2, assignee_id: status === 412 ? id(14) : person.staff_id, history }, second);
    button("查詢原筆").click();
    if (status === 412) {
      await until(() => button("比較差異"));
      assert.ok(!form());
      button("比較差異").click();
      await until(() => button("重新套入仍有效內容"));
      button("重新套入仍有效內容").click();
      await until(() => form());
      assert.equal(form().elements.reason.value, fields.reason);
      assert.equal(form().elements.evidence_id.value, "");
    } else {
      await until(() => window.document.body.textContent.includes("已查到相符的原筆紀錄"));
      assert.equal(form().elements.reason.value, "");
    }
    assert.deepEqual(reads.slice(count), [path]);
    if (status === 412) {
      const previous = form();
      window.location.hash = "#/admin/access?return";
      await until(() => form() && !previous.isConnected);
      assert.equal(form().elements.reason.value, fields.reason);
      assert.equal(form().elements.assignee_id.value, "");
    }
    assert.equal(form(second).elements.reason.value, "迴避保留");
    assert.equal(window.sessionStorage.length, 0);
    assert.equal(posts.length, 2);
  });
}

test("restored recusal requires fresh evidence and excludes an earlier assignment selection", async t => {
  const { form, refresh, model, button, posts, window } = await mount(t);
  fill(form(second), fields);
  choose(form(second).elements.assignee_id, person.staff_id);
  await refresh();
  await until(() => form(second));
  assert.equal(form(second).elements.assignee_id.value, "");
  button("迴避此件").click();
  assert.equal(posts.length, 1);
  const body = { action: "recuse", reason: fields.reason, evidence_id: id(50) };
  model.post = () => {
    const receipt = { ...second, revision: 2, assignee_id: null, allowed_actions: ["assign"],
      history: [{ ...body, actor_id: operator.actor_id, revision: 2, at,
        previous_assignee_id: operator.actor_id, assignee_id: null }] };
    model[path] = list(work, receipt);
    return Response.json(receipt);
  };
  fill(form(second), { evidence_id: body.evidence_id });
  button("迴避此件").click();
  await until(() => window.document.body.textContent.includes("迴避已記錄。") && form(second));
  assert.equal(form(second).elements.reason.value, "");
  assert.equal(posts.length, 2);
  assert.deepEqual(posts[1], { route: path + "/" + second.report_version_id + "/actions", version: '"1"', body });
  assert.equal(window.sessionStorage.length, 0);
});

test("discarding the shell draft on navigation clears both reasons without a command", async t => {
  const { form, window, posts } = await mount(t);
  const previous = form();
  fill(previous, fields);
  fill(form(second), { reason: "迴避" });
  let prompts = 0;
  window.confirm = () => { ++prompts; return false; };
  window.location.hash = "#/admin/access?return";
  await until(() => form() && !previous.isConnected);
  assert.equal(prompts, 1);
  assert.equal(form().elements.reason.value, "");
  assert.equal(form(second).elements.reason.value, "");
  assert.equal(posts.length, 0);
});
