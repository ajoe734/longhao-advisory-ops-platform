// Run after the admin build. The App, router, identity selector and native forms
// come from dist. Only HTTP is synthetic. No development server is needed.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { assessment, assessmentFields } from "./ux5-policy-fixture.mjs";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const path = "/materials/m1";
const scope = "model_signal_subscription";
const evidence = (id) => ({ asset_id: "asset-" + id, sha256: String(id).repeat(64), label: "合成附件" });
const revision = {
  revision: 1, revision_sha256: "a".repeat(64), state: "submitted", title: "合成素材",
  created_by: "maker", purpose: "event", audience: "members", channel: "event", source_ref: "event-1",
  content: "合成內文", content_evidence: evidence(0), service_scope: "existing_services", decisions: [],
  valid_from: "2025-01-01T00:00:00Z", valid_until: "2099-12-31T00:00:00Z",
};
const material = {
  id: "m1", tenant_id: "tenant", created_by: "maker", version: 2, versions: [revision],
  effective_revision: null, allowed_actions: ["decide_compliance_material"], uses: [], metrics_by_source: [],
};
const policy = {
  ...revision, ...assessment, service_scope: scope, document: "contract", change_summary: "合成修訂",
  document_evidence: evidence(0), training_evidence: evidence(8), filing_receipt: null, decision: null,
};
const line = { service_scope: scope, document: "contract", company_status: "TBD", versions: [policy] };
const board = { version: 2, allowed_actions: ["decide_compliance_policy"], lines: [line],
  service_gates: { items: [{ service_scope: scope, company_status: "TBD" }] } };
const fields = { decision: "approve", reason: "合成依據", evidence: "第一次附件" };
const receipt = { decision: "approve", reason: fields.reason, actor_id: "operator", evidence: evidence(1) };
const failure = status => new Response(null, { status, headers: { "X-Correlation-Id": "ref-" + status } });
async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, options = {}) {
  const { window } = new JSDOM(html, {
    url: "https://example.invalid/admin/?as=operator#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const actor = { key: "operator", actor_id: "operator", group: "合成", label: "合成人員",
    authorization: "synthetic-operator", roles: options.roles ?? ["compliance_supervisor"] };
  const other = { ...actor, key: "other", actor_id: "other", authorization: "synthetic-other", roles: ["sales"] };
  const posts = [], uploads = [], reads = [];
  const model = { [path]: material, "/policies": board,
    "/materials": { items: [{ id: "m1", title: revision.title, state: "submitted", latest_revision: 1 }], next_cursor: null },
    post: () => { throw new TypeError("lost response"); }, ...options };
  window.confirm = () => true;
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor, other] });
    const auth = init.headers.get("Authorization");
    if (auth !== actor.authorization) return failure(403);
    if (url === "/internal/platform/world/assets") {
      uploads.push(JSON.parse(init.body));
      if (model.upload) return model.upload();
      return Response.json(evidence(uploads.length), { status: 201 });
    }
    const route = url.replace("/api/v1/compliance", "");
    if (init.method === "POST") {
      const request = { route, auth, body: JSON.parse(init.body), version: init.headers.get("If-Match"),
        key: init.headers.get("Idempotency-Key") };
      posts.push(request);
      return model.post(request);
    }
    reads.push(route);
    const result = model[route];
    if (typeof result === "function") return result();
    return typeof result === "number" ? failure(result) : Response.json(result);
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = name => [...window.document.querySelectorAll("button")].find(b =>
    typeof name === "string" ? b.textContent === name : name.test(b.textContent));
  const click = async name => {
    await until(() => button(name));
    button(name).click();
  };
  const open = async () => {
    await click(options.policy ? "制度版本" : /^合成素材/);
    await until(() => find(".compliance-form"));
    for (const details of window.document.querySelectorAll("details:has(form)")) details.open = true;
  };
  const submit = (label, values = {}) => {
    const form = button(label).form;
    for (const [name, value] of Object.entries(values)) form.elements.namedItem(name).value = value;
    form.requestSubmit(button(label));
  };
  const text = () => find(".compliance-workspace").textContent;
  await until(() => button(/^合成素材/));
  if (!options.skipOpen) await open();
  return { window, button, click, open, find, submit, text, model, posts, uploads, reads };
}

for (const policy of [false, true]) {
  const route = policy ? "/policies" : path;
  const label = policy ? "提交制度覆核" : "提交覆核決定";
  test(label + " lost after commit, edits and a newer unrelated version cannot replace the command", async t => {
    const ui = await mount(t, { policy });
    const { submit, model, posts, uploads, click, find, text, button, reads } = ui;
    const original = model[route];
    const approvedRow = { ...line.versions[0], state: "approved" };
    model.post = () => {
      model[route] = policy
        ? { ...board, version: 3, allowed_actions: [], lines: [{ ...line, versions: [{ ...approvedRow, decision: receipt }] }] }
        : { ...material, version: 3, allowed_actions: [], effective_revision: 1,
          versions: [{ ...revision, state: "approved", decisions: [receipt] }] };
      throw new TypeError("lost after commit");
    };
    submit(label, fields);
    await until(() => find('[data-state="unknown"], .compliance-form [role="alert"]'));
    if (button(label)) submit(label, { ...fields, reason: "另一次編輯", evidence: "更改附件" });
    await delay(20);
    assert.equal(posts.length, 1, "editing an unknown command must not issue another POST");
    assert.equal(uploads.length, 1);
    assert.equal(posts[0].route, route + "/decisions");
    assert.equal(posts[0].auth, "synthetic-operator");
    assert.equal(posts[0].version, '"2"');
    assert.deepEqual(posts[0].body, { ...(policy ? { service_scope: scope, document: "contract" } : {}),
      decision: "approve", reason: fields.reason, revision: 1, revision_sha256: revision.revision_sha256,
      evidence_asset_id: "asset-1" });
    const committed = model[route];
    const unknown = () => find('[data-state="unknown"]')?.textContent.includes(posts[0].key);
    assert.ok(unknown());
    for (const next of [503, original, { ...original, version: 3 }]) {
      model[route] = next;
      const count = reads.length;
      await click("重新載入");
      await until(() => reads.slice(count).includes(route) && button("查詢原筆"));
      assert.ok(unknown());
      assert.doesNotMatch(text(), /已保存|原命令已確認|已查到相符/);
    }
    await click(policy ? "廣告與活動素材" : "制度版本");
    await until(() => !find('[data-state="unknown"]'));
    await click(policy ? "制度版本" : "廣告與活動素材");
    if (!policy) await click(/^合成素材/);
    await until(unknown);
    const wrong = { ...receipt, evidence: evidence(9) };
    model[route] = policy
      ? { ...committed, lines: [{ ...line, versions: [{ ...approvedRow, decision: wrong }] }] }
      : { ...committed, versions: [{ ...committed.versions[0], decisions: [wrong] }] };
    await click("重新載入");
    await until(() => text().includes("asset-9"));
    assert.ok(unknown());
    model[route] = committed;
    await click("重新載入");
    await until(() => text().includes("asset-1"));
    assert.ok(unknown());
    assert.doesNotMatch(text(), /原命令已確認|已查到相符/);
    assert.equal(posts.length, 1);
    assert.equal(uploads.length, 1);
  });

  test(label + " HTTP 412 requires comparison and explicit reapply before a fresh decision", async t => {
    const { model, button, submit, click, posts, find, text } = await mount(t, { policy });
    model.post = () => failure(412);
    model[route] = { ...model[route], version: 4 };
    submit(label, fields);
    await until(() => find('[data-state="changed"], .compliance-form [role="alert"]'));
    assert.ok(find('[data-state="changed"]'), "412 must read and compare the authorized version");
    assert.match(text(), /版本 .*2.*版本 .*4/);
    assert.equal(button("重新套入仍有效內容"), undefined);
    await click("比較差異");
    await click("重新套入仍有效內容");
    await until(() => !find('[data-state="changed"]'));
    assert.equal(posts.length, 1);
    assert.equal(find('[name="reason"]').value, fields.reason);
    assert.equal(find('[name="evidence"]').value, "");
    assert.notEqual(find('[name="decision"]').value, "approve");
    submit(label, { decision: "return", evidence: "新證據", ...(policy ? {} : { finding_0_location: "第 1 段", finding_0_comment: "合成要求" }) });
    await until(() => posts.length === 2);
    assert.equal(posts[1].version, '"4"');
    assert.notEqual(posts[1].key, posts[0].key);
    assert.equal(posts[1].body.evidence_asset_id, "asset-2");
    assert.equal(posts[1].body.decision, "return");
  });
}
for (const policy of [false, true]) {
  const route = policy ? "/policies" : path;
  const label = policy ? "提交制度覆核" : "提交覆核決定";
  test(label + " retry after a failed conflict read cannot restore across revisions or lost rights", async t => {
    const { model, button, submit, click, posts, find, text } = await mount(t, { policy });
    const original = model[route];
    model.post = () => failure(412);
    model[route] = 503;
    submit(label, fields);
    await until(() => text().includes("ref-503"));
    assert.equal(button("比較差異"), undefined);
    model[route] = original;
    await click("查詢原筆");
    await until(() => button(label));
    assert.equal(button("比較差異"), undefined);
    const newer = { ...(policy ? line.versions[0] : revision), revision: 2, revision_sha256: "c".repeat(64) };
    model[route] = policy
      ? { ...board, version: 6, lines: [{ ...line, versions: [policyRow(), newer] }] }
      : { ...material, version: 6, versions: [revision, newer] };
    function policyRow() { return { ...line.versions[0], state: "returned" }; }
    await click("查詢原筆");
    await click("比較差異");
    await until(() => button("捨棄原輸入，查看新版"));
    assert.equal(button("重新套入仍有效內容"), undefined);
    assert.equal(find('[name="reason"]').value, "");
    model[route] = { ...original, version: 7, allowed_actions: [] };
    await click("重新載入");
    await click("比較差異");
    await until(() => button("捨棄原輸入，查看新版"));
    assert.equal(button("重新套入仍有效內容"), undefined);
    assert.equal(button(label), undefined);
    model[route] = 403;
    await click("重新載入");
    await until(() => /無權|授權角色/.test(text()));
    assert.doesNotMatch(text(), /合成內文|合成修訂|合成依據|asset-|第一次附件/);
    assert.equal(find(".compliance-form"), null);
    assert.equal(posts.length, 1);
  });

  test(label + " unknown 503 stays isolated through a denied read and an identity switch", async t => {
    const { model, button, submit, click, posts, find, text, window, reads, uploads } = await mount(t, { policy });
    model.post = () => failure(503);
    submit(label, fields);
    await until(() => button("查詢原筆"));
    const [{ key }] = posts;
    assert.ok(text().includes(key) && text().includes("ref-503"));
    const original = model[route];
    model[route] = 403;
    await click("重新載入");
    await until(() => /無權|授權角色/.test(text()));
    assert.ok(!text().includes(key));
    assert.doesNotMatch(text(), /合成內文|合成修訂|asset-|第一次附件/);
    model[route] = original;
    await click("重新載入");
    if (!policy) await click(/^合成素材/);
    await until(() => button(label));
    assert.ok(!text().includes(key));
    assert.ok(!button("查詢原筆") && !button(label).matches(":disabled"));
    assert.equal(find('[name="reason"]').value, "");
    assert.equal(find('[name="evidence"]').value, "");
    const late = Promise.withResolvers();
    const before = reads.length;
    model[route] = () => late.promise;
    await click("重新載入");
    await until(() => reads.slice(before).includes(route) && find('[data-state="loading"]'));
    const select = find(".identity select");
    select.value = "other";
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
    await until(() => text().includes("無權"));
    late.resolve(Response.json(original));
    await delay(20);
    assert.ok(!text().includes(key));
    assert.doesNotMatch(text(), /合成內文|合成修訂|合成依據|asset-|第一次附件/);
    assert.equal(find(".compliance-form"), null);
    assert.equal(posts.length, 1);
    assert.equal(uploads.length, 1);
  });
}

test("even an exact use on a later GET cannot prove the original key", async t => {
  const approved = { ...revision, state: "approved", decisions: [{ ...receipt, evidence: evidence(7) }] };
  const view = { ...material, version: 3, versions: [approved], effective_revision: 1,
    approval_period: "in_period", allowed_actions: ["record_compliance_material_use", "revise_compliance_material"] };
  const { model, submit, button, posts, uploads, click, text, find, reads } = await mount(t, {
    [path]: view, roles: ["marketing"],
  });
  const label = "記錄 v1 合成使用";
  const usage = { placement: "synthetic-event", cost: "100", opportunities: "3", conversions: "1", evidence: "合成回執" };
  submit(label, usage);
  submit(label, usage);
  await until(() => button("查詢原筆"));
  const [{ body, version }] = posts;
  assert.equal(version, '"3"');
  assert.equal(body.evidence_asset_id, "asset-1");
  const record = { ...body, id: "use-1", policy_versions: [], source_ref: revision.source_ref, actor_id: "operator",
    evidence: evidence(1), approval_evidence: evidence(7), mode: "synthetic" };
  for (const changes of [{ cost_twd_cents: 99 }, { evidence: { ...evidence(1), sha256: "b".repeat(64) } }, {}]) {
    model[path] = { ...view, version: 4, uses: [{ ...record, ...changes }] };
    const before = reads.length;
    await click("重新載入");
    await until(() => reads.slice(before).includes(path) && text().includes("use-1"));
    assert.ok(find('[data-state="unknown"]')?.textContent.includes(posts[0].key));
    assert.ok(button(label).matches(":disabled"));
    submit(label, { ...usage, placement: "other" });
  }
  assert.equal(posts.length, 1);
  assert.equal(uploads.length, 1);
});

test("an appended withdrawal cannot resolve the original key when its form disappears", async t => {
  const approved = { ...revision, state: "approved", decisions: [{ ...receipt, evidence: evidence(4) }] };
  const view = { ...material, version: 3, versions: [approved], effective_revision: 1,
    allowed_actions: ["withdraw_compliance_material"] };
  const { model, submit, button, posts, click, text, uploads, find } = await mount(t, { [path]: view });
  submit("撤回核准版", { reason: fields.reason, evidence: "撤回證據" });
  await until(() => button("查詢原筆"));
  assert.equal(posts[0].body.decision, "withdraw");
  const withdrawn = { ...approved, state: "withdrawn" };
  model[path] = { ...material, version: 4, allowed_actions: [], versions: [withdrawn] };
  await click("重新載入");
  await until(() => text().includes("已撤回"));
  assert.equal(button("撤回核准版"), undefined);
  assert.ok(button("查詢原筆"));
  withdrawn.decisions = [...approved.decisions, { ...receipt, decision: "withdraw" }];
  await click("重新載入");
  await until(() => text().includes("asset-1"));
  assert.ok(find('[data-state="unknown"]')?.textContent.includes(posts[0].key));
  assert.equal(posts.length, 1);
  assert.equal(uploads.length, 1);
});

test("even the same policy, actor and all three attachments cannot confirm the proposal key", async t => {
  const empty = { ...line, versions: [] };
  const view = { ...board, lines: [empty], version: 1, owned_documents: ["contract"], allowed_actions: ["propose_compliance_policy"] };
  const { model, submit, click, posts, uploads, text, button, reads } = await mount(t, {
    policy: true, roles: ["compliance_reviewer"], "/policies": view,
  });
  const values = { ...assessmentFields, summary: "修訂", applicability: "適用", impact: "制度影響", filing_note: "送件依據",
    document: "文件", training: "訓練", filing: "回執" };
  submit("建立制度版本並送審", values);
  await until(() => button("查詢原筆"));
  assert.equal(uploads.length, 3);
  const [{ body }] = posts;
  assert.equal(body.filing_receipt_asset_id, "asset-3");
  const saved = { ...policy, ...body, created_by: "operator", document_evidence: evidence(1),
    training_evidence: evidence(2), filing_receipt: evidence(3) };
  for (const update of [{ created_by: "maker" }, { filing_receipt: null }, { training_evidence: evidence(9) }, {}]) {
    model["/policies"] = { ...view, version: 2, lines: [{ ...line, versions: [{ ...saved, ...update }] }] };
    const before = reads.length;
    await click("重新載入");
    await until(() => reads.slice(before).includes("/policies") && text().includes("制度影響"));
    assert.ok(button("查詢原筆") && text().includes(posts[0].key));
  }
  assert.equal(uploads.length, 3);
  assert.equal(posts.length, 1);
});

test("definite rejection and failed attachment do not create an unknown business command", async t => {
  const { model, submit, find, posts, text, uploads } = await mount(t, { upload: () => failure(503) });
  submit("提交覆核決定", fields);
  await until(() => text().includes("ref-503"));
  assert.equal(posts.length, 0);
  delete model.upload;
  model.post = () => failure(422);
  submit("提交覆核決定", fields);
  await until(() => text().includes("ref-422"));
  assert.equal(find('[data-state="unknown"]'), null);
  model.post = () => Response.json({ ...material, version: 3, allowed_actions: [], effective_revision: 1,
    versions: [{ ...revision, state: "approved", decisions: [{ ...receipt, evidence: evidence(3) }] }] });
  submit("提交覆核決定", fields);
  await until(() => text().includes("已保存法遵決定"));
  assert.notEqual(posts[0].key, posts[1].key);
  assert.equal(uploads.length, 3);
});

test("selecting a similar draft cannot resolve CREATE or a later unknown SUBMIT", async t => {
  const { model, submit, button, posts, click, text, find, uploads } = await mount(t, { roles: ["marketing"], skipOpen: true });
  const first = { ...revision, created_by: "operator", content_evidence: evidence(1), state: "draft", submitted_at: null,
    valid_from: "2025-12-31T16:00:00.000Z", valid_until: "2099-12-30T16:00:00.000Z" };
  const draft = { ...material, version: 1, created_by: "operator", versions: [first],
    allowed_actions: ["revise_compliance_material", "submit_compliance_material"] };
  const input = { title: first.title, purpose: first.purpose, audience: first.audience, channel: first.channel,
    service_scope: first.service_scope, content: first.content, source_ref: first.source_ref,
    valid_from: "2026-01-01T00:00", valid_until: "2099-12-31T00:00" };
  await click("新增素材");
  await until(() => button("建立素材草稿"));
  submit("建立素材草稿", input);
  await until(() => button("查詢原筆"));
  assert.equal(posts[0].version, null);
  assert.equal(posts[0].route, "/materials");
  await click("關閉新增表單");
  await click("重新載入");
  await until(() => button("查詢原筆"));
  await click("查詢原筆");
  await until(() => button("查詢原筆") && !text().includes("尚未查詢"));
  assert.ok(text().includes(posts[0].key));
  model[path] = { ...draft, versions: [{ ...first, content_evidence: evidence(9) }] };
  await click(/^合成素材/);
  await until(() => button("送審 v1"));
  await click("查詢原筆");
  await until(() => button("查詢原筆") && text().includes("asset-9"));
  assert.ok(text().includes(posts[0].key));
  model[path] = draft;
  await click("重新載入");
  await until(() => text().includes("asset-1") && text().includes(posts[0].key));
  find("details:has(form)").open = true;
  const revised = { ...first, revision: 2, revision_sha256: "d".repeat(64), content: "新版", content_evidence: evidence(2) };
  model[path] = { ...draft, version: 2, versions: [{ ...first, state: "superseded" }, revised] };
  model.post = () => Response.json(model[path]);
  submit("建立補正版", { ...input, content: "新版" });
  await until(() => button("送審 v2"));
  assert.equal(posts[1].version, '"1"');
  assert.equal(posts[1].route, path + "/versions");
  assert.notEqual(posts[1].key, posts[0].key);
  assert.equal(posts[1].body.content_asset_id, "asset-2");
  model.post = () => { throw new TypeError("lost response"); };
  await click("送審 v2");
  await until(() => posts.length === 3 && text().includes(posts[2].key));
  assert.equal(posts[2].version, '"2"');
  assert.deepEqual(posts[2].body, { revision: 2, revision_sha256: revised.revision_sha256 });
  assert.equal(uploads.length, 2);
  const sent = { ...revised, state: "submitted" };
  model[path] = { ...model[path], version: 3, allowed_actions: [], versions: [first, sent] };
  await click("重新載入");
  await until(() => text().includes("待法遵覆核") && text().includes(posts[2].key));
  assert.ok(!button("送審 v2"));
  sent.submitted_at = "2026-12-15T04:00:00Z";
  await click("重新載入");
  await until(() => text().includes(sent.submitted_at));
  assert.ok(text().includes(posts[0].key) && text().includes(posts[2].key));
  assert.equal(posts.length, 3);
  assert.equal(uploads.length, 2);
});

test("an in-flight decision stays with its material across navigation, even for identical inputs", async t => {
  const lost = Promise.withResolvers();
  const { posts, uploads, click, submit, button, text } = await mount(t, {
    "/materials": { items: ["m1", "m2"].map(id => ({ id, title: "合成素材" + id, state: "submitted", latest_revision: 1 })) },
    "/materials/m2": { ...material, id: "m2", versions: [{ ...revision, title: "合成第二筆" }] },
    post: req => req.route.startsWith(path + "/") ? lost.promise : failure(422),
  });
  submit("提交覆核決定", fields);
  await until(() => posts.length === 1);
  await click(/^合成素材m2/);
  await until(() => text().includes("合成第二筆"));
  lost.reject(new TypeError("response lost"));
  await delay(20);
  assert.equal(button("查詢原筆"), undefined);
  submit("提交覆核決定", fields);
  await until(() => text().includes("ref-422"));
  assert.equal(posts[1].route, "/materials/m2/decisions");
  assert.notEqual(posts[0].key, posts[1].key);
  await click(/^合成素材m1/);
  await until(() => button("查詢原筆"));
  assert.ok(text().includes(posts[0].key));
  assert.equal(uploads.length, 2);
});

test("switching identity during an evidence upload cannot start the old actor's POST", async t => {
  const upload = Promise.withResolvers();
  const { window, submit, find, posts, uploads, text } = await mount(t, { upload: () => upload.promise });
  submit("提交覆核決定", fields);
  await until(() => uploads.length === 1);
  const select = find(".identity select");
  select.value = "other";
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
  await until(() => text().includes("無權"));
  upload.resolve(Response.json(evidence(1), { status: 201 }));
  await delay(20);
  assert.equal(posts.length, 0);
  assert.doesNotMatch(text(), /合成內文|第一次附件|合成依據/);
});

test("缺核准期間或期間狀態時，舊操作清單不能開放新使用", async t => {
  const approved = { ...revision, state: "approved", decisions: [{ ...receipt, evidence: evidence(7) }] };
  const view = { ...material, version: 3, versions: [approved], effective_revision: 1,
    allowed_actions: ["record_compliance_material_use", "revise_compliance_material"] };
  const { model, button, posts, uploads, click, text } = await mount(t, { [path]: view, roles: ["marketing"] });
  const label = "記錄 v1 合成使用";
  assert.ok(!button(label));
  assert.match(text(), /有效期待核對/);
  model[path] = { ...view, approval_period: "in_period", versions: [{ ...approved, valid_until: undefined, title: "合成期間缺漏" }] };
  await click("重新載入");
  await until(() => text().includes("合成期間缺漏") && text().includes("核准期間資料不完整"));
  assert.ok(!button(label));
  assert.doesNotMatch(text(), /目前可用版/);
  model[path] = { ...view, approval_period: "in_period" };
  await click("重新載入");
  await until(() => button(label));
  assert.deepEqual([posts.length, uploads.length], [0, 0]);
});
