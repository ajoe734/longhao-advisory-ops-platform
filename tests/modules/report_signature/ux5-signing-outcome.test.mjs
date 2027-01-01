// UC-07 on the real SignScreen: S07.1 package and batch, S07.2 outcome. Only HTTP and identity are simulated.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { build } = require("vite");
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>", { url: "https://admin.invalid/" });
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".signing-outcome-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: { outDir, lib: { entry: "src/screens/research.tsx", formats: ["cjs"], fileName: () => "research.cjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] } },
});
const { SignScreen } = require(join(outDir, "research.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-01T00:00:00Z", until = "2099-12-31T00:00:00Z", credential = id(3);
const identity = { key: "signer", label: "簽章分析師", group: "合成", actor_type: "human", actor_id: id(1), roles: ["analyst", "analyst_signer"], authorization: "synthetic" };
const version = (n, ref, extra = {}) => ({
  id: id(n), tenant_id: id(11), report_id: id(n + 1000), version_number: 2, version: 4, created_at: at, updated_at: at, frozen_at: at, signed_at: null,
  state: "ready_to_sign", allowed_actions: ["request_analyst_signature"], source_candidate_id: id(13), source_artifact_ref: { system: "pantheon", external_id: "synthetic", kind: "report" },
  report_asset_id: id(14), report_content_sha256: "a".repeat(64), bundle_manifest_asset_id: id(15), bundle_manifest_sha256: n.toString(16).padStart(64, "0"),
  required_review_ids: [id(16)], recommendation_version_ids: [id(n + 2000)], signed_file_sha256: null, signature_id: null, valid_from: at, valid_until: until,
  decision_scope: { decision_case_id: id(n + 3000), event_id: id(n + 4000), event_sha256: "e".repeat(64), portfolio_kind: "model", portfolio_ref: ref,
    instrument: { market: "TWSE", instrument_code: "2330" }, data_at: at, decided_at: at },
  channel_texts: [{ channel: "legendflow", locale: "zh-TW", body: ref + " 的對客訊息", body_sha256: "1".repeat(64), template_version: "1", recommendation_version_ids: [id(n + 2000)] }],
  audience_policy: { policy_id: id(20), policy_version: "1", service_codes: ["SYNTHETIC"], required_entitlement_state: "active", restriction_policy_version: "1", audience_policy_sha256: "2".repeat(64) },
  common_reading: null, ...extra,
});
const main = version(10, "MODEL-甲");
const packaged = (row, extra = {}) => ({
  report_version_id: row.id, version: row.version, version_number: 2, report_id: row.report_id, review_case_id: id(70), title: "合成研究", state: row.state,
  instrument_refs: [{ market: "TWSE", instrument_code: "2330", instrument_type: "equity" }], report_text: "合成報告全文與風險揭露",
  decisions: [{ recommendation_version_id: id(2010), action: "entry", rationale: "合成建議理由", valid_from: at, valid_until: until, messages: [{ channel: "legendflow", body: "MODEL-甲 的對客訊息", template_version: "1" }] }],
  attachments: [{ role: "common_research", name: "正式研究報告", published: true, artifact: null }, { role: "internal_source", name: "決策來源附件 1", published: false, artifact: null }],
  common_reading: null, reviews: [], missing_reviews: [], blockers: [], signing_method: { kind: "provider_session", synthetic: true, policy_status: "pending_approval" }, ...extra,
});
const outcome = (row, signature = {}, reading = {}, extra = {}) => ({
  report_version_id: row.id, version_number: 2, report_id: row.report_id, review_case_id: id(70), title: "合成研究", state: row.state, checked_at: at,
  report_content_sha256: row.report_content_sha256, bundle_manifest_sha256: row.bundle_manifest_sha256,
  signature: { state: "unknown", can_query: true, can_retry: false, revoked_at: null, evidence: null, attempts: [{ signature_request_id: id(30), state: "unknown",
    signer_id: id(1), requested_at: at, expires_at: until, reason_code: null, last_queried_at: null, receipts: [] }], ...signature },
  reading: { state: "not_ready", report_stored: true, published: false, readable: false, recipient_count: 0, stopped_count: 0, published_at: null, publication_ids: [], failure_code: null, ...reading },
  delivery: { waiting_count: 1, items: [{ recommendation_version_id: id(2010), publication_id: null, state: "waiting_basis", delivered: 0, unknown: 0, failed: 0, stopped: 0, waiting: 0 }] },
  blocker: null, timeline: [{ at, event: "requested", ref: id(30) }], ...extra,
});
const evidence = { signature_id: id(31), signer_id: id(1), signed_at: at, verified_at: at, content_sha256: "a".repeat(64), bundle_sha256: main.bundle_manifest_sha256, signed_file_sha256: "9".repeat(64), matches_report: true };
const problem = (status, code, extra = {}) => Response.json({ title: code, status, code, detail: "合成拒絕", retryable: status >= 500, correlation_id: id(status), ...extra }, { status });

const page = () => document.body.textContent;
const button = text => [...document.querySelectorAll("button")].find(b => b.textContent.startsWith(text));
const link = text => [...document.querySelectorAll("a")].find(a => a.textContent === text)?.getAttribute("href");
const fact = name => document.querySelector(`[data-fact="${name}"]`).textContent;
const boxes = () => [...document.querySelectorAll('.m07-items input[type="checkbox"]')];
const consent = () => [...document.querySelectorAll('input[type="checkbox"]')].at(-1);
async function click(target) {
  assert.ok(target && !target.matches(":disabled"), "a usable control");
  await act(async () => target.click());
  await act(async () => { await new Promise(done => setTimeout(done)); });
}

async function mount(t, options = {}) {
  window.sessionStorage.clear();
  window.location.hash = "";
  const server = {
    row: main, others: [], posts: [], package: packaged(main), outcome: () => outcome(server.row),
    batch: () => problem(503, "UNAVAILABLE"), find: () => problem(404, "resource_not_found"), query: () => Response.json({ result: "unknown" }),
    readBatch: () => problem(503, "UNAVAILABLE"), ...options,
  };
  const fetcher = async (url, init = {}) => {
    const path = url.replace("/api/v1", ""), base = "/report-versions/" + server.row.id;
    if (server.held && path.includes(server.held.path)) await server.held.until;
    if (init.method === "POST") {
      const post = { path, body: JSON.parse(init.body), key: new Headers(init.headers).get("Idempotency-Key") };
      server.posts.push(post);
      if (path === "/signing-batches") return server.batch(post);
      if (path === base + "/signature-query") return server.query(post);
      if (path === base + "/signature" && server.sign) return server.sign(post);
      throw new Error("unexpected POST " + path);
    }
    if (path.startsWith("/operations/recovery") && server.recovery) return server.recovery(path);
    if (path === base && server.closed) return problem(404, "resource_not_found");
    if (path === base && server.readVersion) return server.readVersion();
    if (path === base) return Response.json(server.row, { headers: { ETag: `"${server.row.version}"` } });
    if (path.startsWith("/people/work-items")) return Response.json({ items: [], policy: {}, signing_qualification: {
      qualified: true, blocking_reason: null, tenant_id: id(11), actor_id: id(1), report_version_id: server.row.id, report_revision: server.row.version,
      credential_id: credential, valid_until: until, service_scope: { role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential", resource_id: server.row.id } } });
    if (path === base + "/signing-package") return server.package ? Response.json(server.package) : problem(503, "UNAVAILABLE");
    if (path === base + "/signing-candidates") return Response.json({ items: [{ ...server.row, title: "主報告", blocked_reason: null }, ...server.others] });
    if (path === base + "/signing-outcome" && server.readOutcome) return server.readOutcome();
    if (path === base + "/signing-outcome") return server.outcome ? Response.json(server.outcome()) : problem(404, "resource_not_found");
    if (path.startsWith("/signing-batches/by-request/")) return server.find(path);
    if (path === "/signing-batches/" + id(90)) return server.readBatch();
    if (server.excludedOutcome && path.endsWith("/signing-outcome")) return server.excludedOutcome(path);
    throw new Error("unexpected GET " + path);
  };
  let app;
  server.open = async (actor = identity) => {
    app = createRoot(document.querySelector("main"));
    await act(async () => app.render(createElement(SignScreen, { path: `/report-versions/${server.row.id}/sign`, template: "/report-versions/:id/sign", identity: actor, fetcher })));
    await act(async () => { await new Promise(done => setTimeout(done)); });
  };
  server.close = () => act(() => app.unmount());
  t.after(() => server.close());
  await server.open();
  return server;
}

test("S07.1 shows the whole package before the only confirmation and leaves without sending", async t => {
  const server = await mount(t);
  assert.equal(consent()?.checked ?? null, null);
  await click(button("查詢本人簽署資格"));
  assert.match(page(), /整包預覽：合成研究 v2/);
  assert.match(page(), /合成報告全文與風險揭露/);
  assert.match(page(), /進場 · TWSE 2330.*合成建議理由.*MODEL-甲 的對客訊息/);
  assert.match(page(), /對客共通研究（1）正式研究報告 · 簽署成功後自動發布/);
  assert.match(page(), /內部取證來源（1）決策來源附件 1 · 僅內部留存，不對外/);
  assert.match(page(), /不代表已具 CA 數位簽章效力/);
  assert.ok(button("確認簽署").disabled);
  await click(consent());
  assert.ok(!button("確認簽署").disabled);
  await click(button("取消"));
  assert.equal(window.location.hash, "#/reviews/" + id(70));
  assert.equal(server.posts.length, 0);
});

test("S07.1 names each missing item with its handler and offers nothing to tick", async t => {
  await mount(t, { package: packaged(main, { blockers: [
    { code: "newer_version", detail: "已有較新的報告版本。", owner_role: "analyst" }, { code: "compliance_review_missing", detail: "缺法遵覆核。", owner_role: "compliance_reviewer" }] }) });
  await click(button("查詢本人簽署資格"));
  assert.match(page(), /資格或必要覆核不足.*已有較新的報告版本。處理人：承辦分析師.*缺法遵覆核。處理人：法遵覆核人/);
  assert.equal(document.querySelectorAll('input[type="checkbox"]').length, 0);
  assert.ok(button("確認簽署").disabled);
});

test("S07.1 a version still in review shows what is missing without a qualification lookup", async t => {
  await mount(t, { row: { ...main, state: "in_review", allowed_actions: [] }, package: packaged(main, { state: "in_review", missing_reviews: ["compliance"],
    blockers: [{ code: "compliance_review_missing", detail: "缺法遵覆核。", owner_role: "compliance_reviewer" }] }) });
  assert.match(page(), /缺法遵覆核。處理人：法遵覆核人/);
  assert.ok(button("查詢本人簽署資格").disabled);
});

test("S07.1 an unreadable package cannot be confirmed", async t => {
  const server = await mount(t, { package: null });
  await click(button("查詢本人簽署資格"));
  assert.match(document.querySelector("#sign-blocked").textContent, /整包預覽暫時無法載入/);
  server.package = packaged(main, { report_text: null });
  await click(button("重新查詢簽署資格"));
  assert.match(page(), /無法讀取與簽署摘要一致的報告原件/);
  assert.ok(button("確認簽署").disabled);
  server.package = packaged({ ...main, version: 5 });
  await click(button("重新查詢簽署資格"));
  assert.match(document.querySelector("#sign-blocked").textContent, /與目前版本不符/);
});

test("S07.1 refuses a package with no concrete advice", async t => {
  const server = await mount(t, { package: packaged(main, { decisions: [] }) });
  await click(button("查詢本人簽署資格"));
  assert.match(page(), /建議版本不完整/);
  assert.ok(button("確認簽署").disabled);
  assert.equal(server.posts.length, 0);
});

const second = { ...version(40, "MODEL-乙"), title: "乙決策", blocked_reason: null };
const third = { ...version(41, "MODEL-丙"), title: "丙決策", blocked_reason: null };
const late = { ...version(42, "MODEL-丁", { state: "in_review" }), title: "丁決策", blocked_reason: "review_incomplete" };
const accepted = (rows, exclusions = []) => ({ id: id(90), signer_id: id(1), confirmed_at: at, exclusions,
  items: rows.map(row => ({ report_version_id: row.id, version: row.version,
    report_content_sha256: row.report_content_sha256, bundle_manifest_sha256: row.bundle_manifest_sha256,
    required_review_ids: row.required_review_ids, title: row.title ?? "主報告", state: "waiting", decision_scope: row.decision_scope })) });

test("UC-07-D sends exactly the chosen list with a reason for every other item", async t => {
  const server = await mount(t, { others: [second, third, late] });
  server.batch = () => { server.row = { ...main, version: 5, state: "signature_pending", allowed_actions: [] };
    return Response.json(accepted([main, second], [{ report_version_id: third.id, reason_code: "not_applicable" }, { report_version_id: late.id, reason_code: "review_incomplete" }]), { status: 202 }); };
  await click(button("查詢本人簽署資格"));
  assert.match(page(), /丁決策.*不能納入：覆核未完成/);
  assert.equal(boxes().length, 2);
  assert.ok(boxes().every(box => !box.checked), "nothing is chosen for the signer");
  await click(consent());
  await click(boxes()[0]);
  assert.ok(button("確認簽署").disabled, "another item needs another confirmation");
  assert.match(page(), /本次共簽署 2 件，排除 2 件/);
  const reason = [...document.querySelectorAll(".m07-items select")].at(-1);
  await act(async () => { reason.value = "not_applicable"; reason.dispatchEvent(new window.Event("change", { bubbles: true })); });
  await click(consent());
  await click(button("確認簽署"));
  assert.equal(server.posts.length, 1);
  const { body } = server.posts[0];
  assert.deepEqual(body.items.map(row => row.report_version_id), [main.id, second.id]);
  assert.deepEqual(body.items[1], { report_version_id: second.id, version: 4, report_content_sha256: second.report_content_sha256,
    bundle_manifest_sha256: second.bundle_manifest_sha256, required_review_ids: second.required_review_ids });
  assert.deepEqual(body.exclusions, [{ report_version_id: third.id, reason_code: "not_applicable" }, { report_version_id: late.id, reason_code: "review_incomplete" }]);
  assert.match(page(), /本次批次（2 件）.*乙決策.*排除 2 件/);
  const excluded = [...document.querySelectorAll('[aria-labelledby="batch-result-title"] button')].filter(b => b.textContent.includes("查詢原研究案"));
  assert.equal(excluded.length, 2);
  assert.match(excluded[0].parentElement.textContent, new RegExp(third.id + ".*不適用本研究"));
  assert.match(excluded[1].parentElement.textContent, new RegExp(late.id + ".*覆核未完成"));
  const paths = [];
  const replies = [problem(403, "denied"), Response.json(outcome(main)), Response.json(outcome(late, {}, {}, { review_case_id: id(71), title: "丁研究" }))];
  server.excludedOutcome = path => { paths.push(path); return replies.shift(); };
  for (let i = 0; i < 2; i++) {
    await click(excluded[1]);
    assert.match(excluded[1].parentElement.textContent, /無法核對原研究案/);
    assert.equal(document.querySelector('[aria-labelledby="batch-result-title"] a[href^="#/reviews/"]'), null);
  }
  await click(excluded[1]);
  assert.equal(link("回原研究案：丁研究"), "#/reviews/" + id(71));
  assert.deepEqual(paths, Array(3).fill("/report-versions/" + late.id + "/signing-outcome"));
  onlyBatchPosted(server);
  assert.equal(link("乙決策"), `#/report-versions/${second.id}/sign`);
  assert.equal(window.sessionStorage.length, 0);
});

test("UC-07-D-E01 only the changed item loses its confirmation and nothing is sent", async t => {
  const server = await mount(t, { others: [second, third] });
  await click(button("查詢本人簽署資格"));
  for (const box of boxes()) await click(box);
  await click(consent());
  server.others = [second, { ...third, version: 5, bundle_manifest_sha256: "c".repeat(64) }];
  await click(button("確認簽署"));
  assert.equal(server.posts.length, 0);
  assert.deepEqual(boxes().map(box => box.checked), [true, false]);
  assert.match(page(), /部分項目在確認後已有變動，整批未送出/);
  assert.match(page(), /丙決策.*此項在確認後已有變動/);
  // A change that only the server saw is treated the same way.
  server.batch = () => problem(409, "signing_batch_changed", { field_errors: [{ field: second.id, code: "content_changed_since_freeze", message: "" }] });
  await click(button("重新查詢簽署資格") ?? button("查詢本人簽署資格"));
  await click(consent());
  await click(button("確認簽署"));
  assert.equal(server.posts.length, 1);
  assert.deepEqual(boxes().map(box => box.checked), [false, false]);
  assert.equal(window.sessionStorage.length, 0);
});

test("UC-07-D batch preview shows each item's own reading scope and direction", async t => {
  const sharedSecond = { ...second, common_reading: { source_distribution_ref: "SYN-REDISTRIBUTION-01" }, recommendation_actions: ["update"] };
  await mount(t, { others: [sharedSecond] });
  await click(button("查詢本人簽署資格"));
  assert.match(page(), /乙決策/);
  assert.match(page(), /開放有效會員共同閱讀.*SYN-REDISTRIBUTION-01/);
  assert.match(page(), /具體方向：更新/);
  assert.match(page(), /報告本文只供本次受眾閱讀/);
});

test("UC-07-D keeps exclusions when only the main item is confirmed", async t => {
  const server = await mount(t, { others: [second] });
  server.batch = () => { server.row = { ...main, version: 5, state: "signature_pending", allowed_actions: [] };
    return Response.json(accepted([main], [{ report_version_id: second.id, reason_code: "insufficient_data" }]), { status: 202 }); };
  await click(button("查詢本人簽署資格"));
  const reason = document.querySelector(".m07-items select");
  await act(async () => { reason.value = "insufficient_data"; reason.dispatchEvent(new window.Event("change", { bubbles: true })); });
  await click(consent());
  await click(button("確認簽署"));
  assert.equal(server.posts.length, 1);
  assert.equal(server.posts[0].path, "/signing-batches");
  assert.deepEqual(server.posts[0].body.items.map(row => row.report_version_id), [main.id]);
  assert.deepEqual(server.posts[0].body.exclusions, [{ report_version_id: second.id, reason_code: "insufficient_data" }]);
  assert.match(page(), /排除 1 件.*資料不足/);
});

test("UC-07-D another signer cannot consume the pending batch for this version", async t => {
  const server = await mount(t, { others: [second] });
  await click(button("查詢本人簽署資格"));
  await click(boxes()[0]);
  await click(consent());
  await click(button("確認簽署"));
  assert.match(page(), /批次簽署結果未知/);
  await server.close();
  await server.open({ ...identity, actor_id: id(2) });
  assert.ok(!button("查詢原批次"));
  await server.close();
  await server.open();
  let lookup;
  server.find = path => { lookup = path; return Response.json(accepted([main, second])); };
  await click(button("查詢原批次"));
  assert.equal(lookup, "/signing-batches/by-request/" + encodeURIComponent(server.posts[0].key));
  assert.equal(server.posts.length, 1);
  assert.equal(window.sessionStorage.length, 0);
});

test("UC-07-D a 404 cannot clear a legacy batch of unknown ownership", async t => {
  const server = await mount(t);
  await server.close();
  const legacy = "longhao.admin.m07.batch.v1:" + main.id;
  window.sessionStorage.setItem(legacy, "previous-request");
  await server.open();
  await click(button("查詢原批次"));
  assert.equal(window.sessionStorage.getItem(legacy), "previous-request");
  assert.match(page(), /無法確認舊批次歸屬/);
  assert.ok(button("查詢原批次"));
  server.find = () => Response.json(accepted([main, second]));
  await click(button("查詢原批次"));
  assert.equal(window.sessionStorage.length, 0);
  assert.equal(server.posts.length, 0);
});

test("UC-07-D only the original company can confirm an absent batch", async t => {
  const server = await mount(t, { others: [second] });
  await click(button("查詢本人簽署資格"));
  await click(boxes()[0]);
  await click(consent());
  await click(button("確認簽署"));
  await server.close();
  server.closed = true;
  server.outcome = null;
  await server.open();
  assert.ok(button("查詢原批次").disabled);
  await server.close();
  server.outcome = () => outcome(main);
  await server.open();
  await click(button("查詢原批次"));
  assert.match(page(), /原批次仍待查/);
  await server.close();
  server.closed = false;
  server.row = { ...main, tenant_id: id(12) };
  let queries = 0;
  server.find = () => { queries++; return problem(404, "resource_not_found"); };
  await server.open();
  await click(button("查詢原批次"));
  assert.equal(queries, 0);
  assert.match(page(), /請切回原公司/);
  await server.close();
  server.row = main;
  await server.open();
  await click(button("查詢原批次"));
  assert.equal(queries, 1);
  assert.equal(window.sessionStorage.length, 0);
  assert.equal(server.posts.length, 1);
});

test("UC-07-D a late original receipt cannot erase a newer pending request", async t => {
  const reply = Promise.withResolvers();
  const server = await mount(t, { others: [second], batch: () => reply.promise });
  async function submit() {
    await click(button("查詢本人簽署資格"));
    await click(boxes()[0]);
    await click(consent());
    await click(button("確認簽署"));
  }
  await submit();
  await server.close();
  await server.open();
  await click(button("查詢原批次"));
  assert.match(page(), /確認沒有送出任何簽署/);
  server.batch = () => problem(503, "UNAVAILABLE");
  await submit();
  assert.equal(server.posts.length, 2);
  await act(async () => { reply.resolve(Response.json(accepted([main, second]), { status: 202 })); });
  await server.close();
  await server.open();
  let lookup;
  server.find = path => { lookup = path; return Response.json(accepted([main, second])); };
  await click(button("查詢原批次"));
  assert.equal(lookup, "/signing-batches/by-request/" + encodeURIComponent(server.posts[1].key));
  assert.equal(server.posts.length, 2);
});

test("a lost batch reply survives a reload and is looked up by its original key", async t => {
  const server = await mount(t, { others: [second] });
  await click(button("查詢本人簽署資格"));
  await click(boxes()[0]);
  await click(consent());
  await click(button("確認簽署"));
  assert.match(page(), /批次簽署結果未知/);
  await server.close();
  // Even if main already moved to signature_pending before the reload, the original batch key must still be queryable.
  server.row = { ...main, version: 5, state: "signature_pending", allowed_actions: [] };
  await server.open();
  assert.equal(window.sessionStorage.length, 1);
  assert.ok(button("查詢原批次") && !button("查詢原批次").disabled);
  assert.ok(button("確認簽署").disabled && !button("查詢本人簽署資格"));
  server.find = () => problem(503, "UNAVAILABLE");
  await click(button("查詢原批次"));
  assert.match(page(), /原批次仍待查/);
  server.find = path => { assert.ok(path.endsWith(encodeURIComponent(server.posts[0].key))); return Response.json(accepted([main, second])); };
  await click(button("查詢原批次"));
  assert.match(page(), /本次批次（2 件）/);
  assert.equal(link("乙決策"), `#/report-versions/${second.id}/sign`);
  assert.equal(server.posts.length, 1);
  assert.equal(window.sessionStorage.length, 0);
});

/** S07.2 of a batch that was just sent, with both items still waiting. */
async function sentBatch(t) {
  const server = await mount(t, { others: [second] });
  server.outcome = () => outcome(server.row, { state: "waiting" });
  server.batch = () => { server.row = { ...main, version: 5, state: "signature_pending", allowed_actions: [] };
    return Response.json(accepted([main, second]), { status: 202 }); };
  await click(button("查詢本人簽署資格"));
  await click(boxes()[0]);
  await click(consent());
  await click(button("確認簽署"));
  assert.deepEqual(batchRows(), ["簽署處理中", "簽署處理中"]);
  return server;
}
const batchRows = () => [...document.querySelectorAll('[aria-labelledby="batch-result-title"] li')].map(row => row.textContent.split("：").at(-1));
const settledBatch = (...states) => { const value = accepted([main, second]); value.items.forEach((row, index) => { row.state = states[index]; }); return value; };

test("UC-07-D reloading the outcome reads the same batch again and sends nothing", async t => {
  const server = await sentBatch(t);
  server.row = { ...server.row, version: 6, state: "signed" };
  server.outcome = () => outcome(server.row, { state: "verified", can_query: false, evidence });
  server.readBatch = () => Response.json(settledBatch("verified", "failed"));
  await click(button("重新載入結果"));
  assert.match(fact("signature"), /簽署成功，已核驗/);
  assert.deepEqual(batchRows(), ["簽署成功，已核驗", "明確失敗"]);
  server.readBatch = () => Response.json(settledBatch("verified", "not_sent"));
  await click(button("重新載入結果"));
  assert.match(batchRows()[1], /本批未送出，請開啟此項查看目前狀態/);
  assert.equal(server.posts.length, 1);
});

test("UC-07-D an older batch answer never replaces a newer one", async t => {
  const server = await sentBatch(t);
  const replies = [];
  server.outcome = () => outcome(server.row, { state: "verified", can_query: false, evidence });
  server.readBatch = () => new Promise(done => replies.push(done));
  await click(button("重新載入結果"));
  await click(button("重新載入結果"));
  assert.equal(replies.length, 2);
  const settle = (index, reply) => act(async () => { replies[index](reply); await new Promise(done => setTimeout(done)); });
  await settle(1, Response.json(settledBatch("verified", "failed")));
  assert.deepEqual(batchRows(), ["簽署成功，已核驗", "明確失敗"]);
  await settle(0, Response.json(settledBatch("waiting", "waiting")));
  assert.deepEqual(batchRows(), ["簽署成功，已核驗", "明確失敗"]);
  // A late failure of an older read says nothing about the newer answer either.
  await click(button("重新載入結果"));
  await click(button("重新載入結果"));
  await settle(3, Response.json(settledBatch("verified", "failed")));
  await settle(2, problem(503, "UNAVAILABLE"));
  assert.doesNotMatch(page(), /批次結果更新失敗/);
  assert.equal(server.posts.length, 1);
});

test("S07.2 an older version answer never replaces a newer one", async t => {
  const server = await sentBatch(t);
  const replies = [], sent = server.row, reopened = { ...main, version: 6 };
  const shown = () => document.querySelector("#sign-blocked").textContent;
  const before = shown();
  server.outcome = () => outcome(server.row, { state: "failed", can_query: false, can_retry: true });
  server.readBatch = () => Response.json(settledBatch("failed", "waiting"));
  server.readVersion = () => new Promise(done => replies.push(done));
  await click(button("重新載入結果"));
  await click(button("重新載入結果"));
  const settle = (index, row) => act(async () => { replies[index](Response.json(row, { headers: { ETag: `"${row.version}"` } })); await new Promise(done => setTimeout(done)); });
  await settle(1, reopened);
  const after = shown();
  assert.notEqual(after, before);
  await settle(0, sent);
  assert.equal(shown(), after);
});

test("UC-07-D a failed batch refresh says so and can be read again", async t => {
  const server = await sentBatch(t);
  await click(button("重新載入結果"));
  assert.match(page(), /批次結果更新失敗，以下是先前的結果/);
  server.readBatch = () => Response.json(settledBatch("verified", "failed"));
  await click(button("重新載入批次"));
  assert.deepEqual(batchRows(), ["簽署成功，已核驗", "明確失敗"]);
  assert.doesNotMatch(page(), /批次結果更新失敗/);
  assert.equal(server.posts.length, 1);
});

test("UC-07-D asking about the original and returning to retry both refresh the batch", async t => {
  const server = await sentBatch(t);
  server.query = () => { server.row = { ...main, version: 6 };
    server.outcome = () => outcome(server.row, { state: "failed", can_query: false, can_retry: true });
    return Response.json({ result: "failed" }); };
  server.readBatch = () => Response.json(settledBatch("failed", "waiting"));
  await click(button("查詢原簽署"));
  assert.deepEqual(batchRows(), ["明確失敗", "簽署處理中"]);
  server.readBatch = () => Response.json(settledBatch("failed", "verified"));
  await click(button("返回簽署重試"));
  assert.deepEqual(batchRows(), ["明確失敗", "簽署成功，已核驗"]);
  assert.deepEqual(server.posts.map(post => post.path), ["/signing-batches", `/report-versions/${main.id}/signature-query`]);
});

/** A's callback has arrived while the page still shows both items waiting. */
function settle(server, state) {
  const signed = state === "verified";
  server.row = signed ? { ...server.row, version: 6, state: "signed" } : { ...main, version: 6 };
  server.outcome = () => outcome(server.row, signed ? { state, can_query: false, evidence } : { state, can_query: false, can_retry: true });
  server.package = packaged(server.row);
  server.readOutcome = null;
  server.readBatch = () => Response.json(signed ? settledBatch("verified", "failed") : settledBatch("failed", "waiting"));
}
const onlyBatchPosted = server => assert.deepEqual(server.posts.map(post => post.path), ["/signing-batches"]);

test("UC-07-D an original that already has a result refreshes its batch row too", async t => {
  const server = await sentBatch(t);
  settle(server, "failed");
  server.query = () => problem(409, "signature_already_settled");
  await click(button("查詢原簽署"));
  assert.match(fact("signature"), /明確失敗/);
  assert.deepEqual(batchRows(), ["明確失敗", "簽署處理中"]);
  assert.ok(button("返回簽署重試"), "the result is shown before anyone confirms again");
  assert.deepEqual(server.posts.map(post => post.path), ["/signing-batches", `/report-versions/${main.id}/signature-query`]);
});

test("UC-07-D reloading after a failed outcome read refreshes the batch too", async t => {
  const server = await sentBatch(t);
  server.readOutcome = () => problem(503, "UNAVAILABLE");
  server.readBatch = () => Response.json(settledBatch("waiting", "waiting"));
  await click(button("重新載入結果"));
  assert.match(page(), /簽署結果載入失敗/);
  assert.deepEqual(batchRows(), ["簽署處理中", "簽署處理中"]);
  settle(server, "verified");
  await click(button("重新載入"));
  assert.match(fact("signature"), /簽署成功，已核驗/);
  assert.deepEqual(batchRows(), ["簽署成功，已核驗", "明確失敗"]);
  onlyBatchPosted(server);
});

for (const [state, text, rows] of [["verified", /簽署成功，已核驗/, ["簽署成功，已核驗", "明確失敗"]], ["failed", /明確失敗/, ["明確失敗", "簽署處理中"]]]) {
  test(`UC-07-D reloading a failed batch read refreshes a ${state} outcome too`, async t => {
    const server = await sentBatch(t);
    await click(button("重新載入結果"));
    assert.match(page(), /批次結果更新失敗，以下是先前的結果/);
    assert.match(fact("signature"), /簽署處理中/);
    settle(server, state);
    await click(button("重新載入批次"));
    assert.deepEqual(batchRows(), rows);
    assert.match(fact("signature"), text);
    assert.doesNotMatch(page(), /批次結果更新失敗/);
    onlyBatchPosted(server);
  });
}

test("UC-07-D each reading keeps its own failure and retry when the other succeeds", async t => {
  const server = await sentBatch(t);
  settle(server, "verified");
  const { readBatch } = server;
  server.readBatch = () => problem(503, "UNAVAILABLE");
  await click(button("重新載入結果"));
  assert.match(fact("signature"), /簽署成功，已核驗/);
  assert.match(page(), /批次結果更新失敗，以下是先前的結果/);
  Object.assign(server, { readOutcome: () => problem(503, "UNAVAILABLE"), readBatch });
  await click(button("重新載入批次"));
  assert.match(page(), /簽署結果載入失敗/);
  assert.deepEqual(batchRows(), ["簽署成功，已核驗", "明確失敗"]);
  server.readOutcome = null;
  await click(button("重新載入"));
  assert.match(fact("signature"), /簽署成功，已核驗/);
  onlyBatchPosted(server);
});

test("UC-07-D signing again on its own shows the new request and leaves the original batch alone", async t => {
  const server = await sentBatch(t);
  settle(server, "failed");
  await click(button("重新載入結果"));
  server.others = [];
  server.sign = () => {
    server.row = { ...main, version: 7, state: "signature_pending", allowed_actions: [] };
    server.outcome = () => outcome(server.row, { state: "waiting" });
    return Response.json({ id: id(32), tenant_id: main.tenant_id, version: 1, created_at: at, updated_at: at, purpose: "analyst_report", subject_id: main.id,
      expires_at: until, provider_session_ref: "synthetic", redirect_url: "https://provider.invalid/", status: "pending", allowed_actions: [],
    }, { status: 202, headers: { ETag: '"1"', "Idempotency-Replayed": "false" } });
  };
  await click(button("返回簽署重試"));
  await click(button("查詢本人簽署資格"));
  await click(consent());
  await click(button("確認簽署"));
  assert.match(fact("signature"), /簽署處理中/);
  assert.deepEqual(batchRows(), ["明確失敗", "簽署處理中"]);
  server.row = { ...server.row, version: 8, state: "signed" };
  server.outcome = () => outcome(server.row, { state: "verified", can_query: false, evidence });
  await click(button("重新載入結果"));
  assert.match(fact("signature"), /簽署成功，已核驗/);
  assert.deepEqual(batchRows(), ["明確失敗", "簽署處理中"]);
  assert.deepEqual(server.posts.map(post => post.path), ["/signing-batches", `/report-versions/${main.id}/signature`]);
});

test("S07.2 an older outcome answer never replaces a newer one", async t => {
  const server = await sentBatch(t);
  const replies = [], older = server.outcome();
  await click(button("重新載入結果"));
  assert.match(page(), /批次結果更新失敗/);
  settle(server, "verified");
  const newer = server.outcome();
  // The batch stays unread, so its panel keeps offering the reload that starts each read.
  server.readBatch = () => problem(503, "UNAVAILABLE");
  server.readOutcome = () => new Promise(done => replies.push(done));
  await click(button("重新載入批次"));
  await click(button("重新載入批次"));
  assert.equal(replies.length, 2);
  const reply = (index, value) => act(async () => { replies[index](Response.json(value)); await new Promise(done => setTimeout(done)); });
  await reply(1, newer);
  assert.match(fact("signature"), /簽署成功，已核驗/);
  await reply(0, older);
  assert.match(fact("signature"), /簽署成功，已核驗/);
  onlyBatchPosted(server);
});

for (const late of [() => problem(409, "signature_already_settled"), () => Response.json({ result: "failed" })]) {
  test(`S07.2 a late query answer (${late().status}) leaves a signer who went back to S07.1 there`, async t => {
    const server = await sentBatch(t);
    let answer;
    server.query = () => new Promise(done => { answer = done; });
    await click(button("查詢原簽署"));
    settle(server, "failed");
    await click(button("重新載入結果"));
    await click(button("返回簽署重試"));
    await click(button("查詢本人簽署資格"));
    await act(async () => { answer(late()); await new Promise(done => setTimeout(done)); });
    assert.ok(!document.querySelector("#outcome-title"));
    assert.match(page(), /整包預覽：合成研究 v2/);
    assert.deepEqual(batchRows(), ["明確失敗", "簽署處理中"]);
  });
}

/** Both ways a batch id first reaches the page: the reply to the confirmation, or the lookup after that reply was lost. */
async function receive(t, entry, reply) {
  const server = await mount(t, { others: [second] });
  const receipt = status => () => { reply(server); return Response.json(accepted([main, second]), { status }); };
  if (entry === "sent") server.batch = receipt(202);
  else server.find = receipt(200);
  await click(button("查詢本人簽署資格"));
  await click(boxes()[0]);
  await click(consent());
  await click(button("確認簽署"));
  if (entry === "found") await click(button("查詢原批次"));
  return server;
}
const stillWaiting = server => {
  server.row = { ...main, version: 5, state: "signature_pending", allowed_actions: [] };
  server.outcome = () => outcome(server.row, { state: "waiting" });
  server.readBatch = () => Response.json(settledBatch("waiting", "waiting"));
};
const results = [["verified", /簽署成功，已核驗/, ["簽署成功，已核驗", "明確失敗"]], ["failed", /明確失敗/, ["明確失敗", "簽署處理中"]]];

for (const entry of ["sent", "found"]) for (const [state, text, rows] of results) {
  test(`UC-07-D a ${entry} batch already ${state} before the first read opens on its result`, async t => {
    const server = await receive(t, entry, now => settle(now, state));
    assert.match(fact("signature"), text);
    assert.deepEqual(batchRows(), rows);
    assert.doesNotMatch(page(), /以下是先前的結果/);
    onlyBatchPosted(server);
    if (state === "verified") return;
    await click(button("返回簽署重試"));
    assert.deepEqual(batchRows(), rows);
    assert.ok(button("確認簽署").disabled, "the package is read and confirmed again");
    await click(button("檢視先前簽署紀錄"));
    assert.match(fact("signature"), text);
    onlyBatchPosted(server);
  });

  test(`UC-07-D a ${entry} batch whose first read fails is marked as earlier until it is ${state}`, async t => {
    const server = await receive(t, entry, now => { settle(now, state); now.readBatch = () => problem(503, "UNAVAILABLE"); });
    assert.match(fact("signature"), text);
    assert.deepEqual(batchRows(), ["簽署處理中", "簽署處理中"]);
    assert.match(page(), /批次結果更新失敗，以下是先前的結果/);
    settle(server, state);
    await click(button("重新載入批次"));
    assert.deepEqual(batchRows(), rows);
    assert.doesNotMatch(page(), /以下是先前的結果/);
    onlyBatchPosted(server);
  });

  for (const first of ["batch", "outcome"]) test(`UC-07-D a ${state} answer landing after the ${first} of a ${entry} batch was read reaches both`, async t => {
    let landed = false;
    const server = await receive(t, entry, now => {
      stillWaiting(now);
      const [read, reply] = first === "batch" ? ["readBatch", now.readBatch()] : ["readOutcome", Response.json(now.outcome())];
      now[read] = () => { landed = true; settle(now, state); return reply; };
    });
    assert.ok(landed);
    assert.match(fact("signature"), text);
    assert.deepEqual(batchRows(), rows);
    onlyBatchPosted(server);
  });
}

test("UC-07-D the receipt is marked as earlier while the batch is being read", async t => {
  let answer;
  const server = await receive(t, "sent", now => { settle(now, "verified"); now.readBatch = () => new Promise(done => { answer = done; }); });
  assert.match(fact("signature"), /簽署成功，已核驗/);
  assert.deepEqual(batchRows(), ["簽署處理中", "簽署處理中"]);
  assert.match(page(), /正在更新批次結果，以下是先前的結果/);
  await act(async () => { answer(Response.json(settledBatch("verified", "failed"))); await new Promise(done => setTimeout(done)); });
  assert.deepEqual(batchRows(), ["簽署成功，已核驗", "明確失敗"]);
  assert.doesNotMatch(page(), /以下是先前的結果/);
  onlyBatchPosted(server);
});

test("UC-07-D opening the earlier record reads the batch again", async t => {
  const server = await sentBatch(t);
  settle(server, "failed");
  await click(button("重新載入結果"));
  await click(button("返回簽署重試"));
  server.readBatch = () => Response.json(settledBatch("failed", "verified"));
  await click(button("檢視先前簽署紀錄"));
  assert.match(fact("signature"), /明確失敗/);
  assert.deepEqual(batchRows(), ["明確失敗", "簽署成功，已核驗"]);
  onlyBatchPosted(server);
});

test("UC-07-D a main report the batch did not send stays on S07.1", async t => {
  const value = settledBatch("not_sent", "waiting");
  const server = await mount(t, { others: [second], batch: () => Response.json(value, { status: 202 }), readBatch: () => Response.json(value) });
  await click(button("查詢本人簽署資格"));
  await click(boxes()[0]);
  await click(consent());
  await click(button("確認簽署"));
  assert.match(batchRows()[0], /本批未送出/);
  assert.ok(!document.querySelector("#outcome-title") && !button("查詢本人簽署資格").disabled);
  onlyBatchPosted(server);
});

test("UC-07-D a difference that is real is read again once and then left alone", async t => {
  const server = await sentBatch(t);
  let reads = 0;
  server.row = { ...server.row, version: 6, state: "signed" };
  server.outcome = () => outcome(server.row, { state: "revoked", can_query: false, evidence });
  server.readBatch = () => { reads++; return Response.json(settledBatch("verified", "failed")); };
  await click(button("重新載入結果"));
  await click(button("重新載入結果"));
  assert.equal(reads, 3);
  assert.match(fact("signature"), /簽章已撤銷/);
  assert.deepEqual(batchRows(), ["簽署成功，已核驗", "明確失敗"]);
  onlyBatchPosted(server);
});

test("S07.2 a single request refused before the first read opens on its result", async t => {
  const server = await mount(t);
  server.sign = () => { settle(server, "failed");
    return Response.json({ id: id(32), tenant_id: main.tenant_id, version: 1, created_at: at, updated_at: at, purpose: "analyst_report", subject_id: main.id,
      expires_at: until, provider_session_ref: "synthetic", redirect_url: "https://provider.invalid/", status: "pending", allowed_actions: [],
    }, { status: 202, headers: { ETag: '"1"', "Idempotency-Replayed": "false" } }); };
  await click(button("查詢本人簽署資格"));
  await click(consent());
  await click(button("確認簽署"));
  assert.match(fact("signature"), /明確失敗/);
  assert.ok(button("返回簽署重試"));
  assert.equal(server.posts.length, 1);
});

test("a batch that never arrived is confirmed absent before it can be sent again", async t => {
  const server = await mount(t, { others: [second], batch: () => { throw new TypeError("offline"); } });
  await click(button("查詢本人簽署資格"));
  await click(boxes()[0]);
  await click(consent());
  await click(button("確認簽署"));
  await click(button("查詢原批次"));
  assert.match(page(), /確認沒有送出任何簽署/);
  assert.ok(!button("查詢本人簽署資格").disabled);
  assert.equal(server.posts.length, 1);
});

const pending = { ...main, version: 5, state: "signature_pending", allowed_actions: [] };
test("S07.2 unknown keeps the three facts apart and only asks about the original", async t => {
  const server = await mount(t, { row: pending });
  assert.match(fact("signature"), /結果未知.*不能手工改為成功/);
  assert.match(fact("reading"), /未發布，待簽署結果/);
  assert.match(fact("delivery"), /1 件待依據.*待依據，未傳送/);
  assert.match(page(), /原請求 .*查明前不發布，也不能再次簽署/);
  assert.ok(button("確認簽署").disabled && !button("返回簽署重試"));
  assert.match(document.querySelector("#sign-blocked").textContent, /已送簽，不能重複簽署/);
  assert.ok(![...document.querySelectorAll("button, a")].some(item => /發布$/.test(item.textContent)), "no manual publish");
  server.query = () => problem(503, "UNAVAILABLE");
  await click(button("查詢原簽署"));
  assert.match(page(), /原筆仍待查.*勿重新簽署/);
  server.query = () => Response.json({ result: "established" });
  server.outcome = () => outcome(pending, { state: "established" });
  await click(button("查詢原簽署"));
  assert.match(page(), /供應商已確認簽署，待核驗證據/);
  assert.equal(server.posts.length, 2);
  assert.equal(server.posts[0].key, server.posts[1].key, "the unanswered query keeps its key");
  assert.deepEqual(server.posts.map(p => p.body), Array(2).fill({ signature_request_id: id(30) }));
});

test("S07.2 a confirmed failure returns to S07.1 and keeps the earlier record", async t => {
  const failed = { ...main, version: 6 };
  const server = await mount(t, { row: pending });
  server.query = () => { server.row = failed; server.package = packaged(failed); return Response.json({ result: "failed" }); };
  server.outcome = () => outcome(failed, { state: "failed", can_query: false, can_retry: true });
  await click(button("查詢原簽署"));
  assert.match(page(), /明確失敗.*本次簽署沒有成立，沒有發布/);
  await click(button("返回簽署重試"));
  assert.ok(button("確認簽署").disabled, "the package is read and confirmed again");
  await click(button("查詢本人簽署資格"));
  await click(consent());
  assert.ok(!button("確認簽署").disabled);
  await click(button("檢視先前簽署紀錄"));
  assert.match(page(), /明確失敗/);
});

test("S07.2 signed and readable shows the evidence and needs no further approval", async t => {
  const signed = { ...main, version: 6, state: "signed", signature_id: id(31), allowed_actions: [] };
  await mount(t, { row: signed, outcome: () => outcome(signed, { state: "verified", can_query: false, evidence }, {
    state: "readable", published: true, readable: true, recipient_count: 3, stopped_count: 1, published_at: at, publication_ids: [id(80)] }, {
    delivery: { waiting_count: 0, items: [{ recommendation_version_id: id(2010), publication_id: id(80), state: "exception", delivered: 1, unknown: 1, failed: 0, stopped: 1, waiting: 0 }] } }) });
  assert.match(fact("signature"), /簽署成功，已核驗.*與報告版本一致/);
  assert.match(fact("reading"), /正式報告已可讀.*3 位可收，1 位停止/);
  assert.match(fact("delivery"), /有未知或失敗（送達 1，未知 1，失敗 0，停止 1）/);
  assert.match(page(), /沒有另外的人工發布步驟/);
  assert.equal(link("前往交付"), "#/deliveries?publication=" + id(80));
  assert.ok(!button("查詢原簽署") && button("確認簽署").disabled);
});

test("S07.2 a blocked publication keeps the signature and names who repairs it", async t => {
  const signed = { ...main, version: 6, state: "signed", signature_id: id(31), allowed_actions: [] };
  await mount(t, { row: signed, outcome: () => outcome(signed, { state: "verified", can_query: false, evidence }, { state: "blocked", failure_code: "bundle_not_registered" }, {
    blocker: { code: "decision_conflict", detail: "已簽署但未發布。決策來源有未處置的版本衝突。", owner_role: "research_supervisor", open: "decision", target_id: id(3010) } }) });
  assert.match(fact("signature"), /簽署成功，已核驗/);
  assert.match(fact("reading"), /已簽署，報告尚不可讀/);
  assert.match(page(), /發布阻塞.*處理人：研究主管.*同一內容不需重簽/);
  assert.equal(link("檢視發布阻塞"), "#/research/candidates/decision-inbox?case=" + id(3010));
});

test("S07.2 a mismatched answer is isolated and offers no way to call it a success", async t => {
  const server = await mount(t, { row: pending, outcome: () => outcome(pending, { state: "mismatch", can_query: false, can_retry: false }, {}, {
    blocker: { code: "signature_mismatch", detail: "供應商回覆與目前報告的摘要或範圍不符，已隔離，不會發布。", owner_role: "compliance_reviewer", open: "recovery", target_id: null } }) });
  assert.match(page(), /核驗不符，已隔離.*不能人工改為成功/);
  assert.equal(link("檢視發布阻塞"), "#/operations/jobs");
  assert.ok(!button("查詢原簽署") && !button("返回簽署重試"));
  assert.equal(server.posts.length, 0);
});

test("S07.2 a member report closed after sending still shows its signer the outcome, and reopens for a retry", async t => {
  const server = await mount(t, { closed: true, query: () => {
    server.closed = false;
    server.outcome = () => outcome(server.row, { state: "failed", can_query: false, can_retry: true });
    return Response.json({ result: "failed" });
  } });
  assert.match(page(), /簽署結果與發布/);
  assert.match(fact("signature"), /結果未知/);
  assert.doesNotMatch(page(), /對客訊息|確認簽署/);
  await click(button("查詢原簽署"));
  assert.match(fact("signature"), /明確失敗/);
  await click(button("返回簽署重試"));
  await click(button("查詢本人簽署資格"));
  assert.match(page(), /合成報告全文與風險揭露/);
  assert.deepEqual(server.posts.map(row => row.path), [`/report-versions/${main.id}/signature-query`]);
});

test("S07.2 a report the signer never sent stays closed", async t => {
  await mount(t, { closed: true, outcome: null });
  assert.equal(document.querySelector("#outcome-title"), null);
  assert.match(page(), /無權限或版本不存在。/);
  assert.equal(button("確認簽署"), undefined);
});

const signReply = () => Response.json({ id: id(32), tenant_id: main.tenant_id, version: 1, created_at: at, updated_at: at, purpose: "analyst_report", subject_id: main.id,
  expires_at: until, provider_session_ref: "synthetic", redirect_url: "https://provider.invalid/", status: "pending", allowed_actions: [],
}, { status: 202, headers: { ETag: '"1"', "Idempotency-Replayed": "false" } });
/** The earlier record is there to be read: nothing to tick, nothing to press, and the reason is on the page. */
function readOnly() {
  assert.ok(document.querySelector("#outcome-title"));
  assert.ok(!consent());
  assert.ok(button("確認簽署").disabled);
  assert.match(document.querySelector("#sign-blocked").textContent, /這裡只供查看先前的簽署紀錄，不能簽署/);
  assert.doesNotMatch(page(), /資格有效/, "the lookup made on S07.1 ended there");
}
/** The original batch was refused and the signer is back on S07.1. */
async function backFromRefusedBatch(t) {
  const server = await sentBatch(t);
  settle(server, "failed");
  await click(button("重新載入結果"));
  await click(button("返回簽署重試"));
  server.others = [];
  return server;
}

for (const ticked of [false, true]) {
  test(`UC-07-B the earlier record cannot be signed after a qualification lookup${ticked ? " and a confirmation" : ""}`, async t => {
    const server = await backFromRefusedBatch(t);
    await click(button("查詢本人簽署資格"));
    if (ticked) await click(consent());
    await click(button("檢視先前簽署紀錄"));
    readOnly();
    server.readBatch = () => Response.json(settledBatch("failed", "verified"));
    await click(button("重新載入結果"));
    readOnly();
    assert.deepEqual(batchRows(), ["明確失敗", "簽署成功，已核驗"]);
    onlyBatchPosted(server);

    await click(button("返回簽署重試"));
    assert.ok(button("確認簽署").disabled && !consent(), "the lookup is made again");
    await click(button("查詢本人簽署資格"));
    assert.match(page(), /整包預覽：合成研究 v2/);
    assert.ok(button("確認簽署").disabled, "the package is confirmed again");
    server.sign = () => {
      server.row = { ...main, version: 7, state: "signature_pending", allowed_actions: [] };
      server.outcome = () => outcome(server.row, { state: "waiting" });
      return signReply();
    };
    await click(consent());
    await click(button("確認簽署"));
    assert.match(fact("signature"), /簽署處理中/);
    assert.deepEqual(batchRows(), ["明確失敗", "簽署成功，已核驗"]);
    assert.deepEqual(server.posts.map(post => post.path), ["/signing-batches", `/report-versions/${main.id}/signature`]);
  });
}

for (const path of ["/people/work-items", "/signing-package"]) for (const returned of [false, true]) {
  test(`UC-07-B a late ${path} answer ${returned ? "after returning from" : "on"} the earlier record qualifies nobody`, async t => {
    const server = await backFromRefusedBatch(t);
    let answer;
    server.held = { path, until: new Promise(done => { answer = done; }) };
    await click(button("查詢本人簽署資格"));
    await click(button("檢視先前簽署紀錄"));
    readOnly();
    if (returned) await click(button("返回簽署重試"));
    await act(async () => { answer(); await new Promise(done => setTimeout(done)); });
    if (!returned) {
      readOnly();
      await click(button("返回簽署重試"));
    }
    assert.ok(!document.querySelector("#outcome-title"));
    assert.ok(button("確認簽署").disabled && !consent());
    assert.ok(!button("查詢本人簽署資格").disabled);
    onlyBatchPosted(server);
  });
}

test("S07.2 a report that was never sent says so and leads back to S07.1", async t => {
  const server = await mount(t);
  server.outcome = () => outcome(main, { state: "not_requested", can_query: false, attempts: [] }, {}, { timeline: [] });
  await click(button("查詢本人簽署資格"));
  await click(button("檢視先前簽署紀錄"));
  assert.match(fact("signature"), /尚未送簽/);
  readOnly();
  assert.ok(!button("返回簽署重試") && !button("查詢原簽署"));
  await click(button("返回簽署"));
  assert.ok(!document.querySelector("#outcome-title"));
  assert.ok(!button("查詢本人簽署資格").disabled && button("確認簽署").disabled);
  assert.equal(server.posts.length, 0);
});

test("single lost response enters S07.2 without reload and releases only the cancelled request", async t => {
  const server = await mount(t);
  server.sign = () => {
    server.row = { ...main, state: "signature_pending", version: 5 };
    return problem(503, "signature_session_unconfirmed");
  };
  server.recovery = path => {
    const original = JSON.parse(window.sessionStorage.getItem(window.sessionStorage.key(0)));
    const detail = { kind: "signature", related_id: main.id, id: id(30), correlation_id: original.correlation,
      version: 2, allowed_actions: [], timeline: [], ...(server.row.version === 5 ? { domain_state: "pending", state: "unknown" } : { domain_state: "failed", state: "failed" }) };
    return path.includes("recovery?") ? Response.json({ items: [detail], next_after: null })
      : Response.json(detail, { headers: { ETag: '"2"' } });
  };
  server.query = () => {
    settle(server, "cancelled");
    return Response.json({ result: "cancelled" });
  };
  await click(button("查詢本人簽署資格"));
  await click(consent());
  await click(button("確認簽署"));
  await click(button("查詢原筆簽署"));
  assert.ok(button("查詢原簽署"), "S07.2 must allow querying the pending original");
  assert.ok(!button("返回簽署重試"));
  assert.equal(window.sessionStorage.length, 1);
  await click(button("查詢原簽署"));
  assert.match(fact("signature"), /取消/);
  assert.equal(window.sessionStorage.length, 0);
  await click(button("返回簽署重試"));
  await click(button("查詢本人簽署資格"));
  assert.ok(!consent().checked && button("確認簽署").disabled);
  assert.deepEqual(server.posts.map(row => row.path.split("/").at(-1)), ["signature", "signature-query"]);
});

for (const size of [20, 21, 199]) test("bounded batch with blocked alternatives " + size, async t => {
  const others = Array.from({ length: size }, (_, index) => ({ ...late, id: id(500 + index) }));
  const server = await mount(t, { others });
  await click(button("查詢本人簽署資格"));
  assert.equal(boxes().length, 0);
  await click(consent());
  if (size > 20) {
    await click([...document.querySelectorAll(".m07-items button")].at(-1));
    assert.ok(button("確認簽署").disabled);
    assert.match(page(), new RegExp("本批範圍外 " + (size - 1) + " 件"));
    await click(consent());
  }
  await click(button("確認簽署"));
  const [post] = server.posts;
  assert.equal(post.path, "/signing-batches");
  assert.deepEqual(post.body.items.map(row => row.report_version_id), [main.id]);
  assert.deepEqual(post.body.exclusions, (size > 20 ? others.slice(-1) : others)
    .map(row => ({ report_version_id: row.id, reason_code: "review_incomplete" })));
});

test("bounded batch never confirms a 21st signature", async t => {
  const others = Array.from({ length: 20 }, (_, index) => ({ ...second, id: id(500 + index) }));
  const server = await mount(t, { others });
  await click(button("查詢本人簽署資格"));
  for (const box of boxes().slice(0, 19)) await click(box);
  assert.ok(boxes()[19].disabled);
  await click(consent());
  await click(button("確認簽署"));
  assert.equal(server.posts[0].body.items.length, 20);
  assert.deepEqual(server.posts[0].body.exclusions, [{ report_version_id: others[19].id, reason_code: "not_reviewed" }]);
});

test("bounded batch caps explicit exclusions and the signer can replace one", async t => {
  const others = Array.from({ length: 21 }, (_, index) => ({ ...late, id: id(500 + index) }));
  const server = await mount(t, { others });
  await click(button("查詢本人簽署資格"));
  for (let n = 0; n < 20; n++) await click(button("列入本批排除"));
  assert.ok(button("列入本批排除").disabled);
  await click(button("移出本批"));
  await click([...document.querySelectorAll(".m07-items button")].at(-1));
  await click(consent());
  await click(button("確認簽署"));
  assert.deepEqual(server.posts[0].body.exclusions.map(row => row.report_version_id), others.slice(1).map(row => row.id));
});

test("bounded batch can sign the sole eligible item beside 21 unreviewed candidates", async t => {
  const others = Array.from({ length: 21 }, (_, index) => ({ ...late, id: id(500 + index) }));
  const server = await mount(t, { others });
  await click(button("查詢本人簽署資格"));
  await click(consent());
  await click(button("確認簽署"));
  const [post] = server.posts;
  assert.equal(post.path, "/signing-batches");
  assert.deepEqual(post.body.items.map(row => row.report_version_id), [main.id]);
  assert.equal(post.body.exclusions.length, 0);
});

for (const [state, delivered, label] of [["in_progress", 0, "交付中"], ["delivered", 1, "已交付"]]) {
  test(`S07.2 依回執顯示${label}，不重新發送`, async t => {
    const signed = { ...main, version: 6, state: "signed", signature_id: id(31), allowed_actions: [] };
    const server = await mount(t, { row: signed, outcome: () => outcome(signed,
      { state: "verified", can_query: false, evidence },
      { state: "readable", published: true, readable: true, recipient_count: 1, published_at: at, publication_ids: [id(80)] },
      { delivery: { waiting_count: 0, items: [{ recommendation_version_id: id(2010), publication_id: id(80),
        state, delivered, unknown: 0, failed: 0, stopped: 0, waiting: 1 - delivered }] } }) });
    assert.ok(fact("delivery").includes(`${label}（送達 ${delivered}，`));
    assert.equal(server.posts.length, 0);
  });
}

for (const [state, label] of [["delivered", "已交付"], ["in_progress", "交付中"], ["exception", "有未知或失敗"]]) {
  test(`S07.2 keeps ${state} visible while reading is blocked`, async t => {
    const signed = { ...main, version: 6, state: "signed", signature_id: id(31), allowed_actions: [] };
    const server = await mount(t, { row: signed, outcome: () => outcome(signed, { state: "verified", can_query: false, evidence },
      { state: "blocked", published: true, readable: false, publication_ids: [id(80)] }, {
        delivery: { waiting_count: 0, items: [{ recommendation_version_id: id(2010), publication_id: id(80), state,
          delivered: Number(state === "delivered"), unknown: 0, failed: Number(state === "exception"),
          stopped: 0, waiting: Number(state === "in_progress") }] } }) });
    assert.match(fact("delivery"), new RegExp(label));
    assert.doesNotMatch(fact("delivery"), /未傳送|已解除依據限制/);
    assert.equal(server.posts.length, 0);
  });
}

for (const published of [false, true]) test("S07.2 source replacement requires review, published=" + published, async t => {
  const signed = { ...main, version: 6, state: "signed", signature_id: id(31), allowed_actions: [] };
  await mount(t, { row: signed, outcome: () => outcome(signed, { state: "verified", can_query: false, evidence },
    { state: "blocked", published, readable: false }, {
      blocker: { code: "source_changed", detail: "原稿已更新或授權失效，請回研究頁重新檢視。", owner_role: "analyst", open: "publication", target_id: null } }) });
  assert.doesNotMatch(page(), /原簽署包自動發布/);
  assert.match(page(), /重新覆核新版/);
  assert.ok(link("回原研究"));
});

for (const [scenario, respond] of [
  ...Object.entries({ version: 5, report_content_sha256: "f".repeat(64), bundle_manifest_sha256: "e".repeat(64),
    required_review_ids: [id(17)] }).map(([field, value]) =>
    [field, () => Response.json(accepted([main, { ...second, [field]: value }]), { status: 202 })]),
  ["reservation", () => problem(409, "signing_batch_pending")],
  ["legacy receipt", () => problem(409, "signing_batch_receipt_unavailable")],
  ["incomplete receipt", () => Response.json(accepted([main]), { status: 202 })],
  ["different signer", () => Response.json({ ...accepted([main, second]), signer_id: id(2) }, { status: 202 })],
]) {
  test("UC-07-D preserves the original batch key for " + scenario, async t => {
    const server = await mount(t, { others: [second], batch: respond });
    await click(button("查詢本人簽署資格"));
    await click(boxes()[0]);
    await click(consent());
    await click(button("確認簽署"));
    assert.equal(window.sessionStorage.length, 1);
    assert.match(page(), /批次簽署結果未知/);
    await server.close();
    await server.open();
    const paths = [];
    server.find = path => { paths.push(path); return Response.json(accepted([main, { ...second, version: 5 }])); };
    await click(button("查詢原批次"));
    assert.equal(window.sessionStorage.length, 1);
    assert.match(page(), /原批次仍待查/);
    server.find = path => { paths.push(path); return Response.json(accepted([second])); };
    await click(button("查詢原批次"));
    assert.equal(window.sessionStorage.length, 1);
    assert.match(page(), /原批次仍待查/);
    server.find = path => { paths.push(path); return Response.json(accepted([main, second])); };
    await click(button("查詢原批次"));
    assert.equal(window.sessionStorage.length, 0);
    assert.deepEqual(paths, Array(3).fill("/signing-batches/by-request/" + encodeURIComponent(server.posts[0].key)));
    onlyBatchPosted(server);
  });
}

test("UC-07-D a refresh must match the original batch and item list", async t => {
  const server = await sentBatch(t);
  for (const reply of [{ ...settledBatch("verified", "failed"), id: id(91) }, accepted([main, third]),
    accepted([main, { ...second, required_review_ids: [] }])]) {
    server.readBatch = () => Response.json(reply);
    await click(button("重新載入批次"));
    assert.match(page(), /批次結果更新失敗，以下是先前的結果/);
    assert.deepEqual(batchRows(), ["簽署處理中", "簽署處理中"]);
  }
  server.readBatch = () => Response.json(settledBatch("waiting", "failed"));
  await click(button("重新載入批次"));
  assert.deepEqual(batchRows(), ["簽署處理中", "明確失敗"]);
  onlyBatchPosted(server);
});

test("UC-07-D an older tab still checks the ordered version IDs before clearing its key", async t => {
  const server = await mount(t);
  await server.close();
  const slot = "longhao.admin.m07.batch.v2:" + identity.actor_id + ":" + main.id;
  const original = { key: "previous-request", tenant: main.tenant_id, scope: JSON.stringify([[main.id, second.id], []]) };
  window.sessionStorage.setItem(slot, JSON.stringify(original));
  await server.open();
  server.find = () => Response.json(accepted([main, third]));
  await click(button("查詢原批次"));
  assert.deepEqual(JSON.parse(window.sessionStorage.getItem(slot)), original);
  server.find = () => Response.json(accepted([main, second]));
  await click(button("查詢原批次"));
  assert.equal(window.sessionStorage.length, 0);
  assert.equal(server.posts.length, 0);
});

test("UC-07-D the original receipt may sort the same required review IDs", async t => {
  const server = await mount(t, { others: [{ ...second, required_review_ids: [id(17), id(16)] }],
    batch: () => Response.json(accepted([main, { ...second, required_review_ids: [id(16), id(17)] }]), { status: 202 }) });
  await click(button("查詢本人簽署資格"));
  await click(boxes()[0]);
  await click(consent());
  await click(button("確認簽署"));
  onlyBatchPosted(server);
  assert.deepEqual(server.posts[0].body.items[1].required_review_ids, [id(17), id(16)]);
  assert.deepEqual(batchRows(), ["簽署處理中", "簽署處理中"]);
  assert.equal(window.sessionStorage.length, 0);
});

test("UC-07-D a recovered exclusion opens only its own case without a candidate preview", async t => {
  const value = accepted([main], [{ report_version_id: late.id, reason_code: "review_incomplete" }]);
  const paths = [];
  const server = await mount(t, { others: [late], find: () => Response.json(value), readBatch: () => Response.json(value),
    excludedOutcome: path => {
      paths.push(path);
      return Response.json(outcome(late, { state: "not_requested", attempts: [] }, {}, { review_case_id: id(72), title: "待覆核研究" }));
    } });
  await click(button("查詢本人簽署資格"));
  await click(consent());
  await click(button("確認簽署"));
  await server.close();
  server.others = [];
  await server.open();
  await click(button("查詢原批次"));
  assert.deepEqual(paths, []);
  await click(button("查詢原研究案"));
  assert.deepEqual(paths, ["/report-versions/" + late.id + "/signing-outcome"]);
  assert.equal(link("回原研究案：待覆核研究"), "#/reviews/" + id(72));
  onlyBatchPosted(server);
});
