import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
FEATURE = ROOT / "apps" / "admin" / "src" / "features" / "customer_identity_application"


def test_ui_exports_required_screens_and_all_state_labels():
    index = (FEATURE / "index.ts").read_text(encoding="utf-8")
    assert all(name in index for name in ("CustomerSearch", "Customer360", "ApplicationTimeline", "MergeReview"))
    types = (FEATURE / "types.ts").read_text(encoding="utf-8")
    for state in ("loading", "empty", "denied", "stale", "conflict", "processing", "error", "ready"):
        assert f'kind: "{state}"' in types


def test_ui_does_not_treat_degraded_source_as_empty():
    source = (FEATURE / "Customer360.tsx").read_text(encoding="utf-8")
    assert "不可解讀為零筆資料" in source
    assert 'source.source_status === "available"' in source
    assert "allowed_actions" in source


def test_ui_has_keyboard_focus_and_non_color_status_text():
    css = (FEATURE / "styles.css").read_text(encoding="utf-8")
    timeline = (FEATURE / "ApplicationTimeline.tsx").read_text(encoding="utf-8")
    assert ":focus-visible" in css
    assert "目前階段" in timeline
    assert 'role="status"' in timeline


# Exercise the production bundle and its real routes. Only the HTTP boundary and
# native browser dialogs are synthetic. CI's Python job precedes npm install.
ADMIN = ROOT / "apps" / "admin"


@pytest.fixture(scope="module")
def admin_bundle():
    if not shutil.which("node") or not (ADMIN / "node_modules/jsdom").is_dir():
        pytest.skip("Install apps/admin dependencies to run the offline App interaction suite")
    subprocess.run(["npm", "run", "build"], cwd=ADMIN, check=True, timeout=120)


APP = r"""
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setTimeout as delay } from "node:timers/promises";
import { JSDOM } from "jsdom";

const dom = new JSDOM(readFileSync("dist/index.html", "utf8"), {
  url: "https://example.invalid/admin/?as=operator#/customers", pretendToBeVisual: true,
});
for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement",
  "Element", "AbortController", "FormData"]) globalThis[key] = dom.window[key];
const find = selector => document.querySelector(selector);
const button = label => [...document.querySelectorAll("button")].find(b => b.textContent.trim() === label);
const text = () => document.querySelector(".screen")?.textContent ?? "";
async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check) + " — " + text());
}
function change(input, value) {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value").set.call(input, value);
  input.dispatchEvent(new Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
}
const confirmations = [];
window.confirm = message => { confirmations.push(message); return true; };
window.scrollTo = () => {};
// jsdom has no native modal implementation.
window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new Event("close")); };
const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z";
const base = { tenant_id: id(1), created_at: at, updated_at: at, version: 1, allowed_actions: [] };
const customer = { ...base, id: id(2), status: "active", display_name: "合成客戶" };
const actor = { actor_id: id(3), key: "operator", group: "合成", label: "營運", actor_type: "human",
  roles: ["cms_operator", "cms_supervisor"], authorization: "synthetic-operator" };
const viewer = { ...actor, key: "viewer", actor_id: id(4), roles: ["internal_auditor"], authorization: "synthetic-reader" };
const receipt = { ...base, id: id(5), customer_id: customer.id, event_id: id(6), event_version: 1,
  submission_state: "submitted", state: "validated", occurred_at: "2026-12-12T01:00:00Z",
  answers_version: "Q-01", answer_sha256: "a".repeat(64), answer_snapshot_asset_id: id(7), reason_code: null,
  attachments: [{ asset_id: id(8), attachment_version: 1, media_type: "application/pdf", sha256: "b".repeat(64), state: "readable" }],
  inconsistency_codes: [], consents: [], duplicate_review_case_ids: [], allowed_actions: ["request_legendflow_correction"] };
const merge = { ...base, id: id(9), source_customer_id: customer.id, target_customer_id: id(10),
  proposer_id: id(11), reviewer_id: null, status: "proposed", allowed_actions: ["decide_customer_merge"] };
const sources = [];
const writes = [], reads = [], unexpected = [];
const registrationPath = "/api/v1/legendflow/registrations/" + receipt.id;
const mergePath = "/api/v1/customer-merges/" + merge.id;
const json = value => Response.json(value, { headers: { ETag: '"' + value.version + '"' } });
const failure = status => Response.json({ status, code: "synthetic", detail: "private-detail",
  correlation_id: id(12), retryable: false }, { status });
let searchStatus = 200, beforeRead = () => {}, readStatus = 200, post = () => failure(503);
const queue = [];
globalThis.fetch = async (url, init) => {
  if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M01", status: "loaded" }] });
  if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor, viewer] });
  const auth = init.headers.get("Authorization");
  if (![actor.authorization, viewer.authorization].includes(auth)) { unexpected.push(url); return failure(401); }
  if (init.method && init.method !== "GET") {
    writes.push({ url, auth, method: init.method, headers: init.headers, body: JSON.parse(init.body) });
    return post(writes.at(-1));
  }
  reads.push(url);
  if (url === "/api/v1/customers?limit=50") return searchStatus !== 200 ? failure(searchStatus) : Response.json({ items: [customer], as_of: at });
  if (url === "/api/v1/customers/" + customer.id + "/360") return json({ customer, sources });
  if (url === registrationPath) await beforeRead();
  if (url === registrationPath) return readStatus !== 200 ? failure(readStatus)
    : json(auth === actor.authorization ? receipt : { ...receipt, allowed_actions: [], duplicate_review_case_ids: [] });
  if (url === mergePath) return json(merge);
  if (url === "/api/v1/subscriptions/plans") return Response.json({ items: [] });
  if (url === "/api/v1/applications?limit=50") return queue.shift() ?? failure(503);
  unexpected.push(url);
  return failure(404);
};
async function openCustomer() {
  await until(() => button("開啟"));
  button("開啟").click();
  await until(() => button("開啟收件"));
}
async function lookup() {
  change(find('.screen input[placeholder="UUID"]'), receipt.id);
  await delay(5);
  button("開啟收件").click();
  await until(() => text().includes(receipt.answers_version) || find('[data-state="denied"]'));
}
async function correct() {
  // The UX4 repro uses its prefilled inline form. UX5 requires an explicit selection.
  if (button("提出更正要求")) {
    button("提出更正要求").click();
    await until(() => find('dialog[open] input[value="attachments"]'));
    find('dialog input[value="attachments"]').click();
    change(find('dialog input[name="reason_code"]'), "請回網站更正附件日期");
    await delay(10);
  }
  const send = button("送出更正要求");
  assert.ok(send && !send.disabled, "correction must be actionable");
  send.click();
}
await import("./dist/" + new URL(find('script[type="module"]').src).pathname.replace("/admin/", ""));
try {
"""


def run_app(scenario):
    result = subprocess.run(
        ["node", "--input-type=module"], cwd=ADMIN,
        input=APP + scenario + "\nassert.deepEqual(unexpected, []);\n} finally { window.close(); }",
        text=True, capture_output=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr[-3000:]


def test_document_unreadable_stops_correction_until_source_rechecked(admin_bundle):
    run_app(r"""
    receipt.state = "attachment_unreadable";
    receipt.inconsistency_codes = ["attachment_unreadable"];
    receipt.attachments[0].state = "unreadable";
    await openCustomer();
    await lookup();
    assert.ok(!button("送出更正要求") && !button("提出更正要求"), "unreadable source must block correction");
    assert.match(text(), /文件不可讀.*來源待查/s);
    assert.match(text(), /網站提交時間.*09:00.*本地接收時間.*10:00/s);
    receipt.state = "validated";
    receipt.attachments[0].state = "readable";
    receipt.inconsistency_codes = [];
    Object.assign(receipt, { version: 2, event_version: 2, answers_version: "Q-02" });
    button("查來源證據").click();
    await until(() => find('[data-state="changed"]'));
    button("比較差異").click();
    await until(() => button("核對新版"));
    assert.match(text(), /Q-01.*Q-02/s);
    button("核對新版").click();
    await until(() => button("提出更正要求"));
    assert.equal(writes.length, 0);
    """)


def test_version_changed_during_review_does_not_send_on_new_etag(admin_bundle):
    run_app(r"""
    await openCustomer();
    await lookup();
    Object.assign(receipt, { version: 2, event_version: 2, answers_version: "Q-02" });
    await correct();
    await until(() => writes.length || find('[data-state="changed"]'));
    assert.equal(writes.length, 0, "old review must not be posted with freshly read ETag");
    button("比較差異").click();
    await until(() => button("核對新版"));
    assert.match(text(), /請回網站更正附件日期/);
    assert.ok(!button("送出更正要求"));
    button("核對新版").click();
    await until(() => button("提出更正要求"));
    button("提出更正要求").click();
    await until(() => find("dialog[open]"));
    assert.equal(find('input[name="reason_code"]').value, "");
    assert.equal(find('input[value="attachments"]').checked, false);
    assert.equal(writes.length, 0);
    """)


def test_unknown_notification_rechecks_only_original_receipt(admin_bundle):
    run_app(r"""
    await openCustomer();
    await lookup();
    post = () => { throw new TypeError("connection lost"); };
    await correct();
    await until(() => writes.length === 1);
    await until(() => find('[data-state="unknown"]') || find(".action-error"));
    assert.ok(find('[data-state="unknown"]'), "lost response is not a definite failure");
    const sent = writes[0];
    assert.equal(sent.url, registrationPath + "/correction-requests");
    assert.equal(sent.method, "POST");
    assert.equal(sent.headers.get("If-Match"), '"1"');
    assert.equal(sent.auth, actor.authorization);
    assert.deepEqual(sent.body, { requested_fields: ["attachments"], reason_code: "請回網站更正附件日期" });
    assert.ok(text().includes(sent.headers.get("Idempotency-Key")));
    assert.match(text(), /通知結果待查/);
    assert.ok(!button("送出更正要求") && !button("提出更正要求"));
    const count = reads.length;
    button("查詢原筆").click();
    await until(() => reads.length > count && find('[data-state="unknown"]'));
    assert.deepEqual(reads.slice(count), [registrationPath]);
    assert.equal(writes.length, 1);
    assert.ok(!button("提出更正要求"));
    """)


def test_queued_request_is_not_delivery_or_resubmitted_on_return(admin_bundle):
    run_app(r"""
    await openCustomer();
    await lookup();
    post = ({body}) => Response.json({ ...base, id: id(13), registration_id: receipt.id, customer_id: customer.id,
      original_answers_version: receipt.answers_version, ...body, state: "queued", provider_reference: null }, { status: 202 });
    await correct();
    await until(() => find('[data-state="pending"]'));
    assert.ok(text().includes(id(13)));
    assert.match(text(), /已有未結要求/);
    assert.ok(confirmations.some(msg => msg.includes(receipt.id) && msg.includes("請回網站更正附件日期")));
    location.hash = "/customers";
    await openCustomer();
    await lookup();
    assert.ok(find('[data-state="pending"]'));
    assert.ok(!button("提出更正要求"));
    change(find(".identity select"), "viewer");
    await until(() => find(".screen input")?.value === "" && button("開啟收件"));
    await lookup();
    assert.ok(!text().includes(id(13)) && !button("提出更正要求"));
    assert.equal(writes.length, 1);
    """)


def test_server_412_discards_decision_and_revocation_hides_evidence(admin_bundle):
    run_app(r"""
    await openCustomer();
    await lookup();
    post = () => {
      Object.assign(receipt, { version: 2, event_version: 2, answers_version: "Q-02" });
      return failure(412);
    };
    await correct();
    await until(() => find('[data-state="changed"]'));
    assert.equal(writes.length, 1);
    button("比較差異").click();
    await until(() => button("核對新版"));
    assert.match(text(), /請回網站更正附件日期/);
    button("核對新版").click();
    await until(() => button("提出更正要求"));
    readStatus = 403;
    await correct();
    await until(() => find('[data-state="denied"]'));
    assert.equal(writes.length, 1);
    assert.ok(!text().includes(receipt.answer_sha256) && !text().includes("private-detail"));
    assert.ok(!button("提出更正要求"));
    """)


@pytest.mark.parametrize("wrong_field", ["tenant_id", "customer_id", "id"])
def test_receipt_must_belong_to_active_customer_and_tenant(admin_bundle, wrong_field):
    run_app(f'receipt.{wrong_field} = id(99);' + r"""
    receipt.duplicate_review_case_ids = [merge.id];
    await openCustomer();
    change(find('.screen input[placeholder="UUID"]'), id(5));
    await delay(10);
    button("開啟收件").click();
    await until(() => find('[data-state="denied"]') || text().includes(receipt.answer_sha256));
    assert.ok(!text().includes(receipt.answer_sha256) && !button("提出更正要求"));
    assert.ok(!reads.includes(mergePath));
    assert.equal(writes.length, 0);
    """)


def test_application_queue_failure_retry_and_customer_context(admin_bundle):
    run_app(r"""
    const item = { ...base, id: id(16), customer_id: customer.id, state: "customer_signed",
      kyc_status: "pending", suitability_status: "pending", business_clearance: "pending", payment_status: "pending" };
    sources.push({ source: "contracts", source_status: "available", last_success_at: at, items: [
      { contract_id: id(17), state: "effective", effective_at: at, service_count: 1 },
      { contract_id: id(18), state: "effective", effective_at: at, service_count: 2 }] },
      { source: "profile", source_status: "stale", last_success_at: at, items: null },
      { source: "services", source_status: "degraded", last_success_at: null, items: null });
    queue.push(failure(503), Response.json({ items: [item], as_of: at, next_cursor: null }));
    await until(() => button("開啟"));
    location.hash = "/applications";
    await until(() => text().includes("synthetic") || find('[data-state="failed"]'));
    assert.ok(find('[data-state="failed"]') && !find('[data-state="empty"]'));
    button("重新載入").click();
    await until(() => button("查看審查"));
    button("客戶 360").click();
    await until(() => button("開啟收件"));
    assert.match(text(), /多契約並行/);
    assert.ok(text().includes(id(17)) && text().includes(id(18)));
    assert.match(text(), /資料過期/);
    assert.ok(!text().includes("查看實際摘要（0）"));
    assert.ok(!reads.includes(registrationPath));
    """)


def test_merge_review_denied_or_revoked_cannot_decide(admin_bundle):
    run_app(r"""
    receipt.duplicate_review_case_ids = [merge.id];
    merge.allowed_actions = [];
    await openCustomer();
    await lookup();
    assert.ok(!reads.includes(mergePath));
    button("開啟合併覆核 " + merge.id).click();
    await until(() => text().includes(merge.target_customer_id));
    assert.ok(!button("核准合併") && !button("送出身分判定"));
    button("關閉覆核").click();
    await until(() => !find("dialog[open]"));
    readStatus = 403;
    button("查來源證據").click();
    await until(() => find('[data-state="denied"]'));
    assert.ok(!text().includes(merge.target_customer_id));
    assert.equal(writes.length, 0);
    """)


def test_authorized_independent_merge_reviewer_rejects_without_auto_link(admin_bundle):
    run_app(r"""
    receipt.duplicate_review_case_ids = [merge.id];
    await openCustomer();
    await lookup();
    button("開啟合併覆核 " + merge.id).click();
    await until(() => text().includes(merge.target_customer_id));
    assert.ok(!find('input[name="decision"]:checked'));
    find('input[value="reject"]').click();
    change(find('input[name="merge_reason"]'), "不同本人");
    await delay(10);
    post = () => {
      Object.assign(merge, { version: 2, status: "rejected", allowed_actions: [], reviewer_id: actor.actor_id });
      receipt.duplicate_review_case_ids = [];
      return json(merge);
    };
    button("送出身分判定").click();
    await until(() => writes.length && !text().includes(merge.id) && text().includes(receipt.answers_version));
    assert.equal(writes.length, 1);
    assert.equal(writes[0].url, mergePath + "/decision");
    assert.equal(writes[0].headers.get("If-Match"), '"1"');
    assert.deepEqual(writes[0].body, { decision: "reject", reason_code: "不同本人" });
    assert.ok(confirmations.some(msg => msg.includes(customer.id) && msg.includes(merge.target_customer_id)));
    """)


def test_412_without_visible_new_version_keeps_old_action_locked(admin_bundle):
    run_app(r"""
    await openCustomer();
    await lookup();
    post = () => failure(412);
    const count = reads.length;
    await correct();
    await until(() => reads.length >= count + 2 && (button("提出更正要求") || find('[data-state="failed"]')));
    assert.ok(!button("提出更正要求"), "old read after conflict cannot authorize another attempt");
    Object.assign(receipt, { version: 2, event_version: 2, answers_version: "Q-02" });
    button("重新載入").click();
    await until(() => find('[data-state="changed"]'));
    button("比較差異").click();
    await until(() => text().includes("請回網站更正附件日期"));
    assert.equal(writes.length, 1);
    """)


def test_account_change_during_preflight_does_not_dispatch_for_previous_actor(admin_bundle):
    run_app(r"""
    await openCustomer();
    await lookup();
    let resolve;
    beforeRead = () => new Promise(done => { resolve = done; });
    await correct();
    await until(() => resolve !== undefined);
    change(find(".identity select"), "viewer");
    await until(() => find(".screen input")?.value === "" && button("開啟收件"));
    beforeRead = () => {};
    resolve();
    await lookup();
    assert.equal(writes.length, 0);
    assert.ok(!button("提出更正要求") && !text().includes("請回網站更正附件日期"));
    """)


def test_gateway_failure_and_read_errors_never_unlock_unknown_submission(admin_bundle):
    run_app(r"""
    await openCustomer();
    await lookup();
    post = () => Response.json({ detail: "upstream unavailable" }, { status: 502 });
    await correct();
    await until(() => find('[data-state="unknown"]') || find('[data-state="failed"]'));
    assert.ok(find('[data-state="unknown"]'));
    readStatus = 503;
    button("查詢原筆").click();
    await until(() => find('[data-state="failed"]'));
    assert.ok(!button("提出更正要求"));
    readStatus = 200;
    button("重新載入").click();
    await until(() => find('[data-state="unknown"]'));
    assert.ok(!button("提出更正要求"));
    assert.equal(writes.length, 1);
    """)


def test_correction_draft_validation_cancel_and_technical_checksum_block(admin_bundle):
    run_app(r"""
    await openCustomer();
    await lookup();
    button("提出更正要求").click();
    await until(() => find("dialog[open]"));
    button("送出更正要求").click();
    await until(() => find('[data-state="invalid"] button'));
    find('[data-state="invalid"] button').click();
    assert.equal(document.activeElement.type, "checkbox");
    change(find('input[name="reason_code"]'), "日期待更正");
    await delay(10);
    button("關閉並保留草稿").click();
    button("提出更正要求").click();
    assert.equal(find('input[name="reason_code"]').value, "日期待更正");
    button("關閉並保留草稿").click();
    Object.assign(receipt, { version: 2, event_version: 2, answers_version: "Q-02",
      state: "data_inconsistent", inconsistency_codes: ["answer_sha256_mismatch"] });
    button("查來源證據").click();
    await until(() => find('[data-state="changed"]'));
    button("比較差異").click();
    await until(() => button("核對新版"));
    button("核對新版").click();
    await until(() => !find('[data-state="changed"]'));
    assert.match(text(), /文件校驗不符/);
    assert.ok(!button("提出更正要求"));
    assert.equal(writes.length, 0);
    """)


def test_search_recovery_and_denied_receipt_can_reauthorize_without_cross_case_results(admin_bundle):
    run_app(r"""
    searchStatus = 503;
    await until(() => text().includes("synthetic") || find('[data-state="failed"]'));
    assert.ok(find('[data-state="failed"]') && !find('[data-state="empty"]'));
    searchStatus = 200;
    button("重新載入").click();
    await openCustomer();
    readStatus = 403;
    await lookup();
    assert.ok(!text().includes(receipt.event_id));
    readStatus = 200;
    button("重新核對收件權限").click();
    await until(() => button("提出更正要求"));
    assert.equal(writes.length, 0);
    """)


def test_merge_changed_before_decision_does_not_apply_to_new_version(admin_bundle):
    run_app(r"""
    receipt.duplicate_review_case_ids = [merge.id];
    await openCustomer();
    await lookup();
    button("開啟合併覆核 " + merge.id).click();
    await until(() => find('input[value="approve"]'));
    find('input[value="approve"]').click();
    change(find('input[name="merge_reason"]'), "合成覆核依據");
    await delay(10);
    merge.version = 2;
    button("送出身分判定").click();
    await until(() => find('[data-state="changed"]'));
    assert.equal(writes.length, 0);
    button("比較差異").click();
    await until(() => button("重新核對身分"));
    button("重新核對身分").click();
    await until(() => find('input[value="approve"]'));
    assert.ok(!find('input[name="decision"]:checked'));
    assert.equal(writes.length, 0);
    """)
