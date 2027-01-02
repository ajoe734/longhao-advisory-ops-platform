// S06.1, S06.2, S07.1 and S07.2 in Chrome at 1440x900 and 1280x800, zh-TW, from the built App.
// Run npm run build first. All answers are synthetic and nothing leaves the page.
// Set RESEARCH_SCREENSHOTS to a directory to keep the images.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dist = new URL("../dist/", import.meta.url);
const uid = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z", until = "2099-12-31T00:00:00Z";
const hash = (letter) => letter.repeat(64);
const signer = { key: "analyst-signer", label: "簽章分析師（合成）", actor_id: uid(1), actor_type: "human", roles: ["analyst", "analyst_signer"], group: "test", authorization: "synthetic-signer" };
const caseId = uid(10), versionId = uid(20), draftId = uid(21);
const approve = (n, review_type) => ({ id: uid(n), review_type, decision: "approve", reviewer_id: uid(5), reviewed_at: at, disposition: "approve", note: "已逐項核對來源、數字與風險", checklist_result_asset_id: uid(n + 1) });
const artifact = (n, filename) => ({ id: uid(n), filename, sha256: hash("a"), media_type: "text/plain", size_bytes: 1200 });
const scope = (ref, n) => ({ decision_case_id: uid(n), event_id: uid(n + 1), event_sha256: hash("e"), portfolio_kind: "model", portfolio_ref: ref,
  instrument: { market: "TWSE", instrument_code: "2330" }, data_at: at, decided_at: at });
const text = "合成研究全文。\n目標價 120 元，下檔風險 8%。\n" + "本段為合成內容，用來確認長文在固定高度內捲動而不撐寬頁面。".repeat(30);
const revision = (id, number, extra) => ({
  id, version: 4, version_number: number, state: "in_review", created_at: at, author_id: uid(1), change_summary: "補入目標價與下檔風險", publication_scope_pending: false,
  report_content_sha256: hash("a"), bundle_manifest_sha256: hash("b"), artifact: artifact(30 + number, `report-v${number}.txt`), decision_scope: scope("MODEL-SYN-01", 40),
  recommendation_version_ids: [uid(50)], channel_texts: [{ channel: "legendflow", body: "【2330】合成對客訊號", body_sha256: hash("c") }], reviews: [approve(60, "professional"), approve(62, "compliance")], ...extra,
});
const workspace = {
  review_case_id: caseId, candidate_id: uid(11), assignee_id: uid(1), source_ref: { system: "pantheon", external_id: "artifact-2330", checksum_sha256: hash("d") }, source_artifact: artifact(29, "source-research.txt"),
  decision: { id: uid(40), event_id: uid(41), event_sha256: hash("e"), portfolio_kind: "model", portfolio_ref: "MODEL-SYN-01", instrument: { market: "TWSE", instrument_code: "2330" }, data_at: at, decided_at: at,
    decision_type: "increase", rationale: "合成決策理由：依風險預算增加持倉。", linked_report_version_id: null },
  source_needs_attention: false, report: { id: uid(12), title: "台積電（2330）合成研究", current_version_id: versionId }, versions: [revision(versionId, 2, {}), revision(draftId, 1, { state: "changes_requested", publication_scope_pending: true })],
  selected_version_id: versionId, preview: text, comparison_base_asset_id: uid(31),
  comparison: { before_sha256: hash("a"), after_sha256: hash("b"), change_count: 3, truncated: false,
    lines: [{ before_line: 12, after_line: 12, before: "[對客訊號 legendflow/zh-TW] 【2330】持有", after: "[對客訊號 legendflow/zh-TW] 【2330】增持，目標價 120 元", changed_numbers: true, classification: "text", part: "signal", topics: ["figure", "direction", "conclusion"] },
      { before_line: 2, after_line: 2, before: "目標價 100 元，下檔風險 5%。", after: "目標價 120 元，下檔風險 8%。", changed_numbers: true, classification: "text", topics: ["figure", "risk", "conclusion"] },
      { before_line: 3, after_line: 3, before: "段落一", after: "段落二", changed_numbers: false, classification: "text", topics: [] }] },
  allowed_upload: true, allowed_reviews: [], allowed_publication_scope: false, stage: "ready_to_confirm", case_version: 5, allowed_actions: ["return_to_source", "not_adopt"], due_at: null, open_issues: [],
  resolved_issues: [{ id: uid(80), raised_as: "professional", category: "risk", description: "未揭露下檔風險", responsible_role: "analyst", version_id: draftId, version_number: 1, state: "resolved", rounds: [
    { kind: "raised", text: "未揭露下檔風險", version_number: 1, actor_id: uid(5), at }, { kind: "answered", text: "已於第 2 行補入", version_number: 2, actor_id: uid(1), at }, { kind: "resolved", text: "已核對", version_number: 2, actor_id: uid(5), at }] }],
  download_scope: [{ role: "common_research", name: "report-v2.txt", asset_id: uid(32), downloadable: true, reason: null }, { role: "internal_source", name: "來源附件 1", asset_id: null, downloadable: false, reason: "僅供內部取證，沒有對外或個人工具的使用授權" }],
  source_changes: null, continued_from: null, takeover: { required: false, previous_author_id: null, confirmed_at: null },
  eligibility: { checked: true, own_denial: null, assignee_state: "clear", awaiting_qualified_analyst: false, available_analysts: [] },
  review_requirement: { types: ["professional", "compliance"], missing: [], policy_version: "m07-review-policy-v1", policy_status: "pending_approval" },
  signing: { report_version_id: versionId, state: "in_review", can_freeze: true, blocker: null }, closure: null,
};
const report = (id, ref, extra = {}) => ({
  id, tenant_id: uid(2), version: 5, created_at: at, updated_at: at, allowed_actions: ["request_analyst_signature"], report_id: uid(12), version_number: 2, source_candidate_id: uid(11),
  source_artifact_ref: { system: "pantheon", external_id: "synthetic", kind: "decision_event" }, decision_scope: scope(ref, 40), report_asset_id: uid(32), report_content_sha256: hash("a"), bundle_manifest_asset_id: uid(33),
  bundle_manifest_sha256: hash("b"), signed_file_sha256: null, state: "ready_to_sign", channel_texts: [{ channel: "legendflow", locale: "zh-TW", body: `【2330】${ref} 合成對客訊號`, body_sha256: hash("c"), template_version: "v5", recommendation_version_ids: [uid(50)] }],
  recommendation_version_ids: [uid(50)], audience_policy: { policy_id: uid(90), policy_version: "1", service_codes: ["SYNTHETIC_RESEARCH"], required_entitlement_state: "active", restriction_policy_version: "1", audience_policy_sha256: hash("9") },
  valid_from: at, valid_until: until, frozen_at: at, signed_at: null, signature_id: null, required_review_ids: [uid(60), uid(62)], common_reading: null, ...extra,
});
const packaged = {
  report_version_id: versionId, version: 5, version_number: 2, report_id: uid(12), review_case_id: caseId, title: workspace.report.title, state: "ready_to_sign", report_text: text,
  instrument_refs: [{ market: "TWSE", instrument_code: "2330", instrument_type: "equity" }],
  decisions: [{ recommendation_version_id: uid(50), action: "entry", rationale: "合成建議理由", valid_from: at, valid_until: until, messages: [{ channel: "legendflow", body: "【2330】合成對客訊號", template_version: "v5" }] }],
  attachments: [{ role: "common_research", name: "正式研究報告", published: true, artifact: null }, { role: "internal_source", name: "決策來源附件 1", published: false, artifact: null }],
  common_reading: null, reviews: [], missing_reviews: [], blockers: [], signing_method: { kind: "provider_session", synthetic: true, policy_status: "pending_approval" },
};
const outcome = {
  report_version_id: versionId, version_number: 2, report_id: uid(12), review_case_id: caseId, title: workspace.report.title, state: "signed", report_content_sha256: hash("a"), bundle_manifest_sha256: hash("b"), checked_at: at,
  signature: { state: "verified", can_query: false, can_retry: false, revoked_at: null, evidence: { signature_id: uid(71), signer_id: uid(1), signed_at: at, verified_at: at, content_sha256: hash("a"), bundle_sha256: hash("b"), signed_file_sha256: hash("f"), matches_report: true },
    attempts: [{ signature_request_id: uid(70), state: "verified", signer_id: uid(1), requested_at: at, expires_at: until, reason_code: null, last_queried_at: null, receipts: [] }] },
  reading: { state: "blocked", report_stored: true, published: false, readable: false, recipient_count: 0, stopped_count: 0, published_at: null, publication_ids: [], failure_code: "bundle_not_registered" },
  delivery: { waiting_count: 1, items: [{ recommendation_version_id: uid(50), publication_id: null, state: "waiting_basis", delivered: 0, unknown: 0, failed: 0, stopped: 0, waiting: 0 }] },
  blocker: { code: "decision_conflict", detail: "已簽署但未發布。決策來源有未處置的版本衝突。", owner_role: "research_supervisor", open: "decision", target_id: uid(40) }, timeline: [{ at, event: "frozen", ref: null }, { at, event: "requested", ref: uid(70) }],
};

const pendingOutcome = {
  ...outcome, state: "signature_pending", blocker: null,
  signature: { ...outcome.signature, state: "unknown", can_query: true, evidence: null,
    attempts: [{ ...outcome.signature.attempts[0], state: "unknown" }] },
  reading: { ...outcome.reading, state: "not_ready", failure_code: null },
};
const signPath = `/api/v1/report-versions/${versionId}/signature`;
const queryPath = `/api/v1/report-versions/${versionId}/signature-query`;

function answer(path, state) {
  switch (path) {
    case "/health/ready": return { status: "ready", modules: ["M06", "M07"].map((module_id) => ({ module_id, status: "loaded" })) };
    case "/internal/platform/dev-identities": return { items: [signer] };
    case `/api/v1/review-cases/${caseId}/research-workbench`: return workspace;
    case `/api/v1/review-cases/${caseId}`: return { id: caseId, version: 5, state: "assigned", candidate_id: uid(11), assignee_id: uid(1), professional_reviewer_id: null, compliance_review_required: false,
      current_report_version_id: null, pending_revision_ids: [], source_version_stale: false, allowed_actions: [] };
    case `/api/v1/report-versions/${versionId}`:
      if (state.pending) return report(versionId, "MODEL-SYN-01", { version: 6, state: "signature_pending", allowed_actions: [] });
      return state.signed ? report(versionId, "MODEL-SYN-01", { version: 7, state: "signed", signature_id: uid(71), signed_at: at, allowed_actions: [] }) : report(versionId, "MODEL-SYN-01");
    case `/api/v1/report-versions/${versionId}/signing-package`: return packaged;
    case `/api/v1/report-versions/${versionId}/signing-candidates`: return { items: state.single ? [] : [{ ...report(uid(22), "MODEL-SYN-02"), title: "同一研究的另一筆合成決策", blocked_reason: null }] };
    case `/api/v1/report-versions/${versionId}/signing-outcome`: return state.pending ? pendingOutcome : outcome;
    case "/api/v1/people/work-items": return { items: [], policy: {}, signing_qualification: { qualified: true, blocking_reason: null, tenant_id: uid(2), actor_id: uid(1), report_version_id: versionId, report_revision: 5,
      credential_id: uid(3), valid_until: until, service_scope: { role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential", resource_id: versionId } } };
    case "/api/v1/decision-cases": return { items: [], next_after_id: null, counts: { pending: 0, needs_evidence: 0, returned: 0, quarantined: 0 }, source_quarantine: [] };
    default: return { items: [] };
  }
}

for (const [width, height] of [[1440, 900], [1280, 800]]) {
  test(`research, signing and its outcome stay readable and keyboard operable at ${width}x${height}`, {
    // The hosted job runs it at the candidate SHA. A development VM reports a skip, not a pass.
    skip: process.env.GITHUB_ACTIONS || process.env.RESEARCH_SCREENSHOTS ? false : "needs hosted Chrome", timeout: 120_000,
  }, async (t) => {
    const { chromium } = await import("playwright");
    const browser = await chromium.launch({ headless: true, channel: "chrome" });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width, height }, locale: "zh-TW", timezoneId: "Asia/Taipei" });
    const posts = [], failures = [], state = { pending: false, signed: false };
    page.on("pageerror", (error) => failures.push(String(error)));
    await page.route("**/*", (route) => {
      const request = route.request();
      const { pathname } = new URL(request.url());
      if (pathname === "/admin/") return route.fulfill({ contentType: "text/html", body: readFileSync(new URL("index.html", dist), "utf8") });
      if (pathname.startsWith("/admin/")) return route.fulfill({ path: fileURLToPath(new URL(pathname.slice("/admin/".length), dist)) });
      if (request.method() === "POST") {
        posts.push(pathname);
        if (pathname === signPath) {
          state.pending = true;
          state.correlation = request.headers()["x-correlation-id"];
          return route.fulfill({ status: 503, json: { status: 503, code: "signature_session_unconfirmed", retryable: true } });
        }
        if (pathname === queryPath && state.pending) {
          assert.deepEqual(request.postDataJSON(), { signature_request_id: uid(70) });
          state.pending = false;
          state.signed = true;
          return route.fulfill({ json: { result: "established" } });
        }
        return route.fulfill({ json: {} });
      }
      if (pathname.startsWith("/api/v1/operations/recovery")) {
        const detail = { kind: "signature", related_id: versionId, id: uid(70), correlation_id: state.correlation,
          allowed_actions: [], timeline: [], version: 2, ...(state.pending
            ? { domain_state: "pending", state: "unknown" } : { domain_state: "verified", state: "succeeded" }) };
        return route.fulfill({ json: pathname.endsWith("/recovery") ? { items: [detail], next_after: null } : detail,
          headers: { ETag: '"2"' } });
      }
      const json = answer(pathname, state);
      return route.fulfill({ json, headers: { ETag: JSON.stringify(String(json.version ?? 5)) } });
    });
    const image = async (name) => {
      if (process.env.RESEARCH_SCREENSHOTS) await page.screenshot({ path: join(process.env.RESEARCH_SCREENSHOTS, `${name}-${width}.png`), fullPage: true });
    };
    const fits = async (name) => {
      const size = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
      t.diagnostic(`${process.env.UX5_SHA ?? "local"} ${name} ${width}x${height} page ${size.join("/")}`);
      assert.ok(size[0] <= size[1], `${name} must not scroll the page sideways: ${size}`);
      await image(name);
    };

    await page.goto(`https://synthetic.invalid/admin/?as=analyst-signer#/reviews/${caseId}`);
    const bench = page.locator(".research-workbench");
    await bench.getByText("可確認內容").waitFor();
    await bench.getByText("重要變更：").first().waitFor();
    await bench.getByText("對客訊號有變更").waitFor();
    await fits("S06.1");
    await bench.getByText("內部來源 1 件").waitFor();
    await bench.getByRole("button", { name: "上傳並建立新版本" }).scrollIntoViewIfNeeded();
    await fits("S06.2");

    // Keyboard only, from the reviewed content to the signing page.
    const confirm = bench.getByRole("button", { name: "確認內容並前往簽署" });
    assert.ok(await confirm.isDisabled());
    await bench.getByLabel("本版支持這次決策").focus();
    await page.keyboard.press("Space");
    await confirm.focus();
    await page.keyboard.press("Enter");
    const query = page.getByRole("button", { name: "查詢本人簽署資格" });
    await query.waitFor();
    assert.deepEqual(posts, [`/api/v1/report-versions/${versionId}/freeze`]);
    await query.focus();
    await page.keyboard.press("Enter");
    await page.getByRole("heading", { name: /^整包預覽/ }).waitFor();
    await page.getByText("本次共簽署 1 件，排除 1 件").waitFor();
    const sign = page.getByRole("button", { name: "確認簽署（簽署後自動發布）" });
    assert.ok(await sign.isDisabled());
    await fits("S07.1");
    state.single = true;
    await page.getByRole("button", { name: "重新查詢簽署資格" }).click();
    await page.getByText("本次共簽署 1 件，排除 1 件").waitFor({ state: "hidden" });
    await page.getByRole("heading", { name: /^整包預覽/ }).waitFor();
    await page.getByLabel(/^我已檢視此版本/).focus();
    await page.keyboard.press("Space");
    assert.ok(await sign.isEnabled());

    await sign.click();
    await page.getByRole("button", { name: "查詢原筆簽署" }).click();
    await page.getByRole("heading", { name: "簽署結果與發布" }).waitFor();
    assert.equal(await page.locator("[data-fact]").count(), 3);
    await page.locator('[data-fact="signature"]').getByText("結果未知", { exact: true }).waitFor();
    assert.ok(await page.getByRole("button", { name: /確認簽署/ }).isDisabled());
    assert.equal(await page.getByRole("button", { name: "返回簽署重試" }).count(), 0);
    await fits("S07.2-unknown");
    await page.getByRole("button", { name: "查詢原簽署" }).click();
    await page.getByRole("heading", { name: "發布阻塞" }).waitFor();
    await page.getByText("與報告版本一致", { exact: true }).waitFor();
    assert.equal(await page.getByRole("button", { name: "查詢原簽署" }).count(), 0);
    assert.ok(await page.getByRole("button", { name: /確認簽署/ }).isDisabled());
    await fits("S07.2");
    assert.deepEqual(posts, [`/api/v1/report-versions/${versionId}/freeze`, signPath, queryPath]);

    // A separate returned draft. Exercise the real command, refreshed summary and history selector.
    const returnedId = uid(13), returnedPath = `/api/v1/review-cases/${returnedId}`;
    const issue = workspace.resolved_issues[0];
    let answered = false;
    await page.route(url => url.pathname === returnedPath || url.pathname.startsWith(returnedPath + "/"), route => {
      const request = route.request();
      const { pathname, searchParams } = new URL(request.url());
      if (pathname === returnedPath) {
        return route.fulfill({ json: { ...answer(`/api/v1/review-cases/${caseId}`, state), id: returnedId } });
      }
      const submitting = request.method() === "POST";
      if (submitting) {
        assert.equal(pathname, returnedPath + "/issue-responses");
        assert.equal(request.headers()["if-match"], '"11"');
        assert.deepEqual(request.postDataJSON(), { responses: [{ issue_id: issue.id, response: "已於第 2 行補入" }] });
        answered = true;
      } else if (pathname !== returnedPath + "/research-workbench") return route.fallback();
      const history = searchParams.get("version_id") === draftId;
      return route.fulfill({ status: submitting ? 201 : 200, headers: { ETag: history ? '"100000000000000012"' : answered ? '"12"' : '"11"' },
        json: { ...workspace, review_case_id: returnedId, stage: answered ? "review_required" : "source_insufficient",
          case_version: answered ? 6 : 5, selected_version_id: history ? draftId : versionId, allowed_upload: !history,
          versions: [revision(versionId, 2, { state: "draft", reviews: [], publication_scope_pending: true }), workspace.versions[1]],
          allowed_actions: history ? [] : [...workspace.allowed_actions, ...(answered ? [] : ["respond_issues"])],
          signing: null, resolved_issues: [],
          open_issues: [{ ...issue, state: answered ? "answered" : "open", rounds: issue.rounds.slice(0, answered ? 2 : 1) }] } });
    });
    await page.goto(`https://synthetic.invalid/admin/?as=analyst-signer#/reviews/${returnedId}`);
    await bench.getByLabel("回覆與變更位置").fill("已於第 2 行補入");
    await bench.getByRole("button", { name: "送回覆核" }).click();
    const summary = bench.locator(".research-brief");
    await summary.getByText("已回覆，待原提出職務確認", { exact: true }).waitFor();
    assert.ok(answered);
    assert.equal(await summary.locator("dd").nth(2).textContent(), "專業覆核");
    assert.match(await summary.locator("dd").nth(3).textContent(), /確認.*退回/);
    assert.equal(await bench.getByRole("button", { name: "送回覆核" }).count(), 0);
    assert.equal(await bench.getByText("基底版本過舊").count(), 0);
    assert.ok(await bench.getByLabel("編修文件").isEnabled());
    await fits("S06.1-answered");
    await bench.getByLabel("查看報告版本").selectOption(draftId);
    await bench.getByText(/目前檢視歷史版本 v1/).waitFor();
    assert.equal(await bench.getByText(/此版可編修及覆核/).count(), 0);
    await fits("S06.1-history");
    assert.deepEqual(failures, []);
  });
}
