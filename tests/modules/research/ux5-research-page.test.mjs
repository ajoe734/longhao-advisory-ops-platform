// UC-06 on the real research page (S06.1, S06.2). Only HTTP is simulated.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
// React decides which input events exist when it loads, so the document comes first.
const { window } = new JSDOM("<main></main>", { url: "https://admin.invalid/" });
Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = await import(pathToFileURL(require.resolve("vite")));
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".research-page-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: { outDir, lib: { entry: "src/features/research/ResearchWorkbench.tsx", formats: ["es"], fileName: () => "workbench.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] } },
});
const { ResearchWorkbench } = await import(pathToFileURL(join(outDir, "workbench.js")));

const at = "2026-12-12T02:00:00Z";
const file = name => ({ id: name, filename: name + ".txt", sha256: "a".repeat(64), media_type: "text/plain", size_bytes: 10 });
const version = (n, extra = {}) => ({
  id: "v" + n, version: 3, version_number: n, state: "draft", created_at: at, author_id: "analyst", change_summary: null, publication_scope_pending: true,
  report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64), artifact: file("file" + n), decision_scope: null, recommendation_version_ids: [],
  channel_texts: [{ channel: "legendflow", body: "訊號" + n, body_sha256: "c" }], reviews: [], ...extra,
});
const issue = (id, extra = {}) => ({ id, raised_as: "professional", category: "source", description: "缺少" + id, responsible_role: "analyst", version_id: "v1", version_number: 1,
  state: "open", rounds: [{ kind: "raised", text: "缺少" + id, version_number: 1, actor_id: "r", at }], ...extra });
const workspace = (extra = {}) => ({
  review_case_id: "case", candidate_id: "candidate", assignee_id: "analyst", source_ref: { system: "pantheon", external_id: "S-1" }, source_artifact: file("source"),
  decision: { id: "decision", event_id: "EVENT-1", event_sha256: "e", portfolio_kind: "model", portfolio_ref: "MODEL-1", instrument: { market: "TWSE", instrument_code: "2330" },
    data_at: at, decided_at: at, decision_type: "increase", rationale: "合成決策理由", linked_report_version_id: null },
  source_needs_attention: false, report: { id: "report", title: "合成研究", current_version_id: "v1" }, versions: [version(1)], preview: "研究全文", selected_version_id: "v1",
  comparison_base_asset_id: null, comparison: null, allowed_upload: false, allowed_reviews: [], allowed_publication_scope: false,
  stage: "review_required", case_version: 7, allowed_actions: [], due_at: null, open_issues: [], resolved_issues: [], download_scope: [], source_changes: null, continued_from: null,
  takeover: { required: false, previous_author_id: null, confirmed_at: null },
  eligibility: { checked: true, own_denial: null, assignee_state: "clear", awaiting_qualified_analyst: false, available_analysts: [] },
  review_requirement: { types: ["professional", "compliance"], missing: ["professional", "compliance"], policy_version: "1", policy_status: "pending_approval" },
  signing: null, closure: null, ...extra,
});
const refuse = (status, code) => Response.json({ status, code, detail: "合成拒絕 " + code, correlation_id: "ref-1" }, { status });

async function mount(t, first, answer = () => Response.json(workspace(), { headers: { ETag: '"12"' } })) {
  window.location.hash = "";
  globalThis.FormData = window.FormData;
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); });
  const server = { value: first, etag: '"11"', posts: [], answer };
  const fetcher = async (url, init = {}) => {
    if (init.method === "POST") {
      const post = { url: url.replace("/api/v1", ""), body: JSON.parse(init.body), etag: init.headers["If-Match"], key: init.headers["Idempotency-Key"] };
      server.posts.push(post);
      return server.answer(post);
    }
    return Response.json(server.value, { headers: { ETag: server.etag } });
  };
  await act(async () => app.render(createElement(ResearchWorkbench, { fetcher, caseId: "case" })));
  return server;
}
const page = () => document.body.textContent;
const brief = () => Object.fromEntries([...document.querySelectorAll(".research-brief div")].map(row => [row.firstChild.textContent, row.lastChild.textContent]));
const button = text => [...document.querySelectorAll("button")].find(b => b.textContent === text);
const labelled = text => [...document.querySelectorAll("label")].find(l => l.textContent.startsWith(text))?.querySelector("input, select, textarea");
const settle = () => act(async () => { await new Promise(done => setTimeout(done)); });
async function click(target) {
  assert.ok(target && !target.matches(":disabled"), "a usable control");
  await act(async () => target.click());
  await settle();
}
async function type(target, value) {
  assert.ok(target, "a field");
  await act(async () => {
    const proto = { INPUT: "HTMLInputElement", TEXTAREA: "HTMLTextAreaElement", SELECT: "HTMLSelectElement" }[target.tagName];
    Object.getOwnPropertyDescriptor(window[proto].prototype, "value").set.call(target, value);
    target.dispatchEvent(new window.Event(target.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  });
}

test("the page opens with object, state, owner, next step, deadline and data time", async t => {
  await mount(t, workspace());
  const summary = brief();
  assert.deepEqual(Object.keys(summary), ["物件", "狀態", "負責人", "下一步", "期限", "資料時點"]);
  assert.deepEqual([summary["物件"], summary["狀態"], summary["負責人"], summary["期限"]], ["合成研究 v1", "需第二覆核", "指定覆核人", "尚未核定"]);
  assert.match(page(), /方向與理由增持 · 合成決策理由/);
});

test("UC-06-A returns a source with a named issue instead of ticking past it", async t => {
  const server = await mount(t, workspace({ report: null, versions: [], selected_version_id: null, stage: "original_available", allowed_actions: ["return_to_source", "not_adopt"] }));
  assert.ok(button("要求補充").disabled);
  await type(labelled("須補充或修正的內容"), " 缺少營收來源 ");
  await type(labelled("負責對象"), "research_ops");
  await click(button("要求補充"));
  assert.deepEqual([server.posts[0].url, server.posts[0].etag], ["/review-cases/case/return-to-source", '"11"']);
  assert.deepEqual(server.posts[0].body, { issues: [{ category: "source", description: "缺少營收來源", responsible_role: "research_ops" }] });
});

test("UC-06-C sends the answers only when every open issue has one", async t => {
  const answered = issue("風險說明", { state: "answered" });
  const server = await mount(t, workspace({ stage: "source_insufficient", allowed_actions: ["respond_issues"], open_issues: [issue("來源"), issue("假設"), answered], resolved_issues: [issue("舊問題", { state: "resolved" })] }));
  assert.match(page(), /退修問題（未解決 3，已解決 1）/);
  assert.deepEqual([brief().狀態, brief().負責人, brief().下一步], ["來源不足", "承辦分析師", "逐項回覆退修問題"]);
  const fields = document.querySelectorAll(".research-issues textarea");
  assert.equal(fields.length, 2);
  await type(fields[0], "見第 2 頁");
  assert.ok(button("送回覆核").disabled);
  await type(fields[1], "已改寫假設");
  await click(button("送回覆核"));
  assert.deepEqual(server.posts[0].body, { responses: [{ issue_id: "來源", response: "見第 2 頁" }, { issue_id: "假設", response: "已改寫假設" }] });
});

test("UC-06-C a reviewer confirms each answered issue, or returns the same one again", async t => {
  const own = issue("現金流依據", { state: "answered" }), other = issue("法遵文字", { raised_as: "compliance", state: "answered" });
  const server = await mount(t, workspace({ allowed_actions: ["resolve_issues"], allowed_reviews: ["professional"], open_issues: [own, other] }));
  assert.equal(brief().狀態, "已回覆，待原提出職務確認");
  assert.equal(brief().負責人, "專業覆核、法遵覆核");
  assert.match(brief().下一步, /確認.*退回/);
  assert.ok(!button("送回覆核"));
  await type(labelled("覆核結果"), "approve");
  assert.ok(button("送出覆核").disabled);
  assert.match(page(), /問題未逐項解決前不能確認/);
  for (const name of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) await click(document.querySelector(`[name="${name}"]`));
  await click(labelled("現金流依據") ?? [...document.querySelectorAll("label")].find(l => l.textContent.includes("現金流依據（")).querySelector("input"));
  await type(labelled("覆核原因"), "已核對");
  await click(button("送出覆核"));
  assert.deepEqual(server.posts[0].body.resolved_issue_ids, ["現金流依據"]);
  assert.ok(!("issues" in server.posts[0].body));
});

test("UC-06-C-E01 returning an unrelated answer keeps the same issue", async t => {
  const server = await mount(t, workspace({ allowed_reviews: ["professional"], open_issues: [issue("現金流依據", { state: "answered" })] }));
  await type(labelled("覆核結果"), "return");
  await type(labelled("對應問題"), "現金流依據");
  await type(labelled("須補充或修正的內容"), "補回內容與問題無關");
  await type(labelled("覆核原因"), "仍缺依據");
  await click(button("送出覆核"));
  assert.deepEqual(server.posts[0].body.issues, [{ category: "source", description: "補回內容與問題無關", responsible_role: "analyst", issue_id: "現金流依據" }]);
});

test("UC-06-D someone else's update keeps the written opinion and asks for the decision again", async t => {
  const server = await mount(t, workspace({ allowed_reviews: ["professional"] }), () => refuse(412, "RESEARCH_VERSION_STALE"));
  await type(labelled("覆核結果"), "return");
  await type(labelled("覆核原因"), "缺少敏感度分析");
  server.value = workspace({ allowed_reviews: ["professional"], report: { id: "report", title: "合成研究", current_version_id: "v2" }, versions: [version(2), version(1)], selected_version_id: "v2" });
  await click(button("送出覆核"));
  assert.match(page(), /版次已更新。您的意見已保留/);
  assert.match(page(), /您看的版本 v1（覆核版次 3）・目前版本 v2（覆核版次 3）/);
  assert.equal(labelled("覆核原因").value, "缺少敏感度分析");
  assert.equal(labelled("覆核結果").value, "");
  assert.ok(labelled("覆核原因").matches(":disabled"));
  await click(button("比較差異"));
  await click(button("重新套入仍有效內容"));
  assert.ok(!labelled("覆核原因").matches(":disabled") && button("送出覆核").disabled);
  assert.equal(server.posts.length, 1);
});

test("UC-06-C-E02 not adopting names the consequence, can be cancelled, and ends without a reminder", async t => {
  const server = await mount(t, workspace({ allowed_actions: ["not_adopt"] }));
  await type(labelled("不採用理由"), "決策已失效");
  const asked = [];
  window.confirm = text => { asked.push(text); return false; };
  await click(button("不採用並結束研究"));
  assert.match(asked[0], /合成研究與決策 EVENT-1.*\n.*v1/);
  assert.match(asked[0], /不能復原/);
  assert.equal(server.posts.length, 0);
  window.confirm = () => true;
  server.value = workspace({ stage: "closed", closure: { status: "not_adopted", reason: "決策已失效", actor_id: "analyst", effective_at: at, stopped_version_ids: ["v1"], decision_case_id: "decision", decision_state: "awaiting_supervisor" } });
  await click(button("不採用並結束研究"));
  assert.deepEqual(server.posts[0].body, { reason: "決策已失效" });
  assert.match(page(), /不採用.*停止 1 個未簽署版本，沒有發布.*理由：決策已失效/);
  assert.doesNotMatch(page(), /此版可編修及覆核/);
  assert.deepEqual([brief().狀態, brief().負責人, brief().下一步], ["已結束", "無", "無待辦"]);
  assert.equal(document.querySelector('a[href*="decision-inbox"]').getAttribute("href"), "#/research/candidates/decision-inbox?case=decision");
  assert.ok(!button("送出覆核") && !button("不採用並結束研究") && !button("上傳並建立新版本"));
});

test("UC-06-D a conflict is neutral to others, and the supervisor assigns the version that was read", async t => {
  const blocked = { checked: true, own_denial: null, assignee_state: "blocked", awaiting_qualified_analyst: false, available_analysts: [{ actor_id: "b", label: "分析師乙" }] };
  const server = await mount(t, workspace({ stage: "eligibility_blocked", allowed_actions: ["reassign"], eligibility: blocked }), () => refuse(409, "RESEARCH_INSTRUMENT_CONFLICT"));
  assert.doesNotMatch(page(), /利益衝突，尚未解除/);
  await type(labelled("接手分析師"), "b");
  await click(button("確認改派"));
  assert.deepEqual([server.posts[0].url, server.posts[0].etag, server.posts[0].body.assignee_id], ["/review-cases/case/assignment", '"7"', "b"]);
  assert.match(page(), /此人與本標的有未解除的利益衝突/);
});

test("UC-06-D-E01 nobody available is a state of its own", async t => {
  await mount(t, workspace({ stage: "eligibility_blocked", eligibility: { checked: true, own_denial: "RESEARCH_INSTRUMENT_CONFLICT", assignee_state: "blocked", awaiting_qualified_analyst: true, available_analysts: [] } }));
  assert.match(page(), /您已揭露與本標的相關的利益衝突/);
  assert.match(page(), /待合格人員。目前沒有可接手的分析師，本案不會簽署或交付/);
});

test("UC-06-D a takeover is confirmed on the exact version", async t => {
  const server = await mount(t, workspace({ stage: "takeover_required", allowed_actions: ["confirm_takeover"], takeover: { required: true, previous_author_id: "a", confirmed_at: null } }));
  await type(document.querySelector('[name="takeover_note"]'), "已重新核對");
  await click(button("確認目前版本"));
  assert.deepEqual(server.posts[0].body, { report_version_id: "v1", note: "已重新核對" });
});

test("UC-06-D ready_to_sign hides the signing link until takeover is confirmed", async t => {
  const frozen = version(2, { state: "ready_to_sign", version: 7, publication_scope_pending: false });
  const confirmed = workspace({
    stage: "ready_to_sign", review_requirement: { types: ["professional", "compliance"], missing: [] },
    report: { id: "report", title: "合成研究", current_version_id: "v2" },
    versions: [frozen, version(1)],
    selected_version_id: "v2",
    takeover: { required: false, previous_author_id: "a", confirmed_at: at },
    signing: { report_version_id: "v2", state: "ready_to_sign", blocker: null, can_freeze: false },
  });
  const server = await mount(t, workspace({
    stage: "takeover_required",
    report: { id: "report", title: "合成研究", current_version_id: "v2" },
    versions: [frozen, version(1)],
    selected_version_id: "v2",
    allowed_actions: ["confirm_takeover"],
    takeover: { required: true, previous_author_id: "a", confirmed_at: null },
    signing: { report_version_id: "v2", state: "ready_to_sign", blocker: { code: "research_takeover_unconfirmed", detail: "案件已改派，請由接手分析師先重新確認目前版本。" }, can_freeze: false },
  }), () => { server.value = confirmed; server.etag = '"12"'; return Response.json(confirmed, { headers: { ETag: '"12"' } }); });
  assert.match(page(), /案件已改派，請由接手分析師先重新確認目前版本/);
  assert.equal([...document.querySelectorAll("a")].find(a => a.getAttribute("href") === "#/report-versions/v2/sign") ?? null, null);
  await type(document.querySelector('[name="takeover_note"]'), "已重新核對");
  await click(button("確認目前版本"));
  assert.equal(server.posts.length, 1);
  assert.equal([...document.querySelectorAll("a")].find(a => a.getAttribute("href") === "#/report-versions/v2/sign")?.textContent, "前往簽署");
});

test("UC-06-D a replaced source lists the changes and continues in its own case", async t => {
  const comparison = { before_sha256: "a", after_sha256: "b", change_count: 1, truncated: false,
    lines: [{ before_line: 1, after_line: 1, before: "目標價 100", after: "目標價 120", changed_numbers: true, classification: "text", topics: ["figure", "conclusion"] }] };
  const server = await mount(t, workspace({ stage: "source_changed", source_needs_attention: true, allowed_actions: ["continue_on_source"],
    source_changes: { kind: "candidate", fields: [{ field: "version", before: "1", after: "2" }], comparison, continue_case_id: null, ready: true } }), () => Response.json({ review_case_id: "case-2", continued_from: "case" }, { status: 201 }));
  assert.match(page(), /來源版次12/);
  assert.match(page(), /重要變更：數值、結論與假設/);
  await click(button("以新版來源接續研究"));
  assert.equal(server.posts[0].url, "/review-cases/case/source-continuation");
  assert.equal(window.location.hash, "#/reviews/case-2");
});

test("S06.1 fixes the reviewed content once and opens S07.1", async t => {
  const approve = (id, review_type, decision = "approve") => ({ id, review_type, decision, reviewer_id: "r", reviewed_at: at, disposition: decision, note: "已核對", checklist_result_asset_id: "x" });
  const formal = version(2, { state: "in_review", version: 6, publication_scope_pending: false, reviews: [approve("r0", "professional", "request_changes"), approve("r1", "professional"), approve("r2", "compliance")] });
  const server = await mount(t, workspace({ stage: "ready_to_confirm", report: { id: "report", title: "合成研究", current_version_id: "v2" }, versions: [formal, version(1)], selected_version_id: "v2",
    review_requirement: { types: ["professional", "compliance"], missing: [], policy_version: "1", policy_status: "pending_approval" },
    signing: { report_version_id: "v2", state: "in_review", can_freeze: true, blocker: null } }), post => server.posts.length === 1 ? refuse(503, "UNAVAILABLE") : Response.json({}));
  assert.ok(button("確認內容並前往簽署").disabled);
  await click(labelled("我已核對依據") ?? [...document.querySelectorAll("label")].find(l => l.textContent.includes("本版支持這次決策")).querySelector("input"));
  await click(button("確認內容並前往簽署"));
  assert.match(page(), /結果未知/);
  await click(button("重試同一筆確認"));
  assert.deepEqual(server.posts[1], server.posts[0]);
  assert.deepEqual([server.posts[0].url, server.posts[0].etag, server.posts[0].body.required_review_ids], ["/report-versions/v2/freeze", '"6"', ["r1", "r2"]]);
  assert.equal(window.location.hash, "#/report-versions/v2/sign");
});

test("S06.1 a stop on the research page is named and cannot be ticked away", async t => {
  await mount(t, workspace({ stage: "source_insufficient", open_issues: [issue("來源")], signing: { report_version_id: "v1", state: "in_review", can_freeze: false, blocker: { code: "research_issues_open", detail: "仍有 1 項退修問題未解決，請回研究頁處理。" } } }));
  assert.match(page(), /確認內容並前往簽署仍有 1 項退修問題未解決/);
  assert.ok(!button("確認內容並前往簽署"));
});

test("S06.2 lists what may leave, marks what stays, and puts a changed direction first", async t => {
  const comparison = { before_sha256: "a", after_sha256: "b", change_count: 3, truncated: false,
    lines: [{ before_line: 9, after_line: 9, before: "[對客訊號 legendflow/zh-TW] 增持", after: "[對客訊號 legendflow/zh-TW] 減持", changed_numbers: false, classification: "text", part: "signal", topics: ["direction"] },
      { before_line: 1, after_line: 1, before: "排版一", after: "排版二", changed_numbers: false, classification: "text", topics: [] },
      { before_line: 5, after_line: 5, before: "風險低", after: "風險高", changed_numbers: false, classification: "text", topics: ["risk"] }] };
  await mount(t, workspace({ allowed_upload: true, comparison, download_scope: [
    { role: "common_research", name: "report-v1.txt", asset_id: "file1", downloadable: true, reason: null },
    { role: "internal_source", name: "來源附件 1", asset_id: null, downloadable: false, reason: "僅供內部取證" }] }));
  assert.match(page(), /內部來源 1 件 · 共用正式研究 1 份 · 本人私密補充 0 份/);
  assert.match(page(), /來源附件 1內部來源不提供。僅供內部取證/);
  assert.match(page(), /重要變更：方向、風險/);
  assert.match(page(), /對客訊號有變更/);
  const rows = [...document.querySelectorAll(".research-diff tbody tr")].map(row => row.textContent);
  assert.match(rows[0], /^\[對客訊號 legendflow\/zh-TW\] 增持\[對客訊號 legendflow\/zh-TW\] 減持/);
  assert.match(rows[1], /5：風險低5：風險高/);
});

async function submitRevision() {
  const input = document.querySelector('[name="file"]');
  Object.defineProperty(input, "files", { configurable: true, value: [new File(["正文"], "修訂.md")] });
  await act(async () => input.dispatchEvent(new window.Event("change", { bubbles: true })));
  globalThis.FormData = class extends window.FormData {
    constructor(form) { super(form); this.file = form.elements.file?.files[0]; }
    get(name) { return name === "file" ? this.file : super.get(name); }
  };
  await type(input.form.elements.change_summary, "補充");
  await act(async () => input.form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true })));
  await settle();
}

test("S06.2 private content is refused by place, and the draft and summary stay", async t => {
  const server = await mount(t, workspace({ allowed_upload: true, privacy_check: { kinds: ["手機號碼", "會員識別碼"], policy_version: "synthetic-format-1", policy_status: "pending_approval" } }), () => Response.json({ status: 422, code: "RESEARCH_PRIVATE_CONTENT", detail: "共用研究不可含會員個人資料。文件第 2 行：手機號碼。", correlation_id: "ref-2" }, { status: 422 }));
  assert.match(page(), /共用研究不可含手機號碼、會員識別碼.*synthetic-format-1（待核定）只比對格式/);
  await submitRevision();
  assert.equal(server.posts.length, 1);
  assert.match(page(), /文件第 2 行：手機號碼/);
  assert.equal(document.querySelector('[name="change_summary"]').value, "補充");
  assert.match(page(), /研究全文/);
});

for (const resolve of [true, false]) test("analyst adjudicates a reply on an existing report: " + resolve, async t => {
  const own = issue("來源", { raised_as: "analyst", state: "answered", responsible_role: "research_ops" });
  const server = await mount(t, workspace({ allowed_upload: true, stage: "review_required",
    allowed_actions: ["resolve_issues", "return_to_source"], open_issues: [own, issue("其他", { state: "answered" })] }));
  assert.equal(brief().負責人, "承辦分析師、專業覆核");
  assert.match(brief().下一步, /確認.*退回/);
  const fields = document.querySelectorAll(".research-issues textarea");
  assert.equal(fields.length, 1);
  assert.ok(button("確認本題已解決").disabled);
  await type(fields[0], " 核對說明 ");
  await click(button(resolve ? "確認本題已解決" : "退回同一問題"));
  const [post] = server.posts;
  assert.equal(post.etag, '"11"');
  assert.equal(post.url, "/review-cases/case/" + (resolve ? "issue-resolutions" : "return-to-source"));
  assert.deepEqual(post.body, resolve ? { issue_ids: ["來源"], note: "核對說明" }
    : { issues: [{ issue_id: "來源", description: "核對說明", category: "source", responsible_role: "research_ops" }] });
});

test("UC-06-D historical version cannot confirm takeover for current report", async t => {
  const server = await mount(t, workspace({
    report: { id: "report", current_version_id: "v2" }, versions: [version(2), version(1)],
    stage: "takeover_required", allowed_actions: ["confirm_takeover"], takeover: { required: true },
  }));
  assert.ok(!button("確認目前版本") && !document.querySelector('[name="takeover_note"]'));
  server.value = { ...server.value, selected_version_id: "v2" };
  await type(document.querySelector("select"), "v2");
  await type(document.querySelector('[name="takeover_note"]'), "核對現行版本");
  await click(button("確認目前版本"));
  assert.deepEqual(server.posts.map(p => p.body), [{ report_version_id: "v2", note: "核對現行版本" }]);
});

test("UC-06-C historical preview cannot change the current case, even with stale permissions", async t => {
  const server = await mount(t, workspace({
    report: { id: "report", current_version_id: "v2" }, versions: [version(2), version(1)],
    allowed_actions: ["return_to_source", "not_adopt", "respond_issues"], open_issues: [issue("來源")],
  }));
  assert.match(page(), /目前檢視歷史版本/);
  assert.doesNotMatch(page(), /此版可編修及覆核/);
  assert.ok(!button("要求補充") && !button("不採用並結束研究"));
  assert.equal(document.querySelectorAll(".research-issues textarea").length, 0);
  assert.deepEqual(server.posts, []);
  server.value = { ...server.value, selected_version_id: "v2" };
  await type(document.querySelector("select"), "v2");
  assert.ok(button("不採用並結束研究"));
  await type(labelled("須補充或修正的內容"), "第二版的來源缺漏請補正");
  await click(button("要求補充"));
  assert.deepEqual(server.posts.map(p => p.url), ["/review-cases/case/return-to-source"]);
});

test("UC-06-C returns the same unanswered concern before adopting a source", async t => {
  const own = issue("營收", { raised_as: "analyst", state: "answered", version_id: null, version_number: null });
  const server = await mount(t, workspace({ report: null, versions: [], selected_version_id: null,
    stage: "review_required", allowed_upload: true, allowed_actions: ["resolve_issues", "return_to_source"],
    open_issues: [own, issue("他人", { state: "answered" })] }));
  const choices = labelled("對應問題");
  assert.deepEqual([...choices.options].map(option => option.value), ["", "營收"]);
  await type(choices, "營收");
  await type(labelled("負責對象"), "research_ops");
  await type(labelled("須補充或修正的內容"), "補件與營收無關");
  await click(button("要求補充"));
  assert.equal(server.posts[0].url, "/review-cases/case/return-to-source");
  assert.deepEqual(server.posts[0].body.issues, [{ issue_id: "營收", category: "source",
    description: "補件與營收無關", responsible_role: "research_ops" }]);
});

test("UC-06-D frozen compliance conflict stops navigation and explains recovery", async t => {
  const server = await mount(t, workspace({
    stage: "review_required",
    report: { id: "report", title: "合成研究", current_version_id: "v2" },
    versions: [version(2, { state: "ready_to_sign", version: 7, publication_scope_pending: false })],
    selected_version_id: "v2",
    review_requirement: { types: ["professional", "compliance"], missing: ["compliance"] },
    signing: { report_version_id: "v2", state: "ready_to_sign", blocker: null, can_freeze: false },
  }));
  assert.ok(!document.querySelector('a[href="#/report-versions/v2/sign"]'));
  assert.match(page(), /尚缺法遵覆核.*利益衝突.*重新載入/);
  server.value.review_requirement.missing = [];
  server.value.stage = "ready_to_sign";
  await click(button("重新載入覆核狀態"));
  assert.ok(document.querySelector('a[href="#/report-versions/v2/sign"]'));
  assert.equal(server.posts.length, 0);
});

test("UC-06-C an analyst's own answered return goes back to that analyst before adoption", async t => {
  await mount(t, workspace({ report: null, versions: [], selected_version_id: null, allowed_upload: true,
    allowed_actions: ["resolve_issues", "return_to_source"],
    open_issues: [issue("營收", { state: "answered", raised_as: "analyst", version_id: null, version_number: null })] }));
  assert.deepEqual([brief().狀態, brief().負責人], ["已回覆，待原提出職務確認", "承辦分析師"]);
  assert.match(brief().下一步, /確認.*退回/);
  assert.ok(!button("送回覆核") && button("要求補充"));
});

test("UC-06-C an earlier source_insufficient snapshot with all answers still names the original reviewer", async t => {
  await mount(t, workspace({ stage: "source_insufficient", allowed_upload: true, allowed_actions: ["return_to_source"],
    open_issues: [issue("營收", { state: "answered" }), issue("獲利", { state: "answered" })] }));
  assert.deepEqual([brief().狀態, brief().負責人], ["已回覆，待原提出職務確認", "專業覆核"]);
  assert.ok(!button("送回覆核") && !button("確認本題已解決"));
});

for (const stop of [{ stage: "closed" }, { closure: { status: "source_ended", effective_at: at, stopped_version_ids: [] } }]) {
  test("S06.1 a stop in " + Object.keys(stop)[0] + " takes priority over answered issues and pending scope", async t => {
    await mount(t, workspace({ ...stop, open_issues: [issue("來源", { state: "answered" })] }));
    assert.doesNotMatch(page(), /此版可編修及覆核/);
    assert.equal(brief().下一步, "無待辦");
  });
}

for (const command of ["issue-responses", "takeover-confirmation", "publication-scope"]) {
  test("S06.2 idle upload follows " + command + " and submits the new base", async t => {
    const initial = {
      "issue-responses": { stage: "source_insufficient", allowed_actions: ["respond_issues"], open_issues: [issue("來源")] },
      "takeover-confirmation": { stage: "takeover_required", allowed_actions: ["confirm_takeover"], takeover: { required: true } },
      "publication-scope": { stage: "scope_required", allowed_publication_scope: true },
    }[command];
    const next = command === "publication-scope" ? 2 : 1;
    const after = workspace({ allowed_upload: true, case_version: 8,
      report: { id: "report", title: "合成研究", current_version_id: "v" + next }, selected_version_id: "v" + next,
      versions: next === 2 ? [version(2, { publication_scope_pending: false }), version(1)] : [version(1)],
      open_issues: command === "issue-responses" ? [issue("來源", { state: "answered" })] : [] });
    const server = await mount(t, workspace({ allowed_upload: true, ...initial }), () => {
      server.value = after;
      server.etag = '"12"';
      return Response.json(after, { status: 201, headers: { ETag: server.etag } });
    });
    if (command === "issue-responses") {
      await type(labelled("回覆與變更位置"), "年報第 12 頁");
      await click(button("送回覆核"));
    } else if (command === "takeover-confirmation") {
      await type(labelled("專業判斷"), "重新核對現行版本");
      await click(button("確認目前版本"));
    } else {
      const submit = button("建立正式簽章包");
      for (const [name, value] of Object.entries({ rationale: "核對受眾", policy_id: "12345678-1234-4123-8123-123456789abc",
        policy_version: "1", service_codes: "SYNTHETIC_RESEARCH", restriction_policy_version: "1", signal_text: "訊號2" })) {
        await type(submit.form.elements[name], value);
      }
      await click(submit);
    }
    const route = command === "publication-scope" ? "research-versions/v1/publication-scope" : command;
    assert.deepEqual(server.posts.map(p => [p.url, p.etag]), [["/review-cases/case/" + route, '"11"']]);
    assert.doesNotMatch(page(), /基底版本過舊|他人已修改此物件/);
    assert.ok(!labelled("編修文件").matches(":disabled"));
    if (command === "issue-responses") {
      assert.deepEqual([brief().狀態, brief().負責人], ["已回覆，待原提出職務確認", "專業覆核"]);
      assert.ok(!button("送回覆核"));
    }
    await submitRevision();
    const upload = server.posts[1];
    assert.deepEqual([upload.url, upload.etag, upload.body.base_version_id, upload.body.signal_text],
      ["/review-cases/case/research-versions", '"12"', "v" + next, "訊號" + next]);
  });
}

for (const start of ["修改摘要", "下載目前預覽", "下載原研究文件"]) {
  test("UC-06-B-E02 keeps the actual base after " + start, async t => {
    const server = await mount(t, workspace({ allowed_upload: true }));
    if (start === "修改摘要") {
      await type(labelled(start), "保留我的摘要");
    } else {
      // jsdom cannot save a native download.
      t.mock.method(window.HTMLAnchorElement.prototype, "click", () => {});
      await click(button(start));
    }
    server.value = workspace({ allowed_upload: true, selected_version_id: "v2",
      report: { id: "report", title: "合成研究", current_version_id: "v2" }, versions: [version(2), version(1)] });
    server.etag = '"12"';
    await type(labelled("比較基準"), "source");
    assert.match(page(), /基底版本過舊/);
    assert.match(page(), start === "下載原研究文件" ? /基底 原稿.*目前 v2/ : /基底 v1.*目前 v2/);
    if (start === "修改摘要") assert.equal(labelled(start).value, "保留我的摘要");
    assert.ok(labelled("編修文件").matches(":disabled"));
    assert.equal(server.posts.length, 0);
  });
}
