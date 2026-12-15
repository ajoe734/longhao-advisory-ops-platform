// Run after the admin build. The App, router, identity selector and native forms
// come from dist. Only HTTP is synthetic. No development server is needed.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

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
};
const material = {
  id: "m1", tenant_id: "tenant", created_by: "maker", version: 2, versions: [revision],
  effective_revision: null, allowed_actions: ["decide_compliance_material"], uses: [], metrics_by_source: [],
};
const policy = {
  ...revision, service_scope: scope, document: "contract", change_summary: "合成修訂",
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
    let committed;
    model.post = request => {
      committed = policy
        ? { ...board, version: 3, allowed_actions: [], lines: [{ ...line, versions: [{ ...policyRow(), decision: receipt }] }] }
        : { ...material, version: 3, allowed_actions: [], effective_revision: 1,
          versions: [{ ...revision, state: "approved", decisions: [receipt] }] };
      throw new TypeError("lost after commit " + request.key);
    };
    function policyRow() { return { ...line.versions[0], state: "approved" }; }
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
    const unknown = () => find('[data-state="unknown"]')?.textContent.includes(posts[0].key);
    assert.ok(unknown());
    for (const next of [503, original, { ...original, version: 3 }]) {
      model[route] = next;
      const count = reads.length;
      await click("查詢原筆");
      await until(() => reads.length > count && button("查詢原筆"));
      assert.equal(reads.at(-1), route);
      assert.ok(unknown());
      assert.doesNotMatch(text(), /已保存|已查到相符/);
    }
    await click(policy ? "廣告與活動素材" : "制度版本");
    await until(() => !find('[data-state="unknown"]'));
    await click(policy ? "制度版本" : "廣告與活動素材");
    if (!policy) await click(/^合成素材/);
    await until(unknown);
    const wrong = { ...receipt, evidence: evidence(9) };
    model[route] = policy
      ? { ...committed, lines: [{ ...line, versions: [{ ...policyRow(), decision: wrong }] }] }
      : { ...committed, versions: [{ ...committed.versions[0], decisions: [wrong] }] };
    await click("查詢原筆");
    await until(() => text().includes("asset-9"));
    assert.ok(unknown());
    model[route] = committed;
    await click("查詢原筆");
    await until(() => text().includes("已查到相符"));
    assert.equal(find('[data-state="unknown"]'), null);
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
    submit(label, { decision: "return", evidence: "新證據" });
    await until(() => posts.length === 2);
    assert.equal(posts[1].version, '"4"');
    assert.notEqual(posts[1].key, posts[0].key);
    assert.equal(posts[1].body.evidence_asset_id, "asset-2");
    assert.equal(posts[1].body.decision, "return");
  });
}

for (const policy of [false, true]) {
  test((policy ? "制度" : "素材") + " reload after lost POST retains the original across failed, stale and newer GETs", async t => {
    const { submit, model, click, find, text, reads, posts, button } = await mount(t, { policy });
    const route = policy ? "/policies" : path;
    const original = model[route];
    submit(policy ? "提交制度覆核" : "提交覆核決定", fields);
    await until(() => find('[data-state="unknown"], .compliance-form [role="alert"]'));
    const pending = [];
    for (const snapshot of [503, original, { ...original, version: 5 }]) {
      model[route] = snapshot;
      const before = reads.filter(r => r === route).length;
      await click("重新載入");
      await until(() => reads.filter(r => r === route).length > before && !/載入(制度版本|版本與證據)中/.test(text()));
      await delay(10);
      pending.push(Boolean(button("查詢原筆") && text().includes(posts[0].key)));
    }
    assert.deepEqual(pending, [true, true, true]);
    assert.equal(posts.length, 1);
  });
}
