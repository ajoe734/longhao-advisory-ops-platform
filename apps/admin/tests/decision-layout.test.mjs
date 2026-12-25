// S05.1 and S05.2 in Chrome at 1440x900 and 1280x800, zh-TW, from the built App.
// Run npm run build first. All answers are synthetic and nothing leaves the page.
// Set DECISION_SCREENSHOTS to a directory to keep the images.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const dist = new URL("../dist/", import.meta.url);
const uid = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z";
const instrument = { market: "TWSE", instrument_code: "2330" };
const portfolio = { kind: "model", portfolio_ref: "MODEL-SYN-01", agent_ref: "AGENT-SYN-MODEL", owner_ref: "合成投資公司甲", pool_ref: "POOL-SYN" };
const event = {
  event_id: uid(1), event_version: 1, payload_sha256: "a".repeat(64), portfolio, instrument, decision_type: "increase",
  rationale: "合成決策理由", data_at: at, decided_at: at, executed_at: at, research_at: null,
  before: [{ instrument, weight_pct: "10" }], after: [{ instrument, weight_pct: "12" }], evidence: [{ asset_id: uid(3), sha256: "b".repeat(64) }],
};
const change = { instrument, before_pct: "10", after_pct: "12", delta_pct: "2" };
const conflict = {
  payload_sha256: "c".repeat(64), event_version: 2, received_at: at, resolved_at: null, resolution: null, resolution_reason: null,
  resolved_by: null, query_state: "confirmed", query_reason: "DECISION_SOURCE_CONFIRMED", authority_sha256: "c".repeat(64),
  source_time: at, queried_at: at, changed_fields: ["event_version", "rationale"], conflicting_rationale: "來源更正後的理由（合成）",
};
const detail = {
  id: uid(4), version: 5, state: "handed_off", event, changes: [change], received_at: at, event_received_at: at,
  owner_actor_id: uid(7), assigned_analyst_id: uid(7), review_case_id: uid(8), eligible_analysts: [], linked_research: null,
  allowed_actions: ["query_source", "retain_original", "adopt_version", "decline", "set_deadline", "classify_anomaly"], formal_research: [],
  member_binding: null, conflicts: [conflict], conflict_pending: true, timeline: [], source_block: null, source_history: [],
  next_step: "resolve_conflict", deadline: null, evidence_requests: [], superseded_versions: [],
  anomalies: [{ target_payload_sha256: "c".repeat(64), open: true, system_classes: ["content_conflict"], added: [
    { anomaly_class: "time_reversed", reason: "附件日期晚於決策（合成）", recorded_by: uid(9), recorded_at: at }] }],
};
const row = (number, extra = {}) => ({
  id: uid(number), event_id: number === 4 ? event.event_id : uid(number + 100), event_version: 1, portfolio, instrument, state: "received", decision_type: "increase",
  data_at: at, decided_at: at, received_at: at, primary_change: change, linked_report_version_id: null, review_case_id: null,
  conflict_pending: false, source_block: null, owner_actor_id: null, assigned_analyst_id: null, due_at: null, next_step: "take", ...extra,
});
const status = {
  decision_case_id: uid(4), case_version: 5, checked_at: at, source: { state: "current", reason_code: null, source_time: null, source_version: null },
  evidence: [{ asset_id: uid(3), sha256: "b".repeat(64), state: "available" }], receipt_count: 2,
  receipts: [{ received_at: at, payload_sha256: "a".repeat(64), kind: "original" }, { received_at: at, payload_sha256: "c".repeat(64), kind: "conflict" }],
  impact: { state: "none", unsigned_reports: 1, signed_reports: 0, publications: [] }, excluded_research: [],
};

function answer(path) {
  switch (path) {
    case "/health/ready": return { status: "ready", modules: [{ module_id: "M05", status: "loaded" }] };
    case "/internal/platform/dev-identities": return { items: [{
      key: "research-supervisor", label: "研究主管（合成）", actor_id: uid(9), roles: ["research_supervisor"], group: "test",
      authorization: "synthetic-supervisor",
    }] };
    case "/api/v1/decision-cases": return {
      items: [row(4, { conflict_pending: true, next_step: "resolve_conflict", assigned_analyst_id: uid(7), state: "handed_off", review_case_id: uid(8) }), row(5), row(6)],
      next_after_id: null, counts: { pending: 2, needs_evidence: 0, returned: 0, quarantined: 2 },
      source_quarantine: [{
        event_id: uid(10), event_version: 1, portfolio_kind: "model", payload_sha256: "e".repeat(64), reason_code: "DECISION_TIME_ORDER",
        received_at: at, resolved_at: null, source_time: null, correlation_id: uid(11), system_classes: ["time_reversed"],
        correction_fields: ["data_at", "decided_at", "executed_at", "research_at"],
      }],
    };
    case `/api/v1/decision-cases/${uid(4)}`: return detail;
    case `/api/v1/decision-cases/${uid(4)}/source-status`: return status;
    default: return { items: [] };
  }
}

for (const [width, height] of [[1440, 900], [1280, 800]]) {
  test(`decision queue and source repair stay readable and keyboard operable at ${width}x${height}`, {
    // The hosted job runs it at the candidate SHA. A development VM reports a skip, not a pass.
    skip: process.env.GITHUB_ACTIONS || process.env.DECISION_SCREENSHOTS ? false : "needs hosted Chrome", timeout: 120_000,
  }, async (t) => {
    const { chromium } = await import("playwright");
    const browser = await chromium.launch({ headless: true, channel: "chrome" });
    t.after(() => browser.close());
    const page = await browser.newPage({ viewport: { width, height }, locale: "zh-TW", timezoneId: "Asia/Taipei" });
    const posts = [], failures = [];
    page.on("pageerror", (error) => failures.push(String(error)));
    await page.route("**/*", (route) => {
      const request = route.request();
      const { pathname } = new URL(request.url());
      if (pathname === "/admin/") return route.fulfill({ contentType: "text/html", body: readFileSync(new URL("index.html", dist), "utf8") });
      if (pathname.startsWith("/admin/")) return route.fulfill({ path: fileURLToPath(new URL(pathname.slice("/admin/".length), dist)) });
      if (request.method() === "POST") {
        posts.push(request.postDataJSON());
        return route.fulfill({ status: 503, json: { code: "DECISION_SOURCE_QUERY_UNKNOWN", detail: "來源查詢未完成", correlation_id: "corr-1" } });
      }
      return route.fulfill({ json: answer(pathname), headers: { ETag: '"5"' } });
    });
    await page.goto("https://synthetic.invalid/admin/?as=research-supervisor#/research/candidates/decision-inbox");
    const table = page.getByRole("table", { name: "決策事件" });
    await table.waitFor();
    const image = async (name) => {
      if (process.env.DECISION_SCREENSHOTS) {
        await page.screenshot({ path: join(process.env.DECISION_SCREENSHOTS, `${name}-${width}.png`), fullPage: true });
      }
    };
    const fits = async (name) => {
      const size = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
      t.diagnostic(`${name} ${width}x${height} page ${size.join("/")}`);
      assert.ok(size[0] <= size[1], `${name} must not scroll the page sideways: ${size}`);
    };
    assert.equal(await table.getByRole("columnheader").count(), 7);
    await page.getByText("異常分類 時間倒置 · 須更正或補上 資料時點、決策時點、模型執行時點、來源研究時點").waitFor();
    await fits("S05.1");
    await image("S05.1");

    // Keyboard only, from the row to the repair command.
    await page.getByRole("button", { name: event.event_id }).focus();
    await page.keyboard.press("Enter");
    const panel = page.locator(".decision-detail");
    await panel.getByText("原事件與重送版本對照（唯讀原始）").waitFor();
    assert.equal(await page.evaluate(() => document.activeElement?.id), "decision-detail-title");
    await panel.getByText("尚未對客").waitFor();
    await panel.getByText("系統分類：同編號異內容").waitFor();
    await fits("S05.2");
    await image("S05.2");
    await panel.getByLabel("選擇操作").selectOption("adopt_version");
    await panel.getByLabel("操作原因").fill("已核驗第 2 版");
    page.once("dialog", (dialog) => { assert.match(dialog.message(), /v1 改採 v2/); void dialog.accept(); });
    await panel.getByRole("button", { name: "確認送出" }).press("Enter");
    // The answer is lost. The same command stays locked until the case has been read again.
    await panel.getByText("結果未知").first().waitFor();
    assert.equal(posts.length, 1);
    assert.equal(posts[0].target_payload_sha256, "c".repeat(64));
    assert.equal(await panel.getByRole("button", { name: "重送原操作" }).count(), 0);
    assert.ok(await panel.getByLabel("操作原因").isDisabled());
    assert.equal(await panel.getByLabel("操作原因").inputValue(), "已核驗第 2 版");
    await fits("S05.2 unknown");
    await image("S05.2-unknown");
    assert.deepEqual(failures, []);
  });
}
