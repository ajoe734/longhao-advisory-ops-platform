// UX5-MEMBER-DEV: WorkspaceDetail and WithdrawalPanel recovery after an "unknown
// result" (lost response). The old judgment cleared the pending command the
// instant "重讀資料" was clicked, before any reread even returned -- losing the
// original request's identifier on a failed reread, or falsely declaring
// recovery while the reread still showed the pre-command version, or (more
// subtly) while the reread showed a *newer* version produced by a completely
// unrelated command sharing the same aggregate version counter. The fix only
// clears it once a reread proves a strictly newer version AND a change matching
// this exact command's own submitted body, or once the resend (safe: same
// Idempotency-Key as the lost attempt) reaches a definitive result. A 412 locks
// the stale data (re-readable, not editable) until a verified newer version
// arrives, 429 is never treated as a definitive rejection, and a pending command
// is tracked per contract -- shared by WorkspaceDetail and WithdrawalPanel, and
// surviving navigating away and back -- so neither entry point can mint a second,
// distinct command while the first one's outcome is still unknown.
//
// From apps/admin: npm install --no-save --no-package-lock jsdom@26.1.0 vite@8.3.8
// node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";

// jsdom, vite, react and react-dom are only installed under apps/admin -- resolve
// them from there explicitly so this file runs with plain `node --test` from a
// clean checkout, instead of depending on a reviewer-only module-resolution hook.
const ADMIN_ROOT = fileURLToPath(new URL("../../../apps/admin/", import.meta.url));
const require = createRequire(pathToFileURL(join(ADMIN_ROOT, "package.json")));
const { JSDOM } = require("jsdom");
// react-dom probes `window`/`document` for native "input" event support
// exactly once, at module-load time, and caches the result for the rest of
// the process -- with no DOM globals yet (nothing has rendered), it would
// otherwise latch onto a legacy IE8-era polyfill path that only reacts to
// keyup/keydown/selectionchange, so a synthetic "input" event dispatched
// later in any test would silently never reach a controlled <input>'s
// onChange. Give it a throwaway window now so it probes correctly; every
// later per-test JSDOM window (via setupScreen) relies on that same cached
// result exactly as it already relies on click events working.
{
  const bootDom = new JSDOM("<main></main>");
  Object.assign(globalThis, { window: bootDom.window, document: bootDom.window.document });
}
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = require("vite");

const CONTRACT = "9d4b028d-9869-422c-8268-412424d707ac";
const BASE = `/api/v1/member-portfolio-workspaces`;

const AUTHORIZED = Object.freeze({
  id: "auth-0001", version: 1, scopes: ["member_portfolio_analysis"],
  profile_version: 1, policy_version: "synthetic-member-portfolio-v1", recorded_at: "2026-12-01T00:00:00Z",
});
const WITHDRAWN = Object.freeze({ ...AUTHORIZED, version: 2, scopes: [] });

function workspace(version, authorization = AUTHORIZED, extra = {}) {
  return {
    contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null,
    version, status: "active", policy_status: "TBD", policy_version: "synthetic-member-portfolio-v1",
    policy_sha256: "a".repeat(64), policy_text: "親帶專屬投組僅使用已授權的會員資料提供建議。",
    authorization, authorization_history: [], portfolio: null, source_history: [],
    entitlement_id: "ent-0001", entitlement_valid_until: "2027-01-01T00:00:00Z",
    decisions: [], adoption_reports: [], allowed_actions: ["set_member_portfolio_authorization"],
    ...extra,
  };
}

function portfolioRef(overrides = {}) {
  return {
    member_portfolio_ref: "ref-0001", advisor_id: "adv-0001", profile_version: 1, agent_ref: "agent-01",
    source_snapshot_id: "src-0001", source_ref: "holdings-01", source_kind: "authorized_member_snapshot",
    source_as_of: "2026-12-01T00:00:00Z", source_received_at: "2026-12-01T00:00:00Z",
    source_valid_until: "2027-12-01T00:00:00Z", source_sha256: "c".repeat(64),
    investment_condition_ref: "cond-01", bound_at: "2026-12-01T00:00:00Z",
    ...overrides,
  };
}

function queue(...responders) {
  const items = [...responders];
  return () => {
    const next = items.shift();
    if (!next) throw new Error("fetch queue exhausted");
    return next();
  };
}

const ok = (body) => Response.json(body);
const failed = (code, status) => Response.json({ code }, { status });
const lost = () => { throw new TypeError("synthetic network failure"); };

async function setupScreen(t, { showWithdrawal = false, detail, authorization, withdrawable, portfolio, decision } = {}) {
  const dom = new JSDOM("<main></main>");
  const { window } = dom;
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });

  const detailQueue = queue(...(detail ?? [() => ok(workspace(5))]));
  const authorizationQueue = queue(...(authorization ?? []));
  const withdrawableQueue = queue(...(withdrawable ?? []));
  const portfolioQueue = queue(...(portfolio ?? []));
  const decisionQueue = queue(...(decision ?? []));
  const calls = { detail: 0, authorization: 0, withdrawable: 0, portfolio: 0, decision: 0 };
  const authorizationKeys = [];
  const fetcher = async (url, options = {}) => {
    if (url === BASE) return ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 5, status: "active" }], next_cursor: null });
    if (url === `${BASE}/withdrawable-authorizations`) { calls.withdrawable++; return withdrawableQueue(); }
    if (url === `${BASE}/${CONTRACT}`) { calls.detail++; return detailQueue(); }
    if (url === `${BASE}/${CONTRACT}/authorization`) {
      calls.authorization++;
      authorizationKeys.push(options.headers["Idempotency-Key"]);
      return authorizationQueue();
    }
    if (url === `${BASE}/${CONTRACT}/portfolio`) { calls.portfolio++; return portfolioQueue(); }
    if (url.startsWith(`${BASE}/${CONTRACT}/decisions/`) && url.endsWith("/adoption-reports")) { calls.decision++; return decisionQueue(); }
    throw new Error(`unexpected fetch ${url}`);
  };

  const { MemberPortfolioScreen } = await import(pathToFileURL(join(screenOutDir, "screen.js")).href + `?t=${t.name}`);
  await act(() => app.render(createElement(MemberPortfolioScreen, { fetcher, showWithdrawal })));
  return { calls, authorizationKeys };
}

const find = (selector) => document.querySelector(selector);
const button = (label) => [...document.querySelectorAll("button")].find((item) => item.textContent === label);
async function until(check, description) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  assert.fail(`timed out waiting for ${description ?? check}`);
}
const click = async (label) => act(async () => { button(label).click(); });

let screenOutDir;

test.before(async () => {
  screenOutDir = await mkdtemp(ADMIN_ROOT + ".ux5-member-dev-test-");
  await build({
    root: ADMIN_ROOT, configFile: false, logLevel: "error",
    build: {
      outDir: screenOutDir,
      lib: { entry: { screen: "src/features/member_portfolio/MemberPortfolioScreen.tsx" }, formats: ["es"], fileName: (_, name) => name + ".js" },
      rolldownOptions: { external: ["react", "react/jsx-runtime"] },
    },
  });
});
test.after(async () => { await rm(screenOutDir, { recursive: true, force: true }); });

async function openWorkspaceDetail() {
  await until(() => button(CONTRACT));
  await click(CONTRACT);
  await until(() => find("h2")?.textContent.includes(CONTRACT));
}

test("a failed reread or one that still shows the pre-command version keeps the original request identifiable; only a newer version clears it", async (t) => {
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(5)),           // initial open
      lost,                             // 1st 重讀資料: GET itself fails
      () => ok(workspace(5)),           // 2nd 重讀資料: succeeds but still the pre-command version
      () => ok(workspace(6, WITHDRAWN)), // 3rd 重讀資料: a newer version -- the lost command did apply
    ],
    authorization: [lost],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));
  assert.ok(button("重送原請求") && button("重讀資料"), "the pending command must stay resendable after a lost response");

  await click("重讀資料");
  await until(() => calls.detail === 2);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "a reread that itself fails must not clear the unknown-result banner",
  );
  assert.ok(find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"), "the original command must still be flagged unresolved");

  await click("重讀資料");
  await until(() => calls.detail === 3);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "a reread that still shows the pre-command version must not claim recovery",
  );

  await click("重讀資料");
  await until(() => calls.detail === 4);
  assert.equal(button("重送原請求"), undefined, "a verifiably newer version resolves the pending command");
  assert.equal(button("重讀資料"), undefined);
  assert.match(find('[role="status"]').textContent, /重讀確認已有新版本/);
  // The newer, authoritative data is now shown: the authorization was in fact withdrawn.
  assert.equal(button("撤回資料授權"), undefined);
});

test("a newer version produced by an unrelated command must not be mistaken for this command's own effect", async (t) => {
  // The workspace's aggregate version is shared across authorization, source
  // binding and adoption-report commands. A supervisor's unrelated source bind
  // can bump the version to 6 while the member's own withdrawal (still version 5)
  // never actually applied -- the reread must judge the *authorization*, not the
  // bare version number, before declaring the withdrawal resolved.
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(5)),            // initial open
      () => ok(workspace(6, AUTHORIZED)), // reread: newer version, but an unrelated
                                           // command -- authorization is unchanged
      () => ok(workspace(7, WITHDRAWN)),  // reread: a later version that *does*
                                           // carry the withdrawal's own effect
    ],
    authorization: [lost],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重讀資料");
  await until(() => calls.detail === 2);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "an unrelated command's version bump must not be read as this withdrawal having taken effect",
  );
  assert.ok(find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"), "still unresolved -- no unrelated success claimed");

  await click("重讀資料");
  await until(() => calls.detail === 3);
  assert.equal(button("重送原請求"), undefined, "a version carrying the withdrawal's own effect does resolve it");
  assert.match(find('[role="status"]').textContent, /重讀確認已有新版本/);
});

test("429 on the original submission is not a definitive rejection and keeps the pending command resendable", async (t) => {
  await setupScreen(t, {
    detail: [() => ok(workspace(5))],
    authorization: [() => failed("RATE_LIMITED", 429)],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "a 429 may or may not have reached the handler -- it must be treated like a lost response, not a clean rejection",
  );
});

test("resending the original request reuses the same Idempotency-Key and clears the pending command on a definitive result", async (t) => {
  const { authorizationKeys } = await setupScreen(t, {
    detail: [() => ok(workspace(5))],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 6 })],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重送原請求");
  await until(() => find('[role="status"]')?.textContent === "已儲存。");
  assert.equal(button("重送原請求"), undefined);
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "the resend must carry the exact same Idempotency-Key -- never a second, distinct command");
});

test("412 on resend clears the pending retry instead of reapplying the stale command", async (t) => {
  const { calls } = await setupScreen(t, {
    detail: [() => ok(workspace(5)), () => ok(workspace(6, WITHDRAWN))],
    authorization: [lost, () => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重送原請求");
  await until(() => find('[role="alert"]')?.textContent.includes("工作區已更新"));
  assert.equal(button("重送原請求"), undefined, "412 must not leave the stale command resendable");
  assert.equal(button("重讀資料"), undefined);
  await until(() => calls.detail === 2, "412 must trigger its own refresh");
});

test("a 412 locks the stale workspace -- re-readable but not editable -- until a reread genuinely shows a newer version", async (t) => {
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(5)),            // initial open
      () => ok(workspace(5)),            // 412's own refresh: still the same rejected version
      () => ok(workspace(6, AUTHORIZED)), // explicit reread: a genuinely newer version
    ],
    authorization: [() => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("工作區已更新"));
  await until(() => calls.detail === 2, "412 triggers its own refresh");
  await until(() => button("重新讀取最新版本"));
  assert.equal(button("撤回資料授權").disabled, true, "a reread that still echoes the rejected version must stay locked, not re-enable editing");

  await click("重新讀取最新版本");
  await until(() => calls.detail === 3);
  await until(() => button("撤回資料授權") && !button("撤回資料授權").disabled);
  assert.equal(button("重新讀取最新版本"), undefined, "a verifiably newer version lifts the lock");
});

test("the self-service withdrawal entry keeps a lost response's pending command safely resendable", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis", "member_execution_reporting"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { authorizationKeys } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [() => ok(workspace(5))],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [] })],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 8 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));
  assert.ok(button("確認撤回資料授權") && button("取消"), "the pending withdrawal must stay resendable, not silently discarded");

  await click("確認撤回資料授權");
  await until(() => find('[role="status"]')?.textContent === "已撤回資料授權。");
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "resending the withdrawal must not mint a second command");
});

test("取消 during an unknown withdrawal result only hides the form -- it must not discard the resendable key", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { authorizationKeys } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [() => ok(workspace(5))],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [] })],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 8 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));

  await click("取消");
  assert.equal(button("取消"), undefined, "the confirm form is hidden");
  assert.equal(button("撤回這筆授權"), undefined, "a fresh attempt (a new Idempotency-Key) must not be offered while the first is unresolved");
  assert.ok(button("確認撤回資料授權"), "the pending command is still visibly resendable after 取消");

  await click("確認撤回資料授權");
  await until(() => find('[role="status"]')?.textContent === "已撤回資料授權。");
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "取消 must not have lost the original Idempotency-Key");
});

test("412 on the withdrawal entry discards the stale command instead of leaving it resendable", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [() => ok(workspace(5))],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [] })],
    authorization: [() => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("無法依原版本撤回"));
  assert.equal(button("確認撤回資料授權"), undefined, "412 must not leave the stale withdrawal resendable");
  assert.equal(button("取消"), undefined);
  await until(() => calls.withdrawable === 2, "412 must refresh the withdrawable list rather than trust the stale row");
});

test("a pending command started from WorkspaceDetail survives navigating back to the list and reopening the same contract", async (t) => {
  const { authorizationKeys, calls } = await setupScreen(t, {
    detail: [() => ok(workspace(5)), () => ok(workspace(5))],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 6 })],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));
  assert.equal(authorizationKeys.length, 1);

  await click("返回契約清單");
  await until(() => button(CONTRACT));
  await click(CONTRACT);
  await until(() => calls.detail === 2);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "reopening the same contract must still show the unresolved command -- WorkspaceDetail's own remount must not forget it",
  );
  assert.ok(find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重送原請求");
  await until(() => find('[role="status"]')?.textContent === "已儲存。");
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "reopening must not have minted a second, distinct command");
});

// --- Second-round findings: command-kind/entry pairing, same-value false
// positives on an unrelated version bump, locking before (not only after) a
// submission resolves, and a known-bad version floor that never un-sticks on
// a regressed reread. ---

test("a non-withdrawal pending command must never be resent or declared resolved as a withdrawal by the self-service entry", async (t) => {
  // WorkspaceDetail: the member had analysis-only authorization at v2, checks
  // "allow reporting too" and confirms -- a *grant* (scopes stay non-empty),
  // not a withdrawal. The response is lost.
  const row = { contract_id: CONTRACT, version: 2, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { authorizationKeys } = await setupScreen(t, {
    showWithdrawal: true,
    // The reopened detail's own GET keeps returning the pre-command version, so
    // the test's own assertions (not an unrelated effectVisible resolution) are
    // what's being exercised here.
    detail: [() => ok(workspace(2)), () => ok(workspace(2))],
    // WithdrawalPanel mounts once at initial render (contract is null) and
    // again after "返回契約清單" -- two independent list loads.
    withdrawable: [() => ok(page), () => ok(page)],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 3 })],
  });
  await openWorkspaceDetail();
  await click("確認授權用途");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("返回契約清單");
  await until(() => find('[role="alert"]')?.textContent.includes("此契約另有操作結果尚待查明"));
  assert.equal(button("撤回這筆授權"), undefined, "a fresh withdrawal must not be offered while a different command for this contract is unresolved");
  assert.equal(button("確認撤回資料授權"), undefined, "the pending grant must never be surfaced under the withdrawal label");

  await click("前往工作區查明");
  await until(() => find("h2")?.textContent.includes(CONTRACT));
  assert.ok(button("重送原請求") && button("重讀資料"), "the original grant command -- not a fabricated withdrawal -- must still be resendable from its own entry");

  await click("重送原請求");
  await until(() => find('[role="status"]')?.textContent === "已儲存。");
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "the resend must carry the exact original grant, never relabelled as a withdrawal");
});

test("an unrelated command's version bump is not mistaken for this command's own effect even when the submitted value already matched the current one", async (t) => {
  // The member resubmits the *same* scopes it already holds (e.g. re-confirming
  // consent). The response is lost. A supervisor's unrelated source bind then
  // bumps the aggregate version while authorization itself never advances --
  // the unchanged value must not be read as proof this resend landed.
  const SAME_SCOPES = Object.freeze({ ...AUTHORIZED, version: 2 });
  const ADVANCED = Object.freeze({ ...SAME_SCOPES, version: 3 });
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(3, SAME_SCOPES)),   // initial open: authorization already at version 2
      () => ok(workspace(4, SAME_SCOPES)),   // reread: aggregate advanced (unrelated bind), authorization untouched
      () => ok(workspace(5, ADVANCED)),      // reread: authorization itself finally advanced, same scopes
    ],
    authorization: [lost],
  });
  await openWorkspaceDetail();
  await click("確認授權用途");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重讀資料");
  await until(() => calls.detail === 2);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "an unrelated version bump must not resolve this command just because the (untouched) value happens to already match",
  );

  await click("重讀資料");
  await until(() => calls.detail === 3);
  assert.equal(button("重送原請求"), undefined, "authorization's own version advancing, with the matching value, does resolve it");
});

test("an unrelated adoption report for the same decision does not resolve a rejected, differently-adopted resend -- the latest report governs, not any historical match", async (t) => {
  const DECISION = "d1";
  const decisionRow = {
    decision_id: DECISION, decided_at: "2026-11-01T00:00:00Z", research_kind: "shared",
    report_version_id: "rv1", publication_id: "pub1", adoption_status: "adopted", execution_status: "unknown",
  };
  const oldReport = {
    id: "rep-old", decision_id: DECISION, publication_id: "pub1", adoption: "adopted", report_version_id: "rv1",
    research_kind: "shared", recorded_at: "2026-11-02T00:00:00Z", authorization_version: 1, execution_evidence: null,
  };
  const unrelatedReport = {
    id: "rep-unrelated", decision_id: DECISION, publication_id: "pub1", adoption: "not_adopted", report_version_id: "rv1",
    research_kind: "shared", recorded_at: "2026-11-03T00:00:00Z", authorization_version: 1, execution_evidence: null,
  };
  const thisCommandsReport = {
    id: "rep-this", decision_id: DECISION, publication_id: "pub1", adoption: "adopted", report_version_id: "rv1",
    research_kind: "shared", recorded_at: "2026-11-04T00:00:00Z", authorization_version: 1, execution_evidence: null,
  };
  const base = { decisions: [decisionRow], allowed_actions: ["report_member_portfolio_adoption"] };
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(5, AUTHORIZED, { ...base, adoption_reports: [oldReport] })),
      () => ok(workspace(6, AUTHORIZED, { ...base, adoption_reports: [oldReport, unrelatedReport] })),
      () => ok(workspace(7, AUTHORIZED, { ...base, adoption_reports: [oldReport, unrelatedReport, thisCommandsReport] })),
    ],
    decision: [lost],
  });
  await openWorkspaceDetail();
  await click("送出本人回報");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重讀資料");
  await until(() => calls.detail === 2);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "an unrelated not_adopted report for the same decision must not be mistaken for this command's own adopted report -- the decision's current status disagrees with what was submitted",
  );

  await click("重讀資料");
  await until(() => calls.detail === 3);
  assert.equal(button("重送原請求"), undefined, "a new report matching this command's own submitted adoption, past the baseline, does resolve it");
});

test("a source rebind with values identical to the existing binding is not resolved by an unrelated version bump -- a new history entry must actually exist", async (t) => {
  const EXISTING = portfolioRef();
  const base = { allowed_actions: ["bind_member_portfolio_source"], portfolio: EXISTING, source_history: [EXISTING] };
  const REBOUND = portfolioRef({ bound_at: "2026-12-02T00:00:00Z" }); // same source/advisor, fresh bound_at
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(5, AUTHORIZED, base)),
      () => ok(workspace(6, AUTHORIZED, base)), // unrelated bump; source_history still length 1, unchanged
      () => ok(workspace(7, AUTHORIZED, { ...base, portfolio: REBOUND, source_history: [EXISTING, REBOUND] })),
    ],
    portfolio: [lost],
  });
  await openWorkspaceDetail();
  const sourceInput = () => [...document.querySelectorAll("input")].find((item) => item.labels?.[0]?.textContent.includes("已驗證來源快照"));
  const advisorInput = () => [...document.querySelectorAll("input")].find((item) => item.labels?.[0]?.textContent.includes("指派顧問"));
  await act(async () => {
    const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setValue.call(sourceInput(), EXISTING.source_snapshot_id);
    sourceInput().dispatchEvent(new window.Event("input", { bubbles: true }));
    setValue.call(advisorInput(), EXISTING.advisor_id);
    advisorInput().dispatchEvent(new window.Event("input", { bubbles: true }));
  });
  await click("儲存來源與 Agent 關聯");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重讀資料");
  await until(() => calls.detail === 2);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "the portfolio already matching the submitted values (because nothing changed) must not be mistaken for this rebind having taken effect",
  );

  await click("重讀資料");
  await until(() => calls.detail === 3);
  assert.equal(button("重送原請求"), undefined, "a genuinely new history entry matching the submitted values does resolve it");
});

test("a submission in flight from the withdrawal entry locks WorkspaceDetail for the same contract before any result is known, not only after", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  let resolveAuthorization;
  await setupScreen(t, {
    showWithdrawal: true,
    detail: [() => ok(workspace(7))],
    withdrawable: [() => ok(page)],
    authorization: [() => new Promise((resolve) => { resolveAuthorization = resolve; })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權"); // fires the POST; it never resolves until we call resolveAuthorization below

  await click(CONTRACT);
  await until(() => find("h2")?.textContent.includes(CONTRACT));
  assert.equal(
    button("撤回資料授權").disabled, true,
    "WorkspaceDetail must already see the shared lock from the still in-flight withdrawal -- it must not be able to mint a second, distinct command for the same contract",
  );

  await act(async () => { resolveAuthorization(ok({ contract_id: CONTRACT, version: 8 })); });
  await until(() => button("撤回資料授權") && !button("撤回資料授權").disabled, "the lock lifts once the in-flight command resolves");
});

test("a withdrawable row stays locked through a regressed (even older) reread, and an explicit manual reread -- never a resend -- can still lift it", async (t) => {
  const row = (version) => ({ contract_id: CONTRACT, version, authorization_version: 1, scopes: ["member_portfolio_analysis"] });
  const page = (version) => ({ items: [row(version)], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) });
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [() => ok(workspace(5))],
    withdrawable: [
      () => ok(page(6)),  // initial list
      () => ok(page(5)),  // 412's own refresh: a regressed, even *older* read than the rejected version
      () => ok(page(7)),  // manual 重新讀取: a genuinely newer read
    ],
    authorization: [() => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("無法依原版本撤回"));
  await until(() => calls.withdrawable === 2);
  await until(() => button("撤回這筆授權"));
  assert.equal(button("撤回這筆授權").disabled, true, "a regressed reread (older than the rejected version) must not lift the lock");
  assert.ok(button("重新讀取"), "a manual, resend-free reread path must be offered while the row stays locked");

  await click("重新讀取");
  await until(() => calls.withdrawable === 3);
  await until(() => button("撤回這筆授權") && !button("撤回這筆授權").disabled);
  assert.equal(button("重新讀取"), undefined, "a genuinely newer version lifts the lock");
});
