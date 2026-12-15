// Run after the admin build. Mount the real App, AccessScreen and PeopleWorkbench.
// Only fetch is replaced so we can lose or delay a response after a commit.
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
const proposal = { ...fields, effective_at: "2026-12-15T08:00", roles: "analyst" };
const assignment = { ...fields, assignee_id: person.staff_id };
const failure = status => new Response(null, { status });
const lost = () => { throw new TypeError("connection lost after commit"); };

async function until(predicate) {
  for (let i = 0; i < 150; ++i) {
    if (predicate()) return;
    await delay(10);
  }
  assert.fail(String(predicate));
}

async function mount(t) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/admin/access", runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const posts = [], reads = [], uploads = [];
  const model = {
    "/staff": { items: [person], policy },
    [staffPath]: { staff: person, history: [initial], allowed_changes: ["transfer", "departure"], can_review: true, policy },
    "/work-items": { items: [work], policy },
    post: lost,
  };
  window.confirm = () => true;
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [operator, other] });
    const auth = init.headers.get("Authorization");
    if (auth === other.authorization) return failure(403);
    if (url === "/internal/platform/world/assets") {
      uploads.push(auth);
      return model.upload ? model.upload() : Response.json({ asset_id: fields.evidence_id });
    }
    const route = url.replace("/api/v1/people", "");
    if (init.method === "POST") {
      const request = { auth, route, body: JSON.parse(init.body), key: init.headers.get("Idempotency-Key"),
        version: init.headers.get("If-Match") };
      posts.push(request);
      return model.post(request);
    }
    reads.push({ auth, route });
    const item = model[route];
    return typeof item === "function" ? item() : typeof item === "number" ? failure(item) : Response.json(item);
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll("button")].find(b => b.textContent === label);
  const text = () => find(".people-stack")?.textContent ?? "";
  const submit = (label, values = {}) => {
    const control = button(label);
    const form = control.form;
    form.closest("details").open = true;
    for (const [name, value] of Object.entries(values)) {
      if (name === "roles") form.querySelector(`[name=roles][value="${value}"]`).checked = true;
      else form.elements.namedItem(name).value = value;
    }
    assert.ok(form.checkValidity(), label);
    form.requestSubmit(control);
  };
  await until(() => button("送出異動") && button("改派") && button("核准"));
  return { window, posts, reads, uploads, model, find, button, text, submit };
}

const cases = [
  { label: "送出異動", values: proposal, route: staffPath, path: staffPath + "/changes", version: '"3"',
    body: { ...fields, kind: "transfer", details: { roles: ["analyst"] }, effective_at: "2026-12-15T00:00:00.000Z" },
    committed: original => ({ ...original, staff: { ...person, revision: 4 }, history: [...original.history,
      { ...initial, id: id(10), maker_id: operator.actor_id, ...fields }] }) },
  { label: "改派", values: assignment, route: "/work-items", path: "/work-items/" + work.report_version_id + "/actions",
    version: '"1"', body: { ...assignment, action: "assign" },
    committed: original => ({ ...original, items: [{ ...work, revision: 2, assignee_id: person.staff_id,
      eligible_assignees: [], history: [{ ...assignment, action: "assign", actor_id: operator.actor_id, revision: 2,
        previous_assignee_id: null, at }] }] }) },
];

for (const { label, values, body, path, version, route, committed } of cases) {
  test(label + " lost after commit locks edits and checks the authorized original", async t => {
    const { posts, model, reads, submit, button, find, text } = await mount(t);
    model.post = () => {
      model[route] = committed(model[route]);
      return lost();
    };
    submit(label, values);
    await until(() => find('[data-state="unknown"], .people-stack [role="alert"]'));
    if (button(label)) submit(label, { ...values, reason: "編輯後另送" });
    await delay(20);
    assert.equal(posts.length, 1, "edited input must not start a second command");
    assert.deepEqual(posts[0], { auth: operator.authorization, body, route: path, version, key: posts[0].key });
    assert.match(posts[0].key, /^people:.+/);
    assert.ok(find('[data-state="unknown"]').textContent.includes(posts[0].key));
    button("查詢原筆").click();
    await until(() => text().includes("查到相符"));
    assert.ok(reads.some(row => row.route === route && row.auth === operator.authorization));
    assert.equal(posts.length, 1);
    assert.equal(find('[data-state="unknown"]'), null);
  });

  test(label + " same-turn submit acquires the lock before React rerenders", async t => {
    const { model, submit, posts } = await mount(t);
    const wait = Promise.withResolvers();
    model.post = () => wait.promise;
    submit(label, values);
    submit(label, values);
    wait.resolve(failure(503));
    await delay(20);
    assert.equal(posts.length, 1, "only one POST in the same turn");
  });

  test(label + " reload at a newer revision cannot release an unverified command", async t => {
    const { model, submit, posts, button, find, text } = await mount(t);
    model.post = () => {
      const next = committed(model[route]);
      if (next.staff) next.history[1].maker_id = other.actor_id;
      else next.items[0].history[0].actor_id = other.actor_id;
      model[route] = next;
      return lost();
    };
    submit(label, values);
    await until(() => find('[data-state="unknown"], .people-stack [role="alert"]'));
    (button("查詢原筆") ?? button("重新載入")).click();
    await until(() => text().includes(route === staffPath ? "版本 4" : "待辦異動歷史"));
    if (button(label)) submit(label, { ...values, reason: "換版後另送" });
    await delay(20);
    assert.equal(posts.length, 1, "another actor's change must not enable a fresh command");
    assert.ok(find('[data-state="unknown"]').textContent.includes(posts[0].key));
    assert.doesNotMatch(text(), /查到相符|已送出|已記錄。/);
  });
}
