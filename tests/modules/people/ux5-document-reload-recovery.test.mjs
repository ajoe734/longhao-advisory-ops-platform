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

const directory = { items: [person], policy };
const detail = { staff: person, history: [initial], allowed_changes: ["transfer"], can_review: true, policy };
const queue = { items: [work], policy };
const roster = { tenant_id: work.tenant_id, items: [operator, other] };
const cases = [
  { label: "送出異動", values: proposal, path: staffPath + "/changes", revision: 3,
    body: { kind: "transfer", effective_at: "2026-12-15T00:00:00.000Z", details: { roles: ["analyst"] }, ...fields } },
  { label: "核准", values: { reason: fields.reason }, path: "/changes/" + initial.id + "/decision", revision: 1,
    body: { decision: "approve", reason: fields.reason } },
  { label: "改派", values: assignment, path: "/work-items/" + work.report_version_id + "/actions", revision: 1,
    body: { action: "assign", assignee_id: person.staff_id, ...fields } },
];

function tab(t) {
  const posts = [], reads = [];
  const model = { roster, "/staff": directory, [staffPath]: detail, "/work-items": queue, post: lost };
  let current;
  t.after(() => current?.close());

  function open() {
    const stored = current?.close() ?? {};
    const { window } = new JSDOM(html, {
      url: "https://example.invalid/admin/?as=operator#/admin/access", runScripts: "outside-only", pretendToBeVisual: true,
    });
    for (const [key, value] of Object.entries(stored)) window.sessionStorage.setItem(key, value);
    const snapshot = () => Object.fromEntries(Object.entries(window.sessionStorage));
    function close() {
      window.dispatchEvent(new window.Event("pagehide"));
      const saved = snapshot();
      window.close();
      return saved;
    }
    window.confirm = () => true;
    window.fetch = async (url, init = {}) => {
      if (url === "/health/ready") return Response.json({ modules: [] });
      const path = url === "/internal/platform/dev-identities" ? "roster" : url.replace("/api/v1/people", "");
      const headers = new Headers(init.headers);
      if (init.method === "POST") {
        const post = { path, key: headers.get("Idempotency-Key"), version: headers.get("If-Match"), body: init.body };
        posts.push(post);
        return model.post(post, headers.get("Authorization"), snapshot());
      }
      reads.push({ path, auth: headers.get("Authorization"), cache: init.cache });
      const value = model[path];
      assert.ok(value, path);
      return typeof value === "function" ? value(init) : typeof value === "number" ? failure(value) : Response.json(value);
    };
    window.eval(script);
    const find = selector => window.document.querySelector(selector);
    const button = label => [...window.document.querySelectorAll("button")].find(b => b.textContent === label);
    const text = () => find(".people-stack")?.textContent ?? "";
    function submit({ label, values }) {
      const control = button(label);
      const form = control.form;
      form.closest("details").open = true;
      for (const [name, value] of Object.entries(values)) {
        if (name === "roles") form.querySelector('[name="roles"][value="' + value + '"]').checked = true;
        else form.elements.namedItem(name).value = value;
      }
      assert.ok(form.checkValidity(), label);
      form.requestSubmit(control);
    }
    current = { window, button, find, text, submit, snapshot, close };
    return current;
  }

  async function send(item) {
    const page = open();
    await until(() => page.button(item.label));
    page.submit(item);
    await until(() => page.text().includes("結果未知"));
    return page;
  }
  return { posts, reads, model, open, send };
}

for (const item of cases) {
  test(item.label + " lost response, new document with an old snapshot keeps the exact original", async t => {
    const { send, open, posts } = tab(t);
    const first = await send(item);
    const original = posts[0];
    assert.match(original.key, /^people:.+/);
    assert.deepEqual(original, { path: item.path, key: original.key, version: '"' + item.revision + '"',
      body: JSON.stringify(item.body) });
    const saved = JSON.stringify(first.snapshot());
    const page = open();
    await until(() => page.button(item.label) || page.text().includes(original.key));
    if (page.button(item.label) && !page.button(item.label).disabled) page.submit(item);
    await delay(30);
    assert.equal(posts.length, 1, JSON.stringify(posts));
    assert.ok(page.text().includes(original.key));
    assert.ok(page.find('[data-state="unknown"]').textContent.includes("版本 " + item.revision));
    assert.ok(saved.includes(original.key));
    assert.ok(Object.values(page.snapshot()).some(value => Object.values(JSON.parse(value)).includes(original.body)));
    for (const secret of [operator.authorization, other.authorization, initial.reason, person.name, work.title,
      work.instruments[0], "allowed_actions", "allowed_changes", "eligible_assignees", "history", "can_review"]) {
      assert.ok(!saved.includes(secret), secret);
    }
  });
}
