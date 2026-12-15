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

async function mount(t, overrides = {}) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/admin/access", runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const posts = [], reads = [], uploads = [];
  const model = {
    "/staff": { items: [person], policy },
    [staffPath]: { staff: person, history: [initial], allowed_changes: ["transfer", "departure"], can_review: true, policy },
    "/work-items": { items: [work], policy },
    post: lost, ...overrides,
  };
  window.confirm = () => true;
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [operator, other] });
    const auth = init.headers.get("Authorization");
    if (auth === other.authorization && !model.allowOther) return failure(403);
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

async function lookup(ui, route, response) {
  const count = ui.reads.length;
  ui.model[route] = response;
  ui.button("查詢原筆").click();
  await until(() => ui.reads.length > count && !ui.text().includes("正在載入"));
  assert.ok(ui.reads.slice(count).some(row => row.route === route && row.auth === operator.authorization));
}

for (const { label, values, route, committed } of cases) {
  test(label + " 412 compares exact versions before explicitly restoring valid fields", async t => {
    const ui = await mount(t);
    const { model, button, text, posts, submit } = ui;
    const old = model[route];
    const staff = route === staffPath;
    const newer = staff
      ? { ...old, staff: { ...person, roles: ["sales"], revision: 4 } }
      : { ...old, items: [{ ...work, assignee_id: id(12), revision: 2 }] };
    model.post = () => failure(412);
    submit(label, values);
    await until(() => text().includes("尚未取得可比較"));
    assert.equal(button(label), undefined);
    await lookup(ui, route, 503);
    assert.match(text(), /原筆讀取失敗/);
    await lookup(ui, route, newer);
    assert.match(text(), staff ? /您看的版本 3・目前版本 4/ : /您看的版本 1・目前版本 2/);
    assert.equal(button("重新套入仍有效內容"), undefined);
    button("比較差異").click();
    await until(() => button("重新套入仍有效內容"));
    assert.ok(text().includes(staff ? "sales" : id(12)));
    assert.ok(text().includes(fields.reason) && text().includes(fields.evidence_id));
    button("重新套入仍有效內容").click();
    await until(() => button(label));
    const inputs = button(label).form.elements;
    assert.equal(inputs.namedItem("reason").value, fields.reason);
    assert.equal(inputs.namedItem("evidence_id").value, "");
    if (staff) {
      assert.equal(inputs.namedItem("effective_at").value, proposal.effective_at);
      assert.ok(button(label).form.querySelector("[name=roles][value=analyst]").checked);
    } else assert.equal(inputs.namedItem("assignee_id").value, person.staff_id);
    assert.equal(posts.length, 1);
    model.post = () => failure(422);
    submit(label, { evidence_id: id(11) });
    await until(() => text().includes("人員作業無法完成"));
    assert.equal(posts.length, 2);
    assert.equal(posts[1].version, staff ? '"4"' : '"2"');
    assert.notEqual(posts[1].key, posts[0].key);
    assert.deepEqual(posts[1].body, { ...posts[0].body, evidence_id: id(11) });
    assert.doesNotMatch(text(), /已記錄。|已送出|查到相符|結果未知/);
  });

  test(label + " no reapply after losing the action or eligible assignee", async t => {
    const { submit, model, button, text, posts } = await mount(t);
    model.post = () => {
      const next = committed(model[route]);
      if (next.staff) next.allowed_changes = ["departure"];
      model[route] = next;
      return failure(412);
    };
    submit(label, values);
    await until(() => button("比較差異"));
    button("比較差異").click();
    await until(() => text().includes("不允許套回"));
    assert.equal(button("重新套入仍有效內容"), undefined);
    assert.doesNotMatch(text(), /原草稿理由/);
    button("捨棄原輸入，查看新版").click();
    await until(() => !button("比較差異"));
    assert.equal(posts.length, 1);
    assert.equal(button(label)?.form.elements.namedItem("reason").value, "");
  });

  test(label + " read failures, stale data and mismatched evidence stay unknown through remount", async t => {
    const ui = await mount(t);
    const { model, posts, submit, text, window, reads } = ui;
    const original = model[route];
    model.post = () => failure(503);
    submit(label, values);
    await until(() => text().includes("結果未知"));
    const count = reads.length;
    window.location.hash = "#/admin/access?return";
    await until(() => reads.length > count && text().includes(posts[0].key));
    const wrongEvidence = committed(original);
    const wrongTarget = committed(original);
    const later = committed(original);
    if (wrongEvidence.staff) {
      wrongEvidence.history[1].evidence_id = id(90);
      wrongTarget.history[1].details = { roles: ["sales"] };
      later.staff.revision += 1;
    } else {
      wrongEvidence.items[0].history[0].evidence_id = id(90);
      wrongTarget.items[0].history[0].assignee_id = id(91);
      later.items[0].revision = 3;
      later.items[0].history[0].revision = 3;
    }
    for (const response of [503, original, wrongEvidence, wrongTarget, later]) {
      await lookup(ui, route, response);
      assert.ok(text().includes(posts[0].key));
      assert.doesNotMatch(text(), /查到相符|已記錄。|已送出/);
    }
    await lookup(ui, route, committed(original));
    await until(() => text().includes("查到相符"));
    assert.equal(posts.length, 1);
  });

  test(label + " authorized successful POSTs must carry matching receipts", async t => {
    const { submit, model, text, posts } = await mount(t);
    model.post = () => {
      model[route] = committed(model[route]);
      return route === staffPath ? Response.json(model[route].history[1], { status: 201 })
        : Response.json(model[route].items[0]);
    };
    submit(label, values);
    await until(() => text().includes(route === staffPath ? "異動已送出" : "改派已記錄。"));
    assert.equal(posts.length, 1);
    assert.doesNotMatch(text(), /結果未知/);
  });

  test(label + " denied original read removes evidence and stale actions", async t => {
    const ui = await mount(t);
    const { submit, text, posts, button, window } = ui;
    submit(label, values);
    await until(() => text().includes("結果未知"));
    await lookup(ui, route, route === staffPath ? 403 : 404);
    assert.ok(text().includes("需要授權角色"));
    assert.ok(!text().includes(posts[0].key));
    assert.ok(!text().includes(route === staffPath ? initial.evidence_id : work.title));
    assert.equal(button(label), undefined);
    assert.ok(![...window.document.querySelectorAll("input")].some(input => Object.values(fields).includes(input.value)));
    assert.equal(posts.length, 1);
  });
}

test("decision requires the original change, checker, evidence, reason and exact next revision", async t => {
  const ui = await mount(t);
  const { model, submit, text, posts } = ui;
  const original = model[staffPath];
  submit("核准", { reason: fields.reason });
  submit("退回", { reason: "改為退回" });
  await until(() => text().includes("結果未知"));
  const row = { ...initial, state: "approved", revision: 2, checker_id: operator.actor_id, decided_at: at, decision_reason: fields.reason };
  assert.equal(posts[0].route, "/changes/" + initial.id + "/decision");
  assert.equal(posts[0].version, '"1"');
  assert.deepEqual(posts[0].body, { decision: "approve", reason: fields.reason });
  for (const diff of [{ checker_id: other.actor_id }, { id: id(11) }, { decision_reason: "其他" }, { revision: 3 },
    { state: "returned" }, { evidence_id: id(13) }, {}]) {
    await lookup(ui, staffPath, { ...original, staff: { ...person, revision: 4 }, history: [{ ...row, ...diff }] });
    if (Object.keys(diff).length) {
      assert.ok(text().includes(posts[0].key));
      assert.doesNotMatch(text(), /核准已記錄|查到相符/);
    }
  }
  await until(() => text().includes("查到相符"));
  assert.equal(posts.length, 1);
});

test("412 on a decision compares change versions and cannot override a completed review", async t => {
  const { submit, model, button, text, posts } = await mount(t);
  model.post = () => {
    model[staffPath] = { ...model[staffPath], staff: { ...person, revision: 4 },
      history: [{ ...initial, state: "approved", revision: 2, checker_id: other.actor_id, decided_at: at, decision_reason: fields.reason }] };
    return failure(412);
  };
  submit("核准", { reason: fields.reason });
  await until(() => button("比較差異"));
  assert.match(text(), /您看的版本 1・目前版本 2/);
  button("比較差異").click();
  await until(() => text().includes("不允許套回"));
  assert.equal(button("重新套入仍有效內容"), undefined);
  assert.equal(button("核准"), undefined);
  assert.equal(posts.length, 1);
  assert.doesNotMatch(text(), /核准已記錄|查到相符/);
});

test("recusal can be located after a further reassignment, but never by title or state alone", async t => {
  const mine = { ...work, assignee_id: operator.actor_id, allowed_actions: ["recuse", "assign"] };
  const ui = await mount(t, { "/work-items": { items: [mine], policy } });
  const { submit, posts, text } = ui;
  submit("迴避此件", fields);
  await until(() => text().includes("結果未知"));
  assert.deepEqual(posts[0].body, { ...fields, action: "recuse" });
  const row = { ...fields, actor_id: operator.actor_id, action: "recuse", at, revision: 2,
    previous_assignee_id: operator.actor_id, assignee_id: null };
  const next = { ...work, revision: 3, assignee_id: person.staff_id, history: [row, {
    ...assignment, actor_id: other.actor_id, action: "assign", at, revision: 3, previous_assignee_id: null }] };
  await lookup(ui, "/work-items", { policy, items: [{ ...next, report_version_id: id(80) }] });
  assert.match(text(), /仍待查/);
  await lookup(ui, "/work-items", { policy, items: [next] });
  await until(() => text().includes("查到相符"));
  assert.equal(posts.length, 1);
});

test("switching staff preserves each original while an unrelated proposal can proceed", async t => {
  const second = { ...person, staff_id: id(15), name: "合成第二位" };
  const { submit, posts, text, find, window, button } = await mount(t, {
    "/staff": { items: [person, second], policy },
    ["/staff/" + second.staff_id]: { staff: second, history: [], allowed_changes: ["transfer"], can_review: false, policy },
  });
  function select(id) {
    const input = find(".people-stack > label select");
    input.value = id;
    input.dispatchEvent(new window.Event("change", { bubbles: true }));
  }
  submit("送出異動", proposal);
  await until(() => text().includes("結果未知"));
  select(second.staff_id);
  await until(() => text().includes("人員 ID " + second.staff_id));
  assert.ok(!text().includes(posts[0].key));
  submit("送出異動", proposal);
  await until(() => text().includes("結果未知"));
  assert.notEqual(posts[1].key, posts[0].key);
  assert.equal(posts[1].route, "/staff/" + second.staff_id + "/changes");
  select(person.staff_id);
  await until(() => text().includes(posts[0].key));
  assert.ok(button("送出異動").disabled);
  assert.ok(!text().includes(posts[1].key));
  assert.equal(posts.length, 2);
});

for (const phase of ["evidence", "post", "lookup"]) {
  test("switch identity during delayed " + phase + " isolates the previous response", async t => {
    const ui = await mount(t, { allowOther: true });
    const { submit, posts, model, text, find, window, button, reads, uploads } = ui;
    const pending = Promise.withResolvers();
    const next = cases[0].committed(model[staffPath]);
    if (phase === "evidence") {
      model.upload = () => pending.promise;
      button("建立合成證據").click();
      await until(() => uploads.length === 1);
    } else {
      if (phase === "post") model.post = () => pending.promise;
      submit("送出異動", proposal);
      if (phase === "lookup") {
        await until(() => text().includes("結果未知"));
        model[staffPath] = () => pending.promise;
        const count = reads.length;
        button("查詢原筆").click();
        await until(() => reads.length > count);
      }
    }
    model[staffPath] = { staff: person, history: [], allowed_changes: ["transfer"], can_review: false, policy };
    const picker = find(".identity select");
    picker.value = other.key;
    picker.dispatchEvent(new window.Event("change", { bubbles: true }));
    await until(() => reads.some(r => r.auth === other.authorization && r.route === staffPath) && button("送出異動"));
    const count = reads.length;
    pending.resolve(phase === "post" ? Response.json(next.history[1], { status: 201 }) :
      Response.json(phase === "lookup" ? next : { asset_id: fields.evidence_id }));
    await delay(40);
    assert.equal(reads.length, count);
    assert.doesNotMatch(text(), /原案|原理由|已送出|查到相符|結果未知/);
    assert.equal(button("送出異動").form.elements.namedItem("evidence_id").value, "");
    assert.equal(button("送出異動").form.elements.namedItem("reason").value, "");
    assert.equal(posts.length, phase === "evidence" ? 0 : 1);
    model.post = lost;
    submit("送出異動", proposal);
    await until(() => text().includes("結果未知"));
    assert.equal(posts.at(-1).auth, other.authorization);
    if (posts.length > 1) assert.notEqual(posts[0].key, posts[1].key);
  });
}

test("wrong staff response cannot confirm or display another subject's data", async t => {
  const ui = await mount(t);
  const { model, submit, text, posts } = ui;
  const next = cases[0].committed(model[staffPath]);
  submit("送出異動", proposal);
  await until(() => text().includes("結果未知"));
  await lookup(ui, staffPath, { ...next, staff: { ...next.staff, staff_id: id(37), name: "錯誤人員" } });
  assert.ok(text().includes(posts[0].key));
  assert.doesNotMatch(text(), /查到相符|錯誤人員/);
  await lookup(ui, staffPath, next);
  await until(() => text().includes("查到相符"));
  assert.equal(posts.length, 1);
});

test("wrong tenant or incomplete work history cannot release a lost assignment", async t => {
  const ui = await mount(t);
  const { model, submit, text, posts } = ui;
  const next = cases[1].committed(model["/work-items"]);
  submit("改派", assignment);
  await until(() => text().includes("結果未知"));
  for (const diff of [{ tenant_id: id(37), title: "錯誤租戶" }, { history: null }]) {
    await lookup(ui, "/work-items", { policy, items: [{ ...next.items[0], ...diff }] });
    assert.ok(text().includes(posts[0].key));
    assert.doesNotMatch(text(), /查到相符|錯誤租戶/);
  }
  await lookup(ui, "/work-items", next);
  await until(() => text().includes("查到相符"));
  assert.equal(posts.length, 1);
});

test("denied POST removes the stale staff selection as well as the draft", async t => {
  const { model, text, submit, button, find } = await mount(t);
  model.post = () => failure(401);
  submit("送出異動", proposal);
  await until(() => text().includes("需要授權角色"));
  assert.doesNotMatch(text(), /合成人員|合成原案|合成原理由|已送出|查到相符/);
  assert.equal(button("送出異動"), undefined);
  assert.equal(find(".people-stack > label select"), null);
});

test("unverified 2xx and missing originals are never success receipts", async t => {
  const ui = await mount(t);
  const { model, submit, text, posts } = ui;
  const earlier = model[staffPath];
  model.post = () => Response.json({ ...initial, maker_id: other.actor_id }, { status: 201 });
  submit("送出異動", proposal);
  await until(() => text().includes("結果未知"));
  await lookup(ui, staffPath, { ...earlier, staff: { ...person, revision: 4 } });
  assert.ok(text().includes(posts[0].key));
  assert.doesNotMatch(text(), /已送出|查到相符/);
});

test("a confirmed second report does not report success against the first pending report", async t => {
  const second = { ...work, report_version_id: id(30), title: "第二份合成研究" };
  const list = { items: [work, second], policy };
  const { model, submit, window, text, posts } = await mount(t, { "/work-items": list });
  submit("改派", assignment);
  await until(() => text().includes("結果未知"));
  const confirmed = { ...cases[1].committed(list).items[0], report_version_id: second.report_version_id, title: second.title };
  model.post = () => {
    model["/work-items"] = { items: [work, confirmed], policy };
    return Response.json(confirmed);
  };
  const rows = () => window.document.querySelectorAll(".people-work");
  const form = rows()[1].querySelector("form");
  form.closest("details").open = true;
  for (const [name, value] of Object.entries(assignment)) form.elements.namedItem(name).value = value;
  form.requestSubmit(form.querySelector('[value="assign"]'));
  await until(() => text().includes("改派已記錄。"));
  assert.equal(posts.length, 2);
  assert.ok(rows()[0].textContent.includes(posts[0].key));
  assert.doesNotMatch(rows()[0].textContent, /已記錄。|查到相符/);
  assert.match(rows()[1].textContent, /改派已記錄。/);
  assert.ok(rows()[0].querySelector('[value="assign"]').disabled);
});
