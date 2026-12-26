// Exercise the built App, identity selector, router and actual withdrawal form.
// Only the HTTP boundary is synthetic. Run after npm run build --prefix apps/admin.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { isReview, materialUrl, reviewOf } from "./ux5-usage-review-fixture.mjs";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const api = "/api/v1/compliance/materials";
const action = "withdraw_compliance_material";
const asset = (id, digit) => ({ asset_id: id, sha256: digit.repeat(64), label: "合成附件" });
const approval = { decision: "approve", actor_id: "reviewer", at: "2026-12-01T00:00:00Z",
  reason: "合成核准", evidence: asset("approval-2", "2") };
const approved = {
  revision: 2, revision_sha256: "b".repeat(64), state: "approved", title: "有效素材",
  purpose: "advertisement", audience: "members", channel: "website", source_ref: "campaign-shared",
  service_scope: "existing_services", content: "合成內文", content_evidence: asset("content", "0"),
  created_by: "maker", decisions: [approval],
};
const old = { ...approved, revision: 1, revision_sha256: "a".repeat(64), state: "superseded",
  title: "前版", channel: "email", decisions: [{ ...approval, evidence: asset("approval-1", "1") }] };
const draft = { ...approved, revision: 3, revision_sha256: "c".repeat(64), state: "draft", title: "修訂中", decisions: [] };
function use(row, placement, cost, digit) {
  return {
    id: "use-" + placement, placement_ref: placement, cost_twd_cents: cost, used_at: "2026-12-02T01:30:00Z",
    revision: row.revision, revision_sha256: row.revision_sha256, purpose: row.purpose, audience: row.audience,
    channel: row.channel, source_ref: row.source_ref, actor_id: "maker", mode: "synthetic",
    evidence: asset("snapshot-" + placement, digit), approval_evidence: row.decisions[0].evidence,
    opportunities: 0, conversions: 0, policy_versions: [],
  };
}
const previous = use(old, "previous-mail", 9100, "3");
const banner = use(approved, "home-banner", 1234, "4");
const footer = use(approved, "site-footer", 567, "5");
const other = use(approved, "other-material", 9900, "6");
function material(id, uses) {
  return {
    id, version: 7 + uses.length, tenant_id: "tenant", created_by: "maker", versions: [old, approved, draft],
    effective_revision: 2, allowed_actions: [action], uses,
    metrics_by_source: uses.length ? [{ source_ref: approved.source_ref, uses: uses.length,
      first_used_at: uses[0].used_at, last_used_at: uses.at(-1).used_at,
      cost_twd_cents: uses.reduce((sum, row) => sum + row.cost_twd_cents, 0),
      conversions: 0, opportunities: 0, conversion_rate_bps: null, cost_per_conversion_twd_cents: null }] : [],
  };
}
const withdrawal = { decision: "withdraw", reason: "合成撤回原因", actor_id: "supervisor",
  at: "2026-12-03T00:00:00Z", evidence: asset("withdrawal-proof", "7") };
function withdrawn(view) {
  const row = { ...approved, state: "withdrawn", decisions: [approval, withdrawal] };
  return { ...view, version: view.version + 1, versions: [old, row, draft], effective_revision: null, allowed_actions: [] };
}

async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}
const failure = status => new Response(null, { status, headers: { "X-Correlation-Id": "ref-" + status } });

async function mount(t, first = material("m1", [previous, banner, footer])) {
  const { window } = new JSDOM(html, { url: "https://example.invalid/admin/?as=supervisor#/compliance",
    runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => window.close());
  const actor = { key: "supervisor", actor_id: "supervisor", group: "合成", label: "主管",
    authorization: "synthetic-supervisor", roles: ["compliance_supervisor"] };
  const auditor = { ...actor, key: "audit", actor_id: "audit", label: "稽核",
    authorization: "synthetic-audit", roles: ["internal_auditor"] };
  const posts = [], uploads = [];
  const model = { m1: first, m2: material("m2", [other]), decide: () => {
    model.m1 = withdrawn(model.m1);
    return Response.json(model.m1);
  } };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M14", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor, auditor] });
    const auth = init.headers.get("Authorization");
    if (auth === auditor.authorization && url === api) return Response.json({ items: [], next_cursor: null });
    if (auth !== actor.authorization) return failure(403);
    if (url === "/internal/platform/world/assets") {
      uploads.push(JSON.parse(init.body));
      return Response.json(withdrawal.evidence, { status: 201 });
    }
    if (init.method === "POST") {
      posts.push({ url, auth, key: init.headers.get("Idempotency-Key"), version: init.headers.get("If-Match"),
        body: JSON.parse(init.body) });
      return model.decide();
    }
    if (url === api) return Response.json({ items: ["m1", "m2"].map(id =>
      ({ id, title: "素材 " + id, latest_revision: 3, state: "draft",
        effective_revision: model[id].versions ? model[id].effective_revision : 2 })), next_cursor: null });
    const source = materialUrl(url);
    let result = source === api + "/m1" ? model.m1 : source === api + "/m2" ? model.m2 : 404;
    if (isReview(url)) result = model.review?.() ?? (typeof result === "function" ? 503 : reviewOf(result, source.slice(-2)));
    if (typeof result === "function") return result();
    return typeof result === "number" ? failure(result) : Response.json(result);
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
  const form = () => button("撤回核准版")?.form;
  const submit = () => {
    form().elements.namedItem("reason").value = withdrawal.reason;
    form().elements.namedItem("evidence").value = "合成撤回證據";
    button("撤回核准版").click();
  };
  await click(/^素材 m1/);
  return { window, model, posts, uploads, find, text, button, click, form, submit };
}

test("withdraw the effective revision only, keeping all historical uses and source costs", async t => {
  const { click, form, text, posts, uploads, submit } = await mount(t);
  await until(form);
  await click(/^素材 m2/);
  await until(() => text().includes(other.id));
  assert.ok(form().textContent.includes(other.placement_ref), "the selected material's use must precede submission");
  assert.ok(!text().includes(banner.id));
  await click(/^素材 m1/);
  await until(() => text().includes(banner.id));
  const impact = form().textContent;
  for (const value of ["m1", "有效素材", "v2", approved.revision_sha256, "網站", approved.source_ref,
    "NT$ 12.34", "NT$ 5.67", "2 筆", "NT$ 18.01", "使用證據", "核准證據"]) {
    assert.ok(impact.includes(value), value);
  }
  for (const row of [banner, footer]) {
    for (const value of [row.id, row.placement_ref, row.used_at, row.evidence.asset_id, row.evidence.sha256,
      row.approval_evidence.asset_id, row.approval_evidence.sha256]) assert.ok(impact.includes(value), value);
  }
  assert.doesNotMatch(impact, /previous-mail|other-material|修訂中|approval-1|109\.01|91\.00/);
  assert.match(impact, /內部撤回不會停止通路/);
  assert.match(impact, /其他版次另有 1 個使用位置/);
  assert.equal(uploads.length, 0);
  assert.equal(posts.length, 0);
  submit();
  await until(() => !form() && text().includes(withdrawal.evidence.asset_id));
  assert.equal(posts.length, 1);
  assert.equal(uploads.length, 1);
  assert.equal(posts[0].url, api + "/m1/decisions");
  assert.equal(posts[0].auth, "synthetic-supervisor");
  assert.equal(posts[0].version, '"10"');
  assert.match(posts[0].key, /^uc18:.+/);
  assert.deepEqual(posts[0].body, { decision: "withdraw", revision: 2, revision_sha256: approved.revision_sha256,
    reason: withdrawal.reason, evidence_asset_id: withdrawal.evidence.asset_id });
  assert.match(text(), /v2 內部核准已撤回。各通路是否停止，以.*逐通路結果為準/);
  assert.doesNotMatch(text(), /通路已撤下|已全數撤下|other-material/);
  for (const value of [previous.id, banner.id, footer.id, "NT$ 109.01", "NT$ 91.00", "NT$ 12.34", "NT$ 5.67"]) {
    assert.ok(text().includes(value), value);
  }
});

test("both revision and full SHA-256 must match, even with the same source", async t => {
  // Inconsistent receipts exercise each half of the filter independently.
  const wrongHash = { ...use(approved, "wrong-hash", 100, "8"), revision_sha256: "b".repeat(63) + "0" };
  const wrongRevision = { ...previous, revision_sha256: approved.revision_sha256 };
  const { form, text } = await mount(t, material("m1", [wrongRevision, wrongHash, banner]));
  await until(form);
  assert.match(form().textContent, /home-banner/);
  assert.doesNotMatch(form().textContent, /previous-mail|wrong-hash/);
  assert.match(text(), /previous-mail/);
  assert.match(text(), /wrong-hash/);
});

test("a failed or incomplete read cannot appear as zero uses of the target", async t => {
  const { model, text, click, form, posts, uploads } = await mount(t, 503);
  await until(() => text().includes("ref-503"));
  assert.equal(form(), undefined);
  assert.doesNotMatch(text(), /尚無相符|結果未知|尚無使用/);
  const view = material("m1", [previous]);
  model.m1 = { ...view, uses: null };
  await click("重新載入");
  await until(() => text().includes("無法取得原筆"));
  assert.equal(form(), undefined);
  assert.doesNotMatch(text(), /尚無相符|結果未知|尚無使用/);
  model.m1 = view;
  await click("重新載入");
  await until(form);
  assert.match(form().textContent, /此版次與摘要尚無相符的使用紀錄/);
  assert.match(form().textContent, /內部撤回不會停止通路/);
  assert.doesNotMatch(form().textContent, /previous-mail|91\.00/);
  assert.match(text(), /previous-mail/);
  assert.equal(posts.length + uploads.length, 0);
});

test("matching internal withdrawal and decision still cannot resolve the original key", async t => {
  const { model, form, click, submit, posts, uploads, button, text, find } = await mount(t);
  await until(form);
  const initial = model.m1;
  model.decide = () => failure(503);
  submit();
  await until(() => button("查詢原筆"));
  const key = posts[0].key;
  assert.ok(find('[data-state="unknown"]').textContent.includes(key));
  assert.ok(button("撤回核准版").matches(":disabled"));
  assert.match(form().textContent, /home-banner/);
  submit();
  model.m1 = 503;
  await click("重新載入");
  await until(() => find('[role="alert"]')?.textContent.includes("ref-503") && button("查詢原筆"));
  assert.equal(form(), undefined);
  assert.ok(text().includes(key));
  assert.doesNotMatch(text(), /尚無相符|已查到相符|內部核准已撤回/);
  // Even an appended decision is inconsistent if the same approval is still effective.
  model.m1 = { ...withdrawn(initial), effective_revision: 2,
    versions: [old, { ...approved, decisions: [approval, withdrawal] }, draft] };
  await click("重新載入");
  await until(() => text().includes(withdrawal.evidence.asset_id));
  assert.ok(text().includes(key));
  assert.doesNotMatch(text(), /已查到相符|內部核准已撤回/);
  model.m1 = withdrawn(initial);
  await click("重新載入");
  await until(() => text().includes("內部核准已撤回"));
  assert.ok(find('[data-state="unknown"]')?.textContent.includes(key));
  assert.doesNotMatch(text(), /原命令已確認|已查到相符/);
  assert.equal(form(), undefined);
  assert.match(text(), /內部核准已撤回/);
  assert.match(text(), /各通路是否停止，以.*逐通路結果為準/);
  assert.equal(posts.length, 1);
  assert.equal(uploads.length, 1);
});

test("412 compares the effective uses before and after a concurrent placement, without resubmission", async t => {
  const { model, form, submit, click, posts, uploads, button, find } = await mount(t);
  await until(form);
  const save = model.decide;
  model.decide = () => failure(412);
  model.m1 = material("m1", [...model.m1.uses, use(approved, "new-placement", 100, "9")]);
  submit();
  await click("比較差異");
  await until(() => button("重新套入仍有效內容"));
  const comparison = find('[data-state="changed"]').textContent;
  assert.match(comparison, /原版：核准版 v2.*歷史使用 2 筆.*NT\$ 18\.01/);
  assert.match(comparison, /新版：核准版 v2.*歷史使用 3 筆.*NT\$ 19\.01/);
  assert.doesNotMatch(comparison, /修訂中|previous-mail|全版本使用/);
  assert.match(form().textContent, /new-placement/);
  assert.ok(button("撤回核准版").matches(":disabled"));
  await click("重新套入仍有效內容");
  await until(() => !find('[data-state="changed"]'));
  assert.equal(form().elements.namedItem("reason").value, withdrawal.reason);
  assert.equal(form().elements.namedItem("evidence").value, "");
  assert.equal(posts.length, 1);
  assert.equal(uploads.length, 1);
  model.decide = save;
  submit();
  await until(() => !form());
  assert.equal(posts.length, 2);
  assert.equal(posts[1].version, '"11"');
  assert.notEqual(posts[0].key, posts[1].key);
  assert.equal(uploads.length, 2);
});

test("412 replacing the active revision cannot carry the old scope or reason to the new form", async t => {
  const { model, form, submit, click, button, posts, find } = await mount(t);
  await until(form);
  model.decide = () => failure(412);
  const replacement = { ...draft, state: "approved", decisions: [approval] };
  model.m1 = { ...model.m1, version: 12, effective_revision: 3,
    versions: [old, { ...approved, state: "superseded" }, replacement] };
  submit();
  await click("比較差異");
  await until(() => button("捨棄原輸入，查看新版"));
  assert.match(find('[data-state="changed"]').textContent, /原版：核准版 v2.*新版：核准版 v3/);
  assert.equal(button("重新套入仍有效內容"), undefined);
  assert.match(form().textContent, /修訂中 v3.*尚無相符/);
  assert.doesNotMatch(form().textContent, /home-banner|site-footer|previous-mail/);
  assert.ok(button("撤回核准版").matches(":disabled"));
  await click("捨棄原輸入，查看新版");
  await until(() => !find('[data-state="changed"]'));
  assert.equal(form().elements.namedItem("reason").value, "");
  assert.equal(posts.length, 1);
});

test("412 cannot restore a withdrawal across lost action rights, and 403 clears all evidence", async t => {
  const { model, form, submit, click, button, posts, text } = await mount(t);
  await until(form);
  model.decide = () => failure(412);
  model.m1 = { ...model.m1, version: 11, allowed_actions: [] };
  submit();
  await click("比較差異");
  await until(() => button("捨棄原輸入，查看新版"));
  assert.equal(button("重新套入仍有效內容"), undefined);
  assert.equal(form(), undefined);
  assert.match(text(), /home-banner/);
  model.m1 = 403;
  await click("重新載入");
  await until(() => text().includes("目前無權讀取素材"));
  assert.doesNotMatch(text(), /素材 m1|home-banner|approval-2|撤回影響|合成撤回原因/);
  assert.equal(posts.length, 1);
});

test("a late withdrawal reload cannot publish the prior identity's evidence to a new reader", async t => {
  const { window, model, submit, form, text, find, posts, click, button } = await mount(t);
  await until(form);
  const late = Promise.withResolvers();
  let requested = false;
  const original = model.m1;
  model.decide = () => { throw new TypeError("lost response"); };
  submit();
  await until(() => button("查詢原筆"));
  model.m1 = () => {
    requested = true;
    return late.promise;
  };
  await click("重新載入");
  await until(() => requested && find('[data-state="loading"]'));
  const select = find(".identity select");
  select.value = "audit";
  select.dispatchEvent(new window.Event("change", { bubbles: true }));
  await until(() => text().includes("尚無素材"));
  late.resolve(Response.json(withdrawn(original)));
  await delay(30);
  assert.ok(!text().includes(posts[0].key));
  assert.doesNotMatch(text(), /home-banner|approval-2|撤回影響|withdrawal-proof|查詢原筆|原命令已確認|已查到相符/);
  assert.equal(form(), undefined);
  assert.equal(posts.length, 1);
});
