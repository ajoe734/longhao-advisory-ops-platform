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

const proposed = { ...initial, ...fields, id: id(10), maker_id: operator.actor_id };
const decided = { ...initial, state: "approved", revision: 2, checker_id: operator.actor_id,
  decided_at: at, decision_reason: fields.reason };
const assigned = { ...assignment, action: "assign", actor_id: operator.actor_id, revision: 2,
  previous_assignee_id: null, at };
const history = (rows, revision = 4) => ({ ...detail, staff: { ...person, revision }, history: rows });
const workHistory = (row, revision = 2) => ({ ...queue, items: [{
  ...work, revision, assignee_id: person.staff_id, history: [row],
}] });

for (const [item, route, snapshots, confirmed] of [
  [cases[0], staffPath, [
    history([initial, { ...proposed, maker_id: other.actor_id }]),
    history([initial, { ...proposed, reason: fields.reason + "乙" }]),
    history([initial, { ...proposed, details: { roles: ["sales"] } }]),
    history([initial, proposed, { ...proposed, id: id(11) }], 5),
    history([{ ...initial, id: id(12) }, proposed]),
    history([initial, proposed], 6),
  ], history([initial, proposed])],
  [cases[1], staffPath, [
    history([{ ...decided, checker_id: other.actor_id }]),
    history([initial, { ...decided, id: id(11) }], 5),
    history([{ ...decided, state: "returned" }]),
    history([decided], 3),
  ], history([decided])],
  [cases[2], "/work-items", [
    workHistory({ ...assigned, actor_id: other.actor_id }),
    workHistory({ ...assigned, previous_assignee_id: other.actor_id }),
    workHistory({ ...assigned, evidence_id: id(91) }),
    workHistory({ ...assigned, revision: 3 }, 3),
  ], workHistory(assigned)],
]) {
  test(item.label + " ignores ambiguous history across documents, clears only on attributable GET", async t => {
    const { send, open, posts, model } = tab(t);
    await send(item);
    for (const response of snapshots) {
      model[route] = response;
      const page = open();
      await until(() => page.text().includes(posts[0].key));
      assert.doesNotMatch(page.text(), /查到相符/);
      assert.ok(!page.button(item.label) || page.button(item.label).disabled);
      if (route === staffPath) {
        assert.ok(page.button("送出異動").disabled);
        if (page.button("退回")) assert.ok(page.button("退回").disabled);
      }
      // Even a synthetic submit event cannot start a second intention.
      const form = page.button(route === staffPath ? "送出異動" : item.label).form;
      form.dispatchEvent(new page.window.SubmitEvent("submit", {
        bubbles: true, cancelable: true, submitter: form.querySelector('[type="submit"]'),
      }));
      assert.equal(posts.length, 1);
    }
    model[route] = confirmed;
    const page = open();
    await until(() => page.text().includes("查到相符"));
    assert.deepEqual(page.snapshot(), {});
    assert.equal(posts.length, 1);
    const after = open();
    await until(() => after.button(route === staffPath ? "送出異動" : item.label));
    assert.doesNotMatch(after.text(), /查到相符|結果未知/);
    assert.equal(posts.length, 1);
  });

  test(item.label + " hides the record during a delayed read and after 403, then recovers with renewed authorization", async t => {
    const { send, open, posts, reads, model } = tab(t);
    const original = (await send(item)).snapshot();
    const wait = Promise.withResolvers();
    model[route] = () => wait.promise;
    reads.length = 0;
    const page = open();
    await until(() => reads.some(row => row.path === route));
    assert.ok(!page.text().includes(posts[0].key));
    assert.equal(page.button(item.label), undefined);
    wait.resolve(failure(403));
    await until(() => page.text().includes("需要授權角色"));
    assert.ok(!page.text().includes(posts[0].key));
    assert.ok(!page.text().includes(route === staffPath ? person.name : work.title));
    assert.equal(page.button(item.label), undefined);
    assert.deepEqual(page.snapshot(), original);
    const renewed = { ...operator, authorization: "synthetic-renewed" };
    model.roster = { ...roster, items: [renewed] };
    model[route] = route === staffPath ? detail : queue;
    const next = open();
    await until(() => next.text().includes(posts[0].key));
    for (const path of ["roster", route]) {
      assert.ok(reads.some(row => row.path === path && row.auth === renewed.authorization && row.cache === "no-store"));
    }
    assert.deepEqual(next.snapshot(), original);
    assert.equal(posts.length, 1);
  });
}

for (const change of ["actor", "tenant"]) {
  test("same menu key, different " + change + " can act independently and cannot consume either original", async t => {
    const { send, open, model, posts } = tab(t);
    const item = cases[0];
    await send(item);
    const tenant_id = change === "tenant" ? id(40) : roster.tenant_id;
    model.roster = { tenant_id, items: [change === "actor" ? { ...other, key: operator.key } : operator] };
    model["/work-items"] = { ...queue, items: [{ ...work, tenant_id }] };
    const page = open();
    await until(() => page.button(item.label));
    assert.ok(!page.text().includes(posts[0].key));
    page.submit(item);
    await until(() => page.text().includes("結果未知"));
    assert.equal(posts.length, 2);
    assert.notEqual(posts[0].key, posts[1].key);
    model.roster = roster;
    model["/work-items"] = queue;
    const back = open();
    await until(() => back.text().includes(posts[0].key));
    assert.ok(!back.text().includes(posts[1].key));
    assert.equal(Object.keys(back.snapshot()).length, 2);
    assert.ok(back.button(item.label).disabled);
  });
}

for (const direction of ["shell", "recheck"]) {
  test("stale " + direction + " roster cannot establish identity or discard a pending command", async t => {
    const { send, open, model, posts } = tab(t);
    const original = (await send(cases[0])).snapshot();
    const stale = { ...roster, items: [{ ...other, key: operator.key }] };
    model.roster = init => Response.json((init.cache === "no-store") === (direction === "recheck") ? stale : roster);
    model[staffPath] = history([initial, proposed]);
    const page = open();
    await until(() => page.text().includes("需要授權角色"));
    assert.ok(!page.text().includes(posts[0].key));
    assert.doesNotMatch(page.text(), /合成人員|合成原案|合成研究|查到相符/);
    assert.equal(page.button("送出異動"), undefined);
    assert.equal(page.button("改派"), undefined);
    assert.deepEqual(page.snapshot(), original);
    assert.equal(posts.length, 1);
  });
}

test("HR without research permissions needs a fresh, unique tenant and actor binding", async t => {
  const { model, open, posts, reads } = tab(t);
  const hr = { ...operator, roles: ["hr_operator"] };
  model.roster = { ...roster, items: [hr] };
  const first = open();
  await until(() => first.button("送出異動"));
  first.submit(cases[0]);
  await until(() => first.text().includes("結果未知"));
  for (const bad of [
    { items: [hr] },
    { ...roster, items: [hr, { ...other, authorization: hr.authorization }] },
    { ...roster, items: [hr, { ...other, actor_id: hr.actor_id }] },
    { ...roster, items: [{ ...hr, authorization: "synthetic-stale" }] },
  ]) {
    model.roster = init => Response.json(init.cache === "no-store" ? bad : { ...roster, items: [hr] });
    const page = open();
    await until(() => page.text().includes("需要授權角色"));
    assert.ok(!page.text().includes(posts[0].key));
    assert.equal(page.button("送出異動"), undefined);
  }
  model.roster = { ...roster, items: [hr] };
  const back = open();
  await until(() => back.text().includes(posts[0].key));
  assert.equal(reads.some(row => row.path === "/work-items"), false);
  assert.equal(posts.length, 1);
});

test("no POST without durable storage, and corrupt pending bytes never become editable", async t => {
  const { model, open, posts, send } = tab(t);
  const page = open();
  await until(() => page.button("送出異動"));
  page.window.Storage.prototype.setItem = () => { throw new Error("quota"); };
  page.submit(cases[0]);
  await until(() => page.text().includes("分頁儲存"));
  assert.equal(posts.length, 0);
  model.post = lost;
  const next = await send(cases[0]);
  const [key] = Object.keys(next.snapshot());
  next.window.sessionStorage.setItem(key, "{");
  const broken = open();
  await until(() => broken.text().includes("分頁儲存"));
  assert.equal(broken.button("送出異動"), undefined);
  assert.equal(broken.button("核准"), undefined);
  assert.equal(posts.length, 1);
});

for (const phase of ["post", "read", "roster"]) {
  test("pagehide fences a late " + phase + " before the new document reads the original", async t => {
    const { model, open, posts, reads, send } = tab(t);
    const wait = Promise.withResolvers();
    let snapshot, page;
    if (phase === "post") {
      model.post = (_, auth, stored) => {
        if (auth === operator.authorization) snapshot = stored;
        return wait.promise;
      };
      page = open();
      await until(() => page.button("送出異動"));
      page.submit(cases[0]);
      await until(() => posts.length === 1);
      assert.ok(JSON.stringify(snapshot).includes(posts[0].key), "envelope already present at fetch");
    } else {
      page = await send(cases[0]);
      snapshot = page.snapshot();
      const path = phase === "read" ? staffPath : "roster";
      model[staffPath] = history([initial, proposed]);
      model[path] = () => wait.promise;
      reads.length = 0;
      page.button("查詢原筆").click();
      await until(() => reads.some(row => row.path === path));
    }
    page.window.dispatchEvent(new page.window.Event("pagehide"));
    wait.resolve(phase === "post" ? Response.json(proposed, { status: 201 }) :
      Response.json(phase === "read" ? history([initial, proposed]) : roster));
    await delay(30);
    assert.deepEqual(page.snapshot(), snapshot);
    assert.doesNotMatch(page.text(), /異動已送出|查到相符/);
    model.roster = roster;
    model[staffPath] = detail;
    const next = open();
    await until(() => next.text().includes(posts[0].key));
    assert.ok(next.button("送出異動").disabled);
    assert.equal(posts.length, 1);
  });
}

test("destroying a document mid-assignment leaves the original locked even after the old POST returns", async t => {
  const { open, posts, model } = tab(t);
  const wait = Promise.withResolvers();
  model.post = () => wait.promise;
  const page = open();
  await until(() => page.button("改派"));
  page.submit(cases[2]);
  await until(() => posts.length === 1);
  const snapshot = page.snapshot();
  const next = open();
  await until(() => next.text().includes(posts[0].key));
  wait.resolve(Response.json(workHistory(assigned).items[0]));
  await delay(30);
  assert.deepEqual(next.snapshot(), snapshot);
  assert.ok(next.button("改派").disabled);
  assert.doesNotMatch(next.text(), /已記錄。|查到相符/);
  assert.equal(posts.length, 1);
});

test("a missing report stays pending without revealing its identifier in a new document", async t => {
  const { open, posts, send, model } = tab(t);
  const original = (await send(cases[2])).snapshot();
  model["/work-items"] = { policy, items: [] };
  const page = open();
  await until(() => page.text().includes("研究簽署待辦與沿革"));
  assert.match(page.text(), /仍待查/);
  assert.ok(!page.text().includes(posts[0].key));
  assert.ok(!page.text().includes(work.report_version_id));
  assert.deepEqual(page.snapshot(), original);
  model["/work-items"] = queue;
  page.button("查詢原筆").click();
  await until(() => page.text().includes(posts[0].key));
  assert.ok(page.button("改派").disabled);
  assert.equal(posts.length, 1);
});

test("a missing decision target hides the old ID and blocks another action against that staff member", async t => {
  const { open, posts, send, model } = tab(t);
  const original = (await send(cases[1])).snapshot();
  model[staffPath] = history([{ ...initial, id: id(25) }]);
  const page = open();
  await until(() => page.text().includes("仍待查") || page.text().includes("結果未知"));
  assert.ok(!page.text().includes(posts[0].key));
  assert.ok(!page.text().includes(initial.id));
  assert.deepEqual(page.snapshot(), original);
  for (const label of ["送出異動", "核准", "退回"]) assert.ok(!page.button(label) || page.button(label).disabled);
  model[staffPath] = detail;
  page.button("查詢原筆").click();
  await until(() => page.text().includes(posts[0].key));
  assert.ok(page.button("核准").disabled);
  assert.equal(posts.length, 1);
});

test("staff selection follows a pending subject through missing or reordered directories, never another staff history", async t => {
  const { open, posts, send, model } = tab(t);
  const second = { ...person, staff_id: id(33), name: "合成另一人" };
  const secondPath = "/staff/" + second.staff_id;
  const original = (await send(cases[0])).snapshot();
  model["/staff"] = { policy, items: [second] };
  model[secondPath] = { ...detail, staff: second, history: [] };
  const page = open();
  await until(() => page.text().includes("人員 ID " + second.staff_id));
  assert.match(page.text(), /仍待查/);
  assert.ok(!page.text().includes(posts[0].key));
  assert.equal(page.button("送出異動").disabled, false);
  assert.deepEqual(page.snapshot(), original);
  model["/staff"] = { policy, items: [second, person] };
  const next = open();
  await until(() => next.text().includes(posts[0].key));
  assert.ok(next.text().includes("人員 ID " + person.staff_id));
  assert.ok(next.button("送出異動").disabled);
  assert.equal(posts.length, 1);
});

test("a mismatched current assignee at the event version cannot prove a handoff", async t => {
  const { open, posts, send, model } = tab(t);
  const original = (await send(cases[2])).snapshot();
  const invalid = workHistory(assigned);
  invalid.items[0].assignee_id = other.actor_id;
  model["/work-items"] = invalid;
  const page = open();
  await until(() => page.text().includes("研究簽署待辦與沿革"));
  assert.ok(page.text().includes(posts[0].key));
  assert.deepEqual(page.snapshot(), original);
  assert.ok(page.button("改派").disabled);
  model["/work-items"] = workHistory(assigned);
  page.button("查詢原筆").click();
  await until(() => page.text().includes("查到相符"));
  assert.deepEqual(page.snapshot(), {});
  assert.equal(posts.length, 1);
});

test("credential reassignment and cached roles cannot restore the original even under the same menu key", async t => {
  const { open, send, model, posts } = tab(t);
  const original = (await send(cases[1])).snapshot();
  for (const change of [{ actor_id: other.actor_id }, { authorization: other.authorization },
    { roles: ["hr_operator"] }, { actor_type: "service" }]) {
    for (const staleShell of [true, false]) {
      const changed = { ...roster, items: [{ ...operator, ...change }] };
      model.roster = init => Response.json((init.cache === "no-store") === staleShell ? changed : roster);
      const page = open();
      await until(() => page.text().includes("需要授權角色"));
      assert.ok(!page.text().includes(posts[0].key));
      assert.equal(page.button("核准"), undefined);
      assert.deepEqual(page.snapshot(), original);
    }
  }
  assert.equal(posts.length, 1);
});

test("return and recusal retain their exact action and block opposite intents after reload", async t => {
  const { open, model, posts } = tab(t);
  model["/work-items"] = { ...queue, items: [{ ...work, assignee_id: operator.actor_id, allowed_actions: ["recuse", "assign"] }] };
  const page = open();
  await until(() => page.button("退回") && page.button("迴避此件"));
  page.submit({ label: "退回", values: { reason: "  合成退回  " } });
  page.submit({ label: "迴避此件", values: fields });
  await until(() => page.window.document.querySelectorAll('[data-state="unknown"]').length === 2);
  const next = open();
  await until(() => next.window.document.querySelectorAll('[data-state="unknown"]').length === 2);
  for (const label of ["核准", "退回", "改派", "迴避此件"]) assert.ok(next.button(label).disabled);
  assert.equal(posts.length, 2);
  assert.deepEqual(posts.map(post => post.body), [
    JSON.stringify({ decision: "return", reason: "  合成退回  " }),
    JSON.stringify({ action: "recuse", ...fields }),
  ]);
  const saved = Object.values(next.snapshot()).map(value => JSON.parse(value));
  for (const post of posts) {
    assert.ok(next.text().includes(post.key));
    assert.equal(saved.find(entry => entry.key === post.key).body, post.body);
  }
});

test("stale directory in either direction cannot independently prove the proposal", async t => {
  const { open, model, posts, send } = tab(t);
  const original = (await send(cases[0])).snapshot();
  for (const [listVersion, detailVersion] of [[4, 3], [3, 4]]) {
    model["/staff"] = { ...directory, items: [{ ...person, revision: listVersion }] };
    model[staffPath] = history([initial], detailVersion);
    const page = open();
    await until(() => page.text().includes(posts[0].key));
    assert.deepEqual(page.snapshot(), original);
    assert.ok(page.button("送出異動").disabled);
  }
  assert.equal(posts.length, 1);
});
