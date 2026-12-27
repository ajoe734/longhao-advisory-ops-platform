// UX5-MEMBER-DEV: WorkspaceDetail and WithdrawalPanel recovery after an "unknown
// result" (lost response).
//
// There is NO reread-based resolution anywhere in this module, and this file
// pins that down. Earlier revisions tried comparing a reread's aggregate
// version, and then a sub-resource's own version/count/value, against what
// was submitted ("effectVisible"); every one of those heuristics was provably
// wrong, because the workspace's shared aggregate version (and a sub-resource's
// own history) can just as easily be advanced by a completely unrelated,
// concurrent command -- another session's grant, bind, or report -- landing
// with a value that happens to look exactly like what THIS command would have
// produced. A reread can never tell those apart. The only resolution path left
// is: resend the *exact* same request (same contract/path, If-Match version,
// Idempotency-Key and body) and read its receipt -- the command bus either
// replays this exact command's own past success, or rejects it with a
// definitive conflict (and, if it never actually reached the server the first
// time, applies it for real, right now). A plain reread only ever refreshes
// what is shown; it never resolves a pending command, no matter how many times
// it is clicked or how convincing the data it shows looks.
//
// A 412 locks the stale data (re-readable, not editable) until a verified
// newer version arrives, 429 is never treated as a definitive rejection, and a
// pending command -- along with whether it is currently in flight, and any
// known-rejected version floor -- is tracked per contract in a registry keyed
// by the `fetcher` identity (one login session), not component state: shared
// by WorkspaceDetail and WithdrawalPanel, and surviving not just navigating
// within the module but a full remount of the whole screen (an in-app route
// change), so neither entry point -- nor a stale, still in-flight request from
// an unmounted instance -- can mint a second, distinct command or silently
// overwrite a more recent outcome while the first one is still unresolved. A
// historical withdrawal receipt (even a replayed one) is never described as
// the CURRENT authorization without checking the latest read.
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

async function setupScreen(t, { showWithdrawal = false, detail, authorization, withdrawable, portfolio, decision, list, privacy, review } = {}) {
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
  // Most tests never need the main contract list to change: default to an
  // always-available fixed response (not a one-shot queue item) so a "返回
  // 契約清單"/remount-triggered reload never exhausts it. Only a test that
  // explicitly cares what the main list contains (e.g. a contract vanishing
  // from it) needs to pass its own queue. `version: 1` is a deliberate floor
  // sentinel, not a meaningful scenario value: the main list now feeds the
  // SAME shared observed-version floor as the withdrawable list and a
  // workspace detail GET (a real backend can never disagree with itself about
  // one contract's aggregate version the way two independently authored
  // fixtures can) -- it must never look newer than whatever a given test's
  // own `detail`/`withdrawable` fixtures describe, or every one of them would
  // spuriously read as already-locked the instant this default list loads.
  const listQueue = list
    ? queue(...list)
    : () => ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 1, status: "active" }], next_cursor: null });
  const calls = { detail: 0, authorization: 0, withdrawable: 0, portfolio: 0, decision: 0, list: 0 };
  const authorizationKeys = [];
  // Captured the same way as `authorizationKeys` -- without this, a test can
  // only count how many times the decision endpoint was hit, never confirm
  // those calls actually carried the SAME Idempotency-Key (i.e. were really
  // the original command replaying, not two independent, distinct commands
  // that merely happened to both land).
  const decisionKeys = [];
  const fetcher = async (url, options = {}) => {
    if (url === `${BASE}/${CONTRACT}/remaining-review-resolutions` && review) return review(options);
    if (url === BASE) { calls.list++; return listQueue(); }
    if (url === `${BASE}/withdrawable-authorizations`) { calls.withdrawable++; return withdrawableQueue(); }
    if (url === `${BASE}/${CONTRACT}`) { calls.detail++; return detailQueue(); }
    if (url === `${BASE}/${CONTRACT}/privacy-requests` && privacy) return privacy(options);
    if (url === `${BASE}/${CONTRACT}/authorization`) {
      calls.authorization++;
      authorizationKeys.push(options.headers["Idempotency-Key"]);
      return authorizationQueue();
    }
    if (url === `${BASE}/${CONTRACT}/portfolio`) { calls.portfolio++; return portfolioQueue(); }
    if (url.startsWith(`${BASE}/${CONTRACT}/decisions/`) && url.endsWith("/adoption-reports")) {
      calls.decision++;
      decisionKeys.push(options.headers["Idempotency-Key"]);
      return decisionQueue();
    }
    throw new Error(`unexpected fetch ${url}`);
  };

  const { MemberPortfolioScreen } = await import(pathToFileURL(join(screenOutDir, "screen.js")).href + `?t=${t.name}`);
  // `key` forces React to unmount the previous instance and mount a brand-new
  // one -- exactly what the shared App shell does on every in-app route change
  // (even back to the identical route), while `fetcher` (this same closure)
  // stays identical, the way it does for one unchanged login identity.
  let renders = 0;
  const remount = (login = fetcher) => act(() => app.render(createElement(MemberPortfolioScreen, { key: `nav-${++renders}`, fetcher: login, showWithdrawal })));
  await remount();
  return { calls, authorizationKeys, decisionKeys, remount };
}

const find = (selector) => document.querySelector(selector);
const button = (label) => [...document.querySelectorAll("button")].find((item) => item.textContent === label);
// The orphaned-command section and the withdrawal entry's own alert can both
// render `[role="alert"]` at once (the exact overlap a fifth-round finding
// exercises) -- `find('[role="alert"]')` only ever returns the first one in
// document order, which is not necessarily the one a given assertion cares
// about. Use this instead whenever more than one alert may be on screen.
const anyAlertIncludes = (text) => [...document.querySelectorAll('[role="alert"]')].some((el) => el.textContent.includes(text));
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
      lib: { entry: { app: "src/App.tsx", screen: "src/features/member_portfolio/MemberPortfolioScreen.tsx" }, formats: ["es"], fileName: (_, name) => name + ".js" },
      rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
    },
  });
});
test.after(async () => { await rm(screenOutDir, { recursive: true, force: true }); });

async function openWorkspaceDetail() {
  await until(() => button(CONTRACT));
  await click(CONTRACT);
  await until(() => find("#ux4-12 h2")?.textContent.includes(CONTRACT));
}

test("a reread never resolves a pending command on its own -- however convincing the data it shows looks -- only an explicit resend yields a definitive result", async (t) => {
  const { calls, authorizationKeys } = await setupScreen(t, {
    detail: [
      () => ok(workspace(5)),             // initial open
      lost,                               // 1st 重讀資料: GET itself fails
      () => ok(workspace(5)),             // 2nd 重讀資料: succeeds but still the pre-command version
      () => ok(workspace(6, AUTHORIZED)),  // 3rd 重讀資料: a later, unrelated version bump -- the
                                           //   authorization this withdrawal targeted never advanced
      () => ok(workspace(7, WITHDRAWN)),   // 4th 重讀資料: even a version that *looks* exactly like
                                           //   this withdrawal's own effect
    ],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 8 })],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  for (let i = 0; i < 4; i++) {
    await click("重讀資料");
    await until(() => calls.detail === i + 2);
    assert.ok(
      button("重送原請求") && button("重讀資料"),
      `reread #${i + 1} must never resolve the pending command on its own`,
    );
    assert.ok(find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"), "the original command must still be flagged unresolved");
  }

  await click("重送原請求");
  await until(() => find('[role="status"]')?.textContent.includes("已儲存"));
  assert.equal(button("重送原請求"), undefined, "only the resend's own definitive receipt resolves the pending command");
  assert.equal(button("重讀資料"), undefined);
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "the resend must carry the exact same Idempotency-Key -- never a second, distinct command");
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
  await until(() => find('[role="status"]')?.textContent.includes("已儲存。本次命令本身已於版本"));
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
    // The resend's own receipt (replayed or not) only proves what the command
    // itself did; the fix re-reads the workspace to check the CURRENT
    // authorization before describing it as withdrawn -- here it genuinely is.
    detail: [() => ok(workspace(8, WITHDRAWN))],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [] })],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 8 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));
  assert.ok(button("確認撤回資料授權") && button("取消"), "the pending withdrawal must stay resendable, not silently discarded");

  await click("確認撤回資料授權");
  await until(() => find('[role="status"]')?.textContent.includes("已撤回資料授權"));
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "resending the withdrawal must not mint a second command");
});

test("取消 during an unknown withdrawal result only hides the form -- it must not discard the resendable key", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { authorizationKeys } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [() => ok(workspace(8, WITHDRAWN))],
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
  await until(() => find('[role="status"]')?.textContent.includes("已撤回資料授權"));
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
  await until(() => find('[role="status"]')?.textContent.includes("已儲存。本次命令本身已於版本"));
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "reopening must not have minted a second, distinct command");
});

// --- Second-round findings: command-kind/entry pairing, same-value false
// positives on an unrelated version bump, locking before (not only after) a
// submission resolves, and a known-bad version floor that never un-sticks on
// a regressed reread. ---

test("a non-withdrawal pending command for the same contract does not block an independent withdrawal through the self-service entry -- the two commands must not overwrite or misdirect each other, and each stays resendable by its own key", async (t) => {
  // WorkspaceDetail: the member had analysis-only authorization at v2, checks
  // "allow reporting too" and confirms -- a *grant* (scopes stay non-empty),
  // not a withdrawal. The response is lost; the grant never actually reached
  // the server (so the real aggregate stays at v2, still analysis-only) --
  // this is the exact shape of a confirmed finding: the entitlement is then
  // suspended, so the member can no longer reach WorkspaceDetail at all to
  // resolve the grant, yet must still be able to withdraw independently.
  const row = { contract_id: CONTRACT, version: 2, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { authorizationKeys } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [
      () => ok(workspace(2)),             // WorkspaceDetail's initial open
      () => ok(workspace(3, WITHDRAWN)),  // the withdrawal's own post-success verification GET
      () => ok(workspace(3, WITHDRAWN)),  // reopening the same contract afterwards
    ],
    // WithdrawalPanel mounts at initial render (contract is null) and again
    // after "返回契約清單"; the withdrawal's own success also refreshes it.
    withdrawable: [() => ok(page), () => ok(page), () => ok({ ...page, items: [] })],
    // Both commands target the SAME /authorization endpoint but must stay
    // independently tracked: the grant's lost response must never be
    // resolved or overwritten by the withdrawal going through, or vice versa.
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 3 })],
  });
  await openWorkspaceDetail();
  await click("確認授權用途");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));
  assert.equal(authorizationKeys.length, 1);

  await click("返回契約清單");
  await until(() => button("撤回這筆授權"));
  assert.ok(
    button("撤回這筆授權"),
    "an unresolved non-withdrawal command elsewhere for this contract must not block offering an independent withdrawal",
  );

  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="status"]')?.textContent.includes("已撤回資料授權"));
  assert.equal(authorizationKeys.length, 2, "the withdrawal is its own, independent command -- never a resend of the unrelated pending grant");
  assert.notEqual(
    authorizationKeys[0], authorizationKeys[1],
    "the withdrawal must mint its own distinct Idempotency-Key, never reuse the unrelated pending grant's key",
  );

  // The grant submitted earlier from WorkspaceDetail must still be exactly as
  // it was -- neither resolved nor discarded just because the unrelated,
  // independent withdrawal went through.
  await click(CONTRACT);
  await until(() => find("#ux4-12 h2")?.textContent.includes(CONTRACT));
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "the original grant command must still be independently resendable -- the unrelated withdrawal must not have resolved or discarded it",
  );
  assert.ok(
    find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"),
    "the grant's own unresolved status, not a fabricated withdrawal outcome",
  );
});

test("authorization contention: an unrelated version bump -- even one leaving the submitted value already matching -- is never resolved by reread; the resend's own receipt or conflict is what's authoritative", async (t) => {
  // The member resubmits the *same* scopes it already holds (e.g. re-confirming
  // consent). The response is lost. A supervisor's unrelated source bind then
  // bumps the aggregate version while authorization itself never advances, and
  // even once a DIFFERENT, later grant for the same member lands with the exact
  // same scopes, that is not this command's own effect -- it is a competing
  // write this command actually lost to (the resend proves it: real 412).
  const SAME_SCOPES = Object.freeze({ ...AUTHORIZED, version: 2 });
  const COMPETING = Object.freeze({ ...SAME_SCOPES, version: 3 });
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(3, SAME_SCOPES)), // initial open: authorization already at version 2
      () => ok(workspace(4, SAME_SCOPES)), // reread: aggregate advanced (unrelated bind), authorization untouched
      () => ok(workspace(5, COMPETING)),   // reread: authorization advanced too, with the identical scopes --
                                            //   but from a competing write, not this command
    ],
    authorization: [lost, () => failed("STALE_AGGREGATE_VERSION", 412)],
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
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "authorization itself advancing to a value identical to what was submitted is still not proof -- a competing write can produce the exact same scopes",
  );

  await click("重送原請求");
  await until(() => find('[role="alert"]')?.textContent.includes("工作區已更新"));
  assert.equal(button("重送原請求"), undefined, "the resend's real 412 is the definitive, authoritative result -- this command itself never applied");
});

test("decision-adoption contention: an unrelated adoption report with the same adoption status AND the same evidence presence never resolves a pending report via reread -- a resend proves the real, rejected outcome", async (t) => {
  // This is the exact shape of a confirmed production finding: a member enters
  // an adopted report with an execution time; a second request reports
  // "adopted" for the very same decision first and actually lands (version
  // advances). The two reports share adoption status AND execution-evidence
  // presence (both "adopted", both carrying evidence) -- indistinguishable by
  // value alone -- yet they are not the same report, and this command's own
  // resend genuinely 412s because the aggregate moved on without it.
  const DECISION = "d1";
  const decisionRow = {
    decision_id: DECISION, decided_at: "2026-11-01T00:00:00Z", research_kind: "shared",
    report_version_id: "rv1", publication_id: "pub1", adoption_status: "adopted", execution_status: "unknown",
  };
  const competingReport = {
    id: "rep-competing", decision_id: DECISION, publication_id: "pub1", adoption: "adopted", report_version_id: "rv1",
    research_kind: "shared", recorded_at: "2026-11-01T00:16:47Z", authorization_version: 1,
    execution_evidence: { id: "ev-competing", source: "member_self_report", executed_at: "2026-11-01T00:16:40Z" },
  };
  const base = { decisions: [decisionRow], allowed_actions: ["report_member_portfolio_adoption"] };
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(3, AUTHORIZED, { ...base, adoption_reports: [] })),
      () => ok(workspace(4, AUTHORIZED, { ...base, adoption_reports: [competingReport] })),
    ],
    decision: [lost, () => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await openWorkspaceDetail();
  await click("送出本人回報");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重讀資料");
  await until(() => calls.detail === 2);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "a competing report with the same adoption status and the same evidence presence must never be mistaken for this command's own effect",
  );
  assert.ok(find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"), "still unresolved -- matching values alone never identify the original report");

  await click("重送原請求");
  await until(() => find('[role="alert"]')?.textContent.includes("工作區已更新"));
  assert.equal(button("重送原請求"), undefined, "the resend reveals the real, rejected outcome -- never a fabricated success");
});

test("source-bind contention: a rebind landing with values identical to the existing binding is never resolved by reread -- the resend's own receipt or conflict is what's authoritative", async (t) => {
  const EXISTING = portfolioRef();
  const base = { allowed_actions: ["bind_member_portfolio_source"], portfolio: EXISTING, source_history: [EXISTING] };
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(5, AUTHORIZED, base)),
      () => ok(workspace(6, AUTHORIZED, base)), // unrelated bump; source_history still length 1, unchanged
    ],
    portfolio: [lost, () => failed("STALE_AGGREGATE_VERSION", 412)],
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

  await click("重送原請求");
  await until(() => find('[role="alert"]')?.textContent.includes("工作區已更新"));
  assert.equal(button("重送原請求"), undefined, "the resend's real 412 is the definitive, authoritative result");
});

test("a submission in flight from the withdrawal entry locks WorkspaceDetail for the same contract before any result is known, not only after -- and a success elsewhere must not leave WorkspaceDetail's own stale version editable", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  let resolveAuthorization;
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    // Detail already owns the read. Its manual refresh also verifies the
    // authorization, so the hidden list must not issue a parallel GET.
    detail: [() => ok(workspace(7)), () => ok(workspace(8, WITHDRAWN))],
    withdrawable: [() => ok(page)],
    authorization: [() => new Promise((resolve) => { resolveAuthorization = resolve; })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權"); // fires the POST; it never resolves until we call resolveAuthorization below

  await click(CONTRACT);
  await until(() => find("#ux4-12 h2")?.textContent.includes(CONTRACT));
  assert.equal(
    button("撤回資料授權").disabled, true,
    "WorkspaceDetail must already see the shared lock from the still in-flight withdrawal -- it must not be able to mint a second, distinct command for the same contract",
  );
  assert.ok(
    find('[role="status"]')?.textContent.includes("送出中"),
    "an actively in-flight command must be shown distinctly from an already-unknown result -- not the resend/reread banner for something that hasn't even failed yet",
  );

  await act(async () => { resolveAuthorization(ok({ contract_id: CONTRACT, version: 8 })); });
  await until(() => !find('[role="status"]')?.textContent?.includes("送出中"), "the busy lock lifts once the in-flight command resolves");
  assert.equal(
    button("撤回資料授權").disabled, true,
    "the command's own target version (7) is now known-stale -- WorkspaceDetail must stay locked on its still-unrefreshed v7 view rather than allow a second submission against it",
  );
  await until(() => button("重新讀取最新版本"));

  await click("重新讀取最新版本");
  assert.equal(calls.detail, 2);
  // The reread shows the real effect (withdrawn -- no scopes left), so
  // "撤回資料授權" itself no longer renders; "確認授權用途" always does.
  await until(() => button("確認授權用途") && !button("確認授權用途").disabled, "a verifiably newer version (8) lifts the lock");
});

test("a withdrawal submitted from the list resolves consistently in WorkspaceDetail even though detail was opened for the same contract before the response arrived", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  let resolveAuthorization;
  const { authorizationKeys, calls } = await setupScreen(t, {
    showWithdrawal: true,
    // Detail already owns the read. Its manual refresh also verifies the
    // authorization, so the hidden list must not issue a parallel GET.
    detail: [() => ok(workspace(7)), () => ok(workspace(8, WITHDRAWN))],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [] })],
    authorization: [() => new Promise((resolve) => { resolveAuthorization = resolve; })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權"); // fires the POST from the list entry; stays unresolved until resolveAuthorization below

  await click(CONTRACT);
  await until(() => find("#ux4-12 h2")?.textContent.includes(CONTRACT));
  assert.ok(find('[role="status"]')?.textContent.includes("送出中"), "WorkspaceDetail, opened after the fact, must see the same in-flight lock the list entry set");

  await act(async () => { resolveAuthorization(ok({ contract_id: CONTRACT, version: 8 })); });
  await until(() => !find('[role="status"]')?.textContent?.includes("送出中"));
  assert.equal(
    button("撤回資料授權").disabled, true,
    "the withdrawal succeeding from the OTHER entry point must still lock WorkspaceDetail's own stale (v7) view -- it must not silently keep showing v7's two-purpose data as current and editable",
  );
  await until(() => button("重新讀取最新版本"));
  await click("重新讀取最新版本");
  assert.equal(calls.detail, 2);
  await until(() => button("確認授權用途") && !button("確認授權用途").disabled, "the lock lifts in WorkspaceDetail once it verifiably rereads the newer (withdrawn) version");
  assert.equal(authorizationKeys.length, 1, "only the original command was ever sent -- WorkspaceDetail must not have minted a second one while it was locked");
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

// --- Third-round findings: a historical withdrawal receipt mistaken for the
// current authorization, and pending/stale state reset by a full-screen
// navigation (not just within-module back/forward). ---

test("a withdrawal's resend confirms its own historical receipt but must not claim the CURRENT authorization is withdrawn if it has since been re-granted", async (t) => {
  const row = { contract_id: CONTRACT, version: 2, authorization_version: 1, scopes: ["member_portfolio_analysis", "member_execution_reporting"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  // A second, independent request re-granted both purposes to version 4 while
  // this withdrawal's own response (version 3) was in transit and got lost.
  const REGRANTED = Object.freeze({
    id: "auth-0004", version: 4, scopes: ["member_portfolio_analysis", "member_execution_reporting"],
    profile_version: 1, policy_version: "synthetic-member-portfolio-v1", recorded_at: "2026-12-01T00:10:00Z",
  });
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    // The fix's own confirmation GET, issued right after the resend's receipt.
    detail: [() => ok(workspace(4, REGRANTED))],
    withdrawable: [() => ok(page), () => ok(page)], // still withdrawable after refresh -- it was re-granted
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 3 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));

  await click("確認撤回資料授權");
  await until(() => calls.detail === 1, "the resend's receipt alone must trigger a fresh check against the latest authorization, not a bare claim");
  assert.match(find('[role="alert"]').textContent, /版本 3/, "the command's own historical outcome is still reported");
  assert.match(find('[role="alert"]').textContent, /版本 4/, "the current, more recent authorization version must also be surfaced");
  assert.doesNotMatch(find('[role="status"]')?.textContent ?? "", /已撤回資料授權/, "it must never be declared as a status message that the data authorization is currently withdrawn");
  assert.equal(button("確認撤回資料授權"), undefined, "the resend's receipt was definitive -- it must not be left resendable as if still pending");
});

test("a pending command (an unknown result) survives navigating away from and back to the Entitlements screen entirely -- a full remount, not just within-module back/forward", async (t) => {
  const { calls, authorizationKeys, remount } = await setupScreen(t, {
    detail: [() => ok(workspace(5)), () => ok(workspace(5))],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 6 })],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  // Simulate the shared App shell's `key={identity}:${location}` remount on a
  // full route change (e.g. #/work -> #/entitlements) while staying logged in
  // as the same identity -- MemberPortfolioScreen is unmounted entirely and a
  // brand-new instance is created with the exact same `fetcher`.
  await remount();
  await openWorkspaceDetail();
  await until(() => calls.detail === 2);
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "the pending command must still be resendable after a full screen remount under the same identity",
  );
  assert.ok(find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重送原請求");
  await until(() => find('[role="status"]')?.textContent.includes("已儲存"));
  assert.equal(authorizationKeys.length, 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "reopening after the navigation must not have minted a second, distinct command");
});

test("a 412 version floor survives navigating away from and back to the Entitlements screen entirely", async (t) => {
  const { calls, authorizationKeys, remount } = await setupScreen(t, {
    detail: [
      () => ok(workspace(3)), // initial open, pre-navigation
      () => ok(workspace(3)), // 412's own refresh
      () => ok(workspace(3)), // GET after the remount ("#/work -> #/entitlements"): still the rejected version
    ],
    authorization: [() => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("工作區已更新"));
  await until(() => calls.detail === 2);
  await until(() => button("重新讀取最新版本"));
  assert.equal(button("撤回資料授權").disabled, true, "the rejected version must stay locked before navigating away");

  await remount();
  await openWorkspaceDetail();
  await until(() => calls.detail === 3);
  assert.equal(
    button("撤回資料授權").disabled, true,
    "the 412 version floor must survive navigating away and back within the same login session, not reset to unlocked",
  );
  assert.equal(authorizationKeys.length, 1, "no further authorization command may have been sent across the navigation");
});

test("a different identity (a fresh fetcher) does not inherit a previous identity's pending command or 412 floor for the same contract id", async (t) => {
  // Identity A: trigger a 412 lock for CONTRACT.
  await setupScreen(t, {
    detail: [() => ok(workspace(5)), () => ok(workspace(5))],
    authorization: [() => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("工作區已更新"));
  await until(() => button("重新讀取最新版本"));
  assert.equal(button("撤回資料授權").disabled, true);

  // Identity B: a brand-new fetcher (and DOM/root, as a fresh login session
  // would be), same contract id. Must start unlocked -- not inherit identity
  // A's state merely because the screen happens to render the same contract.
  const { calls } = await setupScreen(t, { detail: [() => ok(workspace(5))] });
  await openWorkspaceDetail();
  await until(() => calls.detail === 1);
  assert.equal(
    button("撤回資料授權").disabled, false,
    "a different identity's fetcher must not inherit the previous identity's 412 floor for the same contract id",
  );
});

// --- Fourth-round findings: a success elsewhere must lock a sibling entry's
// stale view (not just a 412); the shared registry must notify a currently
// mounted instance even when the command that settles it was started by one
// that has since unmounted; a follow-up check of the CURRENT authorization
// must stay honestly unresolved (never a bare guess) when it fails or comes
// back stale; an unresolved command must stay queryable even once its
// contract disappears from every list; and a transport timeout (408) must
// never be treated as a definitive rejection, distinctly from a real 412. ---

test("a command that settles only AFTER a full-screen remount (not before, not after it was explicitly awaited) still reaches the newly mounted instance -- the registry must notify whoever is currently subscribed, not just whoever started the command", async (t) => {
  let resolveAuthorization;
  const { calls, remount } = await setupScreen(t, {
    detail: [() => ok(workspace(5)), () => ok(workspace(5)), () => ok(workspace(6, WITHDRAWN))],
    authorization: [() => new Promise((resolve) => { resolveAuthorization = resolve; })],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權"); // fires the POST; stays unresolved across the remount below

  // Full navigation away and back while the command is STILL in flight -- the
  // old MemberPortfolioScreen/WorkspaceDetail instances are unmounted, their
  // `set*` closures are the only ones bound to this specific command, and the
  // promise they are awaiting belongs to the fetch call, not to them.
  await remount();
  await openWorkspaceDetail();
  await until(() => calls.detail === 2);
  assert.ok(
    find('[role="status"]')?.textContent.includes("送出中"),
    "the still in-flight command must still read as busy in the newly mounted instance",
  );

  // The response finally arrives now, settled by the ORIGINAL (already
  // unmounted) instance's closures. A registry that only copies a snapshot
  // once at mount time has no way to tell the CURRENTLY mounted instance;
  // only a live subscription does.
  await act(async () => { resolveAuthorization(ok({ contract_id: CONTRACT, version: 6 })); });
  await until(
    () => !find('[role="status"]')?.textContent?.includes("送出中"),
    "a command settling after the remount must still reach the currently mounted instance -- it must not stay stuck showing 送出中 forever",
  );
  assert.ok(
    button("重新讀取最新版本"),
    "the success is known (and its target version is now a stale floor) even though it settled in a since-unmounted instance -- not silently dropped",
  );

  await click("重新讀取最新版本");
  await until(() => calls.detail === 3);
  await until(() => button("確認授權用途") && !button("確認授權用途").disabled);
});

test("a withdrawal's resend receipt is reported even when the follow-up check of the CURRENT authorization itself fails -- never asserted as currently withdrawn without a successful, fresh-enough check", async (t) => {
  const row = { contract_id: CONTRACT, version: 2, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [lost], // the resend's own follow-up verification GET fails
    withdrawable: [() => ok(page), () => ok(page)],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 3 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));

  await click("確認撤回資料授權");
  await until(() => calls.detail === 1, "the resend's own receipt must still trigger a fresh check against the latest authorization");
  assert.match(find('[role="alert"]').textContent, /版本 3/, "the command's own settled version is still reported");
  assert.doesNotMatch(
    find('[role="status"]')?.textContent ?? "", /已撤回資料授權/,
    "a failed verification read must never be reported as a status message confirming the data authorization is currently withdrawn",
  );
  assert.equal(button("確認撤回資料授權"), undefined, "the resend's receipt was itself definitive -- it must not be left resendable as if still pending");
});

test("a withdrawal's resend receipt is reported even when the follow-up check returns a stale (older) snapshot than this command's own settled version -- never asserted as currently withdrawn without a fresh enough read", async (t) => {
  const row = { contract_id: CONTRACT, version: 2, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    // A workspace read lagging behind this command's own settled version (3)
    // -- e.g. a read replica that has not caught up yet. Scopes empty here
    // would otherwise look exactly like "still withdrawn", but this snapshot
    // predates the resend's own receipt and proves nothing either way.
    detail: [() => ok(workspace(2, { ...AUTHORIZED, version: 1 }))],
    withdrawable: [() => ok(page), () => ok(page)],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 3 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));

  await click("確認撤回資料授權");
  await until(() => calls.detail === 1);
  assert.match(find('[role="alert"]').textContent, /版本 3/, "the command's own settled version is still reported");
  assert.doesNotMatch(
    find('[role="status"]')?.textContent ?? "", /已撤回資料授權/,
    "a read that lags behind this command's own settled version must never be trusted to assert the current authorization is withdrawn",
  );
});

test("a withdrawal's unresolved result stays queryable through its own dedicated entry even after its contract disappears from every list (e.g. the entitlement is suspended)", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { authorizationKeys, remount, calls } = await setupScreen(t, {
    showWithdrawal: true,
    list: [
      () => ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 7, status: "active" }], next_cursor: null }),
      () => ok({ items: [], next_cursor: null }), // the contract is gone after suspension
      () => ok({ items: [], next_cursor: null }), // refreshed again once the orphaned command resolves
    ],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [] })],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 8 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));

  // A full navigation (same identity) that happens to land on a now-empty main
  // list and a now-empty withdrawable list must not make the unresolved
  // command unreachable.
  await remount();
  await until(() => find("#member-unresolved-heading"), "a full navigation to an empty list must not hide the still-unresolved withdrawal");
  assert.equal(button("撤回這筆授權"), undefined, "the contract is gone from every list -- there is nothing left to open");
  assert.ok(find('[role="alert"]')?.textContent.includes(CONTRACT), "the dedicated entry must name the contract directly, not rely on a row that no longer exists");

  await click("重送原請求");
  await until(() => authorizationKeys.length === 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "the dedicated entry's resend must reuse the exact same Idempotency-Key, never mint a second command");
  await until(() => !button("重送原請求"), "a resolved command must stop offering a resend");
  // Fifth-round finding: the resend's own definitive result (a settled
  // version here, since it replayed) must still be reported -- not silently
  // discarded -- even though the contract stays absent from every list (so
  // the unresolved-command section itself does not simply disappear).
  // Resolving it also refreshes the main list (the third 清單 read below).
  await until(() => calls.list === 3, "resolving an orphaned command must refresh the main list too");
  assert.match(
    find("#member-unresolved-heading")?.parentElement.textContent ?? "", /版本 8/,
    "the dedicated entry's own resend outcome must stay visible once it resolves, even though the section itself does not disappear",
  );
});

test("an orphaned command's resend that gets a real, definitive 412 reports it distinctly from a success, and never resends the already-rejected version again", async (t) => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { authorizationKeys, calls } = await setupScreen(t, {
    showWithdrawal: true,
    // The main list is empty from the start (e.g. the entitlement happens to
    // be suspended already), so the pending withdrawal is orphaned relative
    // to it even though the withdrawable list itself still shows the row.
    list: [() => ok({ items: [], next_cursor: null }), () => ok({ items: [], next_cursor: null })],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [] })],
    authorization: [lost, () => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  // Both the orphaned-command section and the withdrawal entry's own row now
  // render a `[role="alert"]` for the SAME still-unresolved command -- check
  // across all of them, not just the first in document order.
  await until(() => anyAlertIncludes("尚無法確認撤回結果"));

  await until(() => find("#member-unresolved-heading"));
  await click("重送原請求");
  await until(() => authorizationKeys.length === 2);
  await until(() => calls.list === 2, "resolving an orphaned command must refresh the main list even on a conflict, not only on success");
  // The orphaned entry's own `<li>` is gone (its command resolved), but its
  // real, definitive result must stay reported -- not silently discarded
  // the instant the unresolved-command heading's contents change.
  await until(() => anyAlertIncludes("工作區已更新"), "a real, definitive 412 learned through the orphaned entry must be reported distinctly from a success");
  assert.equal(button("重送原請求"), undefined, "the already-rejected command must not remain offered for another resend");
  assert.equal(authorizationKeys.length, 2, "the already-rejected command must never be resent a third time just because the section re-renders");
});

test("a 408 (transport timeout) on the original submission is not a definitive rejection either -- distinct from a real 412", async (t) => {
  await setupScreen(t, {
    detail: [() => ok(workspace(5)), () => ok(workspace(5))],
    authorization: [() => failed("REQUEST_TIMEOUT", 408), () => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "a 408 may or may not have reached the handler before timing out -- it must be treated like a lost response, not a clean rejection",
  );

  await click("重送原請求");
  await until(() => find('[role="alert"]')?.textContent.includes("工作區已更新"));
  assert.equal(button("重送原請求"), undefined, "the real 412 on resend is the definitive, authoritative result -- this command itself never applied");
});

// --- Fifth-round findings: a historical withdrawal receipt mistaken for the
// current authorization even when the verification read lands exactly at
// this command's own settled version (because a SEPARATELY observed, newer
// read already contradicts it); a 412 learned through a different entry
// point must invalidate a stale `selected` confirmation elsewhere; an
// orphaned command's resend outcome must stay visible (see the amended
// fourth-round test above); and MEMBER_WORKSPACE_NOT_FOUND on a resend is
// itself ambiguous for any non-withdrawal command, because the backend's
// read-permission gate runs ahead of the command bus's own replay check. ---

test("a withdrawal's resend must not claim the CURRENT authorization is withdrawn when the follow-up check happens to land exactly at this command's own settled version, while a version observed separately (the withdrawable list itself) is already newer", async (t) => {
  const rowBeforeRegrant = { contract_id: CONTRACT, version: 3, authorization_version: 2, scopes: ["member_portfolio_analysis", "member_execution_reporting"] };
  const rowAfterRegrant = { contract_id: CONTRACT, version: 5, authorization_version: 3, scopes: ["member_portfolio_analysis", "member_execution_reporting"] };
  const pageBefore = { items: [rowBeforeRegrant], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const pageAfter = { items: [rowAfterRegrant], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [
      () => ok(workspace(3, { ...AUTHORIZED, version: 2, scopes: ["member_portfolio_analysis", "member_execution_reporting"] })), // WorkspaceDetail's initial open
      // The fix's own post-resend confirmation GET: a snapshot saved exactly
      // at this command's own settled version (4, scopes empty) -- it looks
      // fresh enough by outcome.version alone, but the withdrawable list,
      // read independently below, already knows of a re-grant to version 5
      // that this snapshot predates.
      () => ok(workspace(4, { ...AUTHORIZED, version: 3, scopes: [] })),
    ],
    // pageAfter is read twice: once when returning to the list (showing the
    // re-grant), and once more from submit()'s own unconditional refresh().
    withdrawable: [() => ok(pageBefore), () => ok(pageAfter), () => ok(pageAfter)],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 4 })],
  });
  await openWorkspaceDetail();
  await click("撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("返回契約清單");
  await until(() => calls.withdrawable === 2, "returning to the list re-reads the withdrawable list, this time showing the re-grant to version 5");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"), "the same pending withdrawal is shared with the self-service entry");

  await click("確認撤回資料授權");
  await until(() => calls.detail === 2, "the resend's own receipt must trigger a fresh check against the latest authorization");
  assert.match(find('[role="alert"]').textContent, /版本 4/, "the command's own settled version is still reported");
  assert.doesNotMatch(
    find('[role="status"]')?.textContent ?? "", /已撤回資料授權/,
    "a verification read that lands exactly at this command's own settled version must not be trusted as current once a separately observed (listed) version is already newer",
  );
});

test("a 412 reaching the shared registry through a DIFFERENT entry point (the orphaned-command resend) invalidates a stale `selected` confirmation elsewhere instead of leaving it resendable a second time", async (t) => {
  const row = (version) => ({ contract_id: CONTRACT, version, authorization_version: 1, scopes: ["member_portfolio_analysis"] });
  const { authorizationKeys } = await setupScreen(t, {
    showWithdrawal: true,
    // The main list is empty (e.g. the entitlement happens to be suspended),
    // so the pending withdrawal is orphaned relative to it even though the
    // withdrawable list itself still shows the row.
    list: [() => ok({ items: [], next_cursor: null }), () => ok({ items: [], next_cursor: null })],
    // The shared settlement now refreshes this list too. Return a lagging
    // v3 on that read, then a fresh v4 on explicit retry.
    withdrawable: [3, 3, 4].map(version => () => ok({ items: [row(version)], next_cursor: null,
      policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) })),
    authorization: [lost, () => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權"); // selected = {row: v3, key: K1}; the response is lost -- pending stays, matching selected
  // Both the orphaned-command section and the withdrawal entry's own row now
  // render a `[role="alert"]` for the SAME still-unresolved command.
  await until(() => anyAlertIncludes("尚無法確認撤回結果"));
  assert.ok(button("取消"), "the selected confirmation (sharing the pending command's own key) is still shown while nothing contradicts it");

  // The same contract is also orphaned relative to the (empty) main list;
  // resend it from there instead -- this is the request that actually
  // reaches the server and receives the real, definitive 412 this time.
  await until(() => find("#member-unresolved-heading"));
  await click("重送原請求");
  await until(() => authorizationKeys.length === 2);
  assert.equal(authorizationKeys[0], authorizationKeys[1], "the orphan resend must reuse the exact same Idempotency-Key as the withdrawal entry's own pending command");

  // The withdrawal entry's own row for the same contract must now reflect
  // the real, definitive rejection -- not a stale `selected` confirmation
  // that would resend the exact same already-rejected version a second time.
  // (The orphaned-command section's own entry stops offering a resend too --
  // its `<li>` now reports the real conflict instead -- but it is not
  // expected to vanish entirely, since the contract is still absent from
  // the main list; see the dedicated orphan-conflict test above for that.)
  await until(() => button("重新讀取"), "the row must offer a resend-free reread instead, once a verifiably newer version arrives");
  assert.equal(button("取消"), undefined, "a stale `selected` confirmation must not survive a definitive rejection learned through a different entry point");
  assert.equal(button("確認撤回資料授權"), undefined, "the already-rejected version must not be offered for a repeat submission");

  await click("重新讀取");
  await until(() => button("撤回這筆授權") && !button("撤回這筆授權").disabled, "a verifiably newer version (4) lifts the lock");
  assert.equal(authorizationKeys.length, 2, "the already-rejected version must never have been resubmitted a third time");
});

test("MEMBER_WORKSPACE_NOT_FOUND on a non-withdrawal resend (e.g. the entitlement happens to be suspended) is not a definitive rejection -- the read-permission gate ahead of the command bus cannot tell a transient suspension apart from the original command's own outcome", async (t) => {
  const decisionRow = {
    decision_id: "d1", decided_at: "2026-11-01T00:00:00Z", research_kind: "shared",
    report_version_id: "rv1", publication_id: "pub1", adoption_status: "unknown", execution_status: "unknown",
  };
  const base = { decisions: [decisionRow], allowed_actions: ["report_member_portfolio_adoption"] };
  const { calls } = await setupScreen(t, {
    detail: [
      () => ok(workspace(3, AUTHORIZED, { ...base, adoption_reports: [] })), // initial open
      // The read-permission gate the ambiguous-404 came through applies to a
      // plain GET too (same `_record` check) -- the entitlement really is
      // suspended right now, so a manual read also returns 404.
      () => failed("MEMBER_WORKSPACE_NOT_FOUND", 404),
      () => ok(workspace(4, AUTHORIZED, { ...base, adoption_reports: [{ id: "rep-1", decision_id: "d1", publication_id: "pub1", adoption: "adopted", report_version_id: "rv1", research_kind: "shared", recorded_at: "2026-11-01T00:20:00Z", authorization_version: 1, execution_evidence: null }] })),
    ],
    decision: [
      lost,
      () => failed("MEMBER_WORKSPACE_NOT_FOUND", 404), // entitlement suspended between the lost response and this resend
      () => ok({ contract_id: CONTRACT, version: 4, adoption_report_id: "rep-1" }), // access restored; the real receipt replays
    ],
  });
  await openWorkspaceDetail();
  await click("送出本人回報");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));
  assert.ok(find('[role="status"]')?.textContent.includes("專屬投組可使用"), "the workspace content is still shown before the ambiguous read-denial is ever learned");

  await click("重送原請求");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));
  assert.ok(
    button("重送原請求") && button("重讀資料"),
    "MEMBER_WORKSPACE_NOT_FOUND on resend must be treated like a lost response, not a clean rejection",
  );
  // The read-permission gate's 404 is definitive for READING even though the
  // command's own outcome stays unknown: the stale "專屬投組可使用" content
  // from before must be cleared immediately -- not left showing as current
  // until the user happens to click a separate manual reread -- while the
  // resend banner (the command identifier) stays right alongside it.
  assert.equal(calls.detail, 1);
  await click("重讀資料");
  assert.equal(calls.detail, 2);
  await until(() => anyAlertIncludes("無法檢視此工作區"));
  assert.ok(anyAlertIncludes("尚無法確認儲存結果"), "the unresolved command's own identifier must stay visible alongside the read-denial");
  assert.doesNotMatch(
    document.querySelector("main").textContent, /專屬投組可使用/,
    "stale workspace content from before the read-denial was learned must not keep rendering as current",
  );

  await click("重送原請求");
  await until(() => find('[role="status"]')?.textContent.includes("已儲存"));
  assert.equal(button("重送原請求"), undefined, "once access is restored, the exact same resend's real receipt (a replay of its own past success) resolves it");
  await until(() => calls.detail === 3);
  assert.doesNotMatch(document.querySelector("main").textContent, /無法檢視此工作區/, "access being restored must lift the read-denial banner once this success's own refresh lands");
});

test("a different 404 (MEMBER_SOURCE_NOT_FOUND) on a resend remains a definitive rejection -- it must not be swallowed into the ambiguous read-permission-gate treatment reserved for MEMBER_WORKSPACE_NOT_FOUND", async (t) => {
  await setupScreen(t, {
    detail: [() => ok(workspace(5, AUTHORIZED, { allowed_actions: ["bind_member_portfolio_source"], portfolio: null, source_history: [] }))],
    portfolio: [lost, () => failed("MEMBER_SOURCE_NOT_FOUND", 404)],
  });
  await openWorkspaceDetail();
  const sourceInput = () => [...document.querySelectorAll("input")].find((item) => item.labels?.[0]?.textContent.includes("已驗證來源快照"));
  const advisorInput = () => [...document.querySelectorAll("input")].find((item) => item.labels?.[0]?.textContent.includes("指派顧問"));
  await act(async () => {
    const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
    setValue.call(sourceInput(), "missing-source");
    sourceInput().dispatchEvent(new window.Event("input", { bubbles: true }));
    setValue.call(advisorInput(), "adv-404");
    advisorInput().dispatchEvent(new window.Event("input", { bubbles: true }));
  });
  await click("儲存來源與 Agent 關聯");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  await click("重送原請求");
  await until(() => find('[role="alert"]')?.textContent.includes("找不到屬於本會員的已驗證資料來源"));
  assert.equal(button("重送原請求"), undefined, "a genuine MEMBER_SOURCE_NOT_FOUND must remain a definitive rejection, distinct from MEMBER_WORKSPACE_NOT_FOUND's ambiguous read-permission-gate treatment");
});

// --- Sixth-round findings: the main contract list is a plain read like any
// other and must feed the SAME session-wide observed-version floor as the
// withdrawable list and a workspace detail GET (previously it fed nothing at
// all); a withdrawal's "is this still withdrawn?" banner must correct itself
// once a LATER read -- through any entry point -- contradicts a check that
// already came back looking sufficient; and a command's shared, definitive
// settlement reaching a DIFFERENT entry point (the orphaned-command resend)
// must not leave a stale, frozen "still unresolved" banner behind in the
// entry point that originally submitted it. ---

test("the main contract list observing a re-authorization the withdrawable list itself has not refreshed to yet must still block a false 'still withdrawn' claim", async (t) => {
  const row = { contract_id: CONTRACT, version: 3, authorization_version: 2, scopes: ["member_portfolio_analysis", "member_execution_reporting"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const REGRANTED = Object.freeze({
    id: "auth-0005", version: 5, scopes: ["member_portfolio_analysis", "member_execution_reporting"],
    profile_version: 1, policy_version: "synthetic-member-portfolio-v1", recorded_at: "2026-12-01T00:20:00Z",
  });
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [
      // The withdrawal's own post-resend verification GET, issued before the
      // main list's refresh (below) has resolved: scopes empty, at exactly
      // this command's own settled version -- indistinguishable from
      // genuinely still withdrawn by itself.
      () => ok(workspace(4, { ...AUTHORIZED, version: 3, scopes: [] })),
      // Once the main list's refresh reveals a newer version, the fix
      // re-checks again -- this time landing on the concurrent re-grant.
      () => ok(workspace(5, REGRANTED)),
    ],
    // Deliberately NEVER reflects the concurrent re-authorization -- only the
    // main list (below) ever reveals it, exercising the exact gap a sixth
    // reopen found: the main list previously fed this session's observed-
    // version floor NOTHING AT ALL.
    withdrawable: [() => ok(page), () => ok(page)],
    // The first read is consistent with the withdrawable list (version 3);
    // by the time the withdrawal's own resend settles and `onWithdrawn`
    // refreshes this list, a concurrent, independent re-authorization has
    // already bumped the aggregate to version 5.
    list: [
      () => ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 3, status: "active" }], next_cursor: null }),
      () => ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 5, status: "active" }], next_cursor: null }),
    ],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 4 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));

  await click("確認撤回資料授權");
  await until(() => calls.list === 2, "a successful withdrawal must refresh the main list too");
  await until(
    () => !(find('[role="status"]')?.textContent ?? "").includes("已撤回資料授權"),
    "the main list alone having observed a newer (re-authorized) version must eventually block the claim, even though the withdrawable list and the first verification GET both still looked exactly like 'still withdrawn'",
  );
  assert.match(find('[role="alert"]').textContent, /版本 4/, "the command's own settled version is still reported");
});

test("a withdrawal's 'still withdrawn' banner self-corrects once a LATER read -- through any entry point -- contradicts a check that had already looked sufficient", async (t) => {
  const row = { contract_id: CONTRACT, version: 3, authorization_version: 2, scopes: ["member_portfolio_analysis", "member_execution_reporting"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const REGRANTED = Object.freeze({
    id: "auth-0005", version: 5, scopes: ["member_portfolio_analysis", "member_execution_reporting"],
    profile_version: 1, policy_version: "synthetic-member-portfolio-v1", recorded_at: "2026-12-01T00:20:00Z",
  });
  const { calls } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [
      () => ok(workspace(4, { ...AUTHORIZED, version: 3, scopes: [] })), // the withdrawal's own verification GET
      () => ok(workspace(4, REGRANTED)), // opening the contract's own detail, still unaware of the later bump below
      () => ok(workspace(5, REGRANTED)), // re-checked again once onBack's refresh reveals the newer version
    ],
    // Never itself reveals the concurrent re-grant -- stays consistent with
    // version 3 throughout.
    withdrawable: [() => ok(page), () => ok(page)],
    // Both list reads, up to and including the withdrawal's own settlement,
    // stay consistent with version 3/4 -- nothing yet contradicts the
    // verification GET's own "still withdrawn" snapshot. Only the THIRD
    // read, triggered by returning from the contract's own detail view
    // (`onBack` -> `refreshPage`) -- nothing to do with this withdrawal --
    // is the first read anywhere to reveal the concurrent re-grant.
    list: [
      () => ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 3, status: "active" }], next_cursor: null }),
      () => ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 4, status: "active" }], next_cursor: null }),
      () => ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 5, status: "active" }], next_cursor: null }),
    ],
    authorization: [lost, () => ok({ contract_id: CONTRACT, version: 4 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認撤回結果"));

  await click("確認撤回資料授權");
  await until(() => find('[role="status"]')?.textContent.includes("已撤回資料授權"), "nothing yet contradicts the fresh-enough verification GET");

  // Opening the SAME contract's own detail view and returning -- no full
  // screen remount, the SAME still-mounted WithdrawalPanel instance -- is
  // the first read anywhere to learn of the concurrent re-grant (via
  // `onBack`'s `refreshPage`). The shared session (settlement and
  // verification alike) must notice without needing a remount at all.
  await click(CONTRACT);
  await until(() => find("#ux4-12 h2")?.textContent.includes(CONTRACT));
  await click("返回契約清單");
  await until(() => calls.list === 3);
  await until(
    () => !(find('[role="status"]')?.textContent ?? "").includes("已撤回資料授權"),
    "a later read observed through ANY entry point contradicting the earlier check must retract the stale 'still withdrawn' claim, not leave it frozen",
  );
  assert.match(find('[role="alert"]').textContent, /版本 4/, "the command's own settled version is still reported once retracted");
});

test("a command's shared settlement reaching a DIFFERENT entry point (the orphaned-command resend) must not leave the originating entry point's own frozen 'still unresolved' banner behind", async (t) => {
  const row = { contract_id: CONTRACT, version: 3, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const { authorizationKeys } = await setupScreen(t, {
    showWithdrawal: true,
    // The entitlement is already suspended: the main list is empty from the
    // start, so the pending withdrawal is orphaned relative to it even
    // though the withdrawable list itself still shows the row.
    list: [() => ok({ items: [], next_cursor: null }), () => ok({ items: [], next_cursor: null })],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [] })],
    // The confirm's own response is lost; a real, definitive 412 is only
    // ever learned later, through the orphaned-command entry's own resend.
    authorization: [lost, () => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => anyAlertIncludes("尚無法確認撤回結果"));

  await until(() => find("#member-unresolved-heading"));
  await click("重送原請求");
  await until(() => authorizationKeys.length === 2);
  await until(() => anyAlertIncludes("工作區已更新"), "the real, definitive 412 learned through the orphaned entry must be reported");
  assert.ok(
    !anyAlertIncludes("尚無法確認撤回結果"),
    "the withdrawal entry's own banner for this exact command must disappear once the shared registry learns its real outcome through a DIFFERENT entry point -- it must never be a frozen local copy that only ever clears from its own submit()",
  );
  assert.equal(authorizationKeys.length, 2, "the already-rejected command must never be resent a third time just because the stale local banner would otherwise have offered to");
});

// --- Seventh-round findings: a pending NON-withdrawal command (the member's
// own adoption report) sharing a contract with the member's independent
// self-service withdrawal entry must not block that withdrawal, even once
// the entitlement the report depended on is suspended (a withdrawal depends
// only on member ownership, never on entitlement visibility -- see
// `isWithdrawal`'s own doc comment). Submitting the withdrawal must neither
// resend, overwrite, nor discard the report; the report stays queryable by
// its own key once access is restored, and a different identity inherits
// neither command. ---

test("an unresolved own-report command, and the entitlement it depends on being suspended, do not block an independent self-service withdrawal -- the withdrawal neither resends nor discards the report, which stays queryable by its own key once access is restored; a different identity inherits neither", async (t) => {
  const decisionRow = {
    decision_id: "d1", decided_at: "2026-11-01T00:00:00Z", research_kind: "shared",
    report_version_id: "rv1", publication_id: "pub1", adoption_status: "unknown", execution_status: "unknown",
  };
  const base = { decisions: [decisionRow], allowed_actions: ["report_member_portfolio_adoption"] };
  const TWO_SCOPES = Object.freeze({
    id: "auth-0001", version: 1, scopes: ["member_portfolio_analysis", "member_execution_reporting"],
    profile_version: 1, policy_version: "synthetic-member-portfolio-v1", recorded_at: "2026-12-01T00:00:00Z",
  });
  const row = (version) => ({ contract_id: CONTRACT, version, authorization_version: 1, scopes: ["member_portfolio_analysis", "member_execution_reporting"] });
  const page = (version) => ({ items: [row(version)], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) });
  const { authorizationKeys, decisionKeys, calls } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [
      () => ok(workspace(3, TWO_SCOPES, { ...base, adoption_reports: [] })), // initial open
      // Known read denial prevents any automatic verification GET.
    ],
    decision: [
      lost, // the report actually lands server-side (aggregate -> v4), but the response never reaches the client
      () => failed("MEMBER_WORKSPACE_NOT_FOUND", 404), // resend attempted while suspended -- still ambiguous, not rejected
      () => ok({ contract_id: CONTRACT, version: 4, adoption_report_id: "rep-1" }), // access restored: the real receipt replays
    ],
    // The main list shows the contract initially, then goes empty once the
    // entitlement is suspended. The withdrawable list still shows it
    // throughout -- withdrawal depends only on member ownership, never
    // entitlement visibility -- advancing to v4 once it reflects the report
    // having actually landed server-side.
    list: [
      () => ok({ items: [{ contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null, version: 3, status: "active" }], next_cursor: null }),
      () => ok({ items: [], next_cursor: null }),
      () => ok({ items: [], next_cursor: null }),
      () => ok({ items: [], next_cursor: null }),
      () => ok({ items: [], next_cursor: null }),
    ],
    withdrawable: [() => ok(page(3)), () => ok(page(4)), () => ok({ ...page(4), items: [] })],
    authorization: [() => ok({ contract_id: CONTRACT, version: 5 })],
  });
  await openWorkspaceDetail();
  await click("送出本人回報");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));

  // Resend while suspended: ambiguous for the report itself (the
  // read-permission gate ahead of the command bus, never the bus rejecting
  // it), but definitive for reading -- stale content clears, the report's
  // own pending identity does not.
  await click("重送原請求");
  assert.equal(calls.detail, 1);
  await until(() => anyAlertIncludes("無法檢視此工作區"));
  assert.ok(anyAlertIncludes("尚無法確認儲存結果"), "the report's own pending identity survives the read-denial");
  assert.equal(decisionKeys.length, 2, "exactly two decision requests so far: the original (lost), and this resend");
  assert.equal(decisionKeys[0], decisionKeys[1], "the resend while suspended must carry the report's own original Idempotency-Key, never mint a new one");

  await click("返回契約清單");
  await until(() => button("撤回這筆授權"));
  assert.ok(
    button("撤回這筆授權"),
    "an unresolved report for this contract, with the entitlement now suspended on top, must not block an independent withdrawal",
  );

  await click("撤回這筆授權");
  await click("確認撤回資料授權");
  await until(() => anyAlertIncludes("版本 5"), "the withdrawal's own settled version is reported");
  assert.equal(calls.authorization, 1, "the withdrawal is submitted exactly once, entirely independently of the report");
  assert.equal(authorizationKeys.length, 1);
  assert.doesNotMatch(
    find('[role="status"]')?.textContent ?? "", /已撤回資料授權/,
    "with the entitlement still suspended, the denied detail must not be preloaded -- this must stay honestly unresolved, never fabricated as confirmed",
  );

  // The report's own unresolved identity must still be exactly as it was --
  // neither resolved nor discarded by the independent withdrawal having gone
  // through -- and stays queryable from its own dedicated (orphaned) entry
  // now that the contract is gone from the main list.
  await until(() => find("#member-unresolved-heading"), "the still-unresolved report must stay queryable even though the contract is absent from the main list");
  assert.ok(find('[role="alert"]')?.textContent.includes(CONTRACT));
  assert.equal(button("撤回這筆授權"), undefined, "the withdrawal itself is resolved -- the withdrawable list is now empty");

  // Access restored: the report's own resend (the exact same key) now
  // reaches the command bus for real and replays its own past success.
  await click("重送原請求");
  await until(() => calls.decision === 3);
  await until(
    () => find("#member-unresolved-heading")?.parentElement.textContent.includes("版本 4 生效"),
    "the report's own resend outcome is reported once access is restored",
  );
  assert.equal(button("重送原請求"), undefined, "a resolved command must stop offering a resend");
  assert.equal(calls.decision, 3, "only the report's own original key was ever sent -- never a second, distinct command");
  assert.equal(decisionKeys.length, 3);
  assert.ok(
    decisionKeys.every((key) => key === decisionKeys[0]),
    "all three decision requests (the original, the resend while suspended, and the resend once access is restored) must carry the exact same Idempotency-Key -- never a second, distinct command",
  );

  // A different identity (a fresh login session) for the SAME contract id
  // inherits neither the report's pending identity nor the fact that the
  // withdrawal already happened.
  const { calls: callsB } = await setupScreen(t, {
    detail: [() => ok(workspace(3, TWO_SCOPES, { ...base, adoption_reports: [] }))],
  });
  await openWorkspaceDetail();
  await until(() => callsB.detail === 1);
  assert.ok(button("送出本人回報") && !button("送出本人回報").disabled, "a different identity must start clean -- inheriting neither the report's pending state nor the withdrawal");
});

// --- Eighth-round findings: an ambiguous read-denial resolving only AFTER a
// full-screen remount must still reach the CURRENTLY mounted instance, not
// just the (now-unmounted) one that originated the resend; a command's own
// shared settlement must surface even in a mount that never itself called
// `execute()` for it; a verification GET that was started earlier but
// resolves LATER than one started after it must never overwrite the fresher
// one; and a success or conflict settling for one command must only ever
// RAISE the shared stale-version floor, never pull it back down just because
// a different, slower command's own target version happens to be lower. ---

test("an ambiguous read-denial that resolves only AFTER a full-screen remount still clears stale content in the newly mounted instance -- not just the one (now unmounted) that originated the resend", async (t) => {
  const decisionRow = {
    decision_id: "d1", decided_at: "2026-11-01T00:00:00Z", research_kind: "shared",
    report_version_id: "rv1", publication_id: "pub1", adoption_status: "unknown", execution_status: "unknown",
  };
  const base = { decisions: [decisionRow], allowed_actions: ["report_member_portfolio_adoption"] };
  let resolveDecision;
  const { calls, remount } = await setupScreen(t, {
    detail: [
      () => ok(workspace(3, AUTHORIZED, { ...base, adoption_reports: [] })), // initial open
      () => ok(workspace(3, AUTHORIZED, { ...base, adoption_reports: [] })), // the freshly remounted instance's own open -- nothing has denied reading yet
    ],
    decision: [
      lost, // the original submission's response is lost
      () => new Promise((resolve) => { resolveDecision = resolve; }), // the resend, submitted from the SOON-TO-BE-UNMOUNTED instance; stays unresolved across the remount below
    ],
  });
  await openWorkspaceDetail();
  await click("送出本人回報");
  await until(() => find('[role="alert"]')?.textContent.includes("尚無法確認儲存結果"));
  await click("重送原請求"); // fires the second decision call from THIS (about to be unmounted) instance; stays pending until resolveDecision below

  // A full navigation away and back (same identity) while the resend is still
  // in flight: the instance that submitted it is gone; only the shared
  // registry can still reach whoever is mounted when the response arrives.
  await remount();
  await openWorkspaceDetail();
  await until(() => document.querySelector("main").textContent.includes("專屬投組可使用"));
  assert.equal(calls.detail, 2, "the freshly remounted instance issued its own GET rather than trusting a stale snapshot");
  assert.ok(
    find('[role="status"]')?.textContent.includes("送出中"),
    "the still-unresolved (and still in-flight) resend, submitted by the now-unmounted instance, reads as busy in the freshly mounted one through the shared registry",
  );

  // The resend finally settles now -- but it settles through the ORIGINAL
  // (already unmounted) instance's own `execute()` closure; its own `refresh()`
  // call is a no-op on a component that no longer exists.
  await act(async () => { resolveDecision(failed("MEMBER_WORKSPACE_NOT_FOUND", 404)); });
  assert.equal(calls.detail, 2);
  await until(() => anyAlertIncludes("無法檢視此工作區"));
  assert.ok(anyAlertIncludes("尚無法確認儲存結果"), "the resend's own pending identity survives, shared across the remount");
  assert.doesNotMatch(
    document.querySelector("main").textContent, /專屬投組可使用/,
    "stale content from before the read-denial was learned must not keep rendering as current in the newly mounted instance",
  );
});

test("a command's own shared settlement is shown in a freshly (re)mounted WorkspaceDetail that never itself ran execute() for it -- not silently blank just because this mount's own local state has no memory of it", async (t) => {
  const decisionRow = {
    decision_id: "d1", decided_at: "2026-11-01T00:00:00Z", research_kind: "shared",
    report_version_id: "rv1", publication_id: "pub1", adoption_status: "unknown", execution_status: "unknown",
  };
  const base = { decisions: [decisionRow], allowed_actions: ["report_member_portfolio_adoption"] };
  let resolveDecision;
  const { calls, remount } = await setupScreen(t, {
    detail: [
      () => ok(workspace(3, AUTHORIZED, { ...base, adoption_reports: [] })), // initial open
      () => ok(workspace(3, AUTHORIZED, { ...base, adoption_reports: [] })), // the freshly remounted instance's own open, before the command settles
    ],
    decision: [() => new Promise((resolve) => { resolveDecision = resolve; })], // stays unresolved across the remount below
  });
  await openWorkspaceDetail();
  await click("送出本人回報"); // fires the only decision call; stays unresolved across the remount below

  await remount();
  await openWorkspaceDetail();
  await until(() => calls.detail === 2);
  assert.ok(
    find('[role="status"]')?.textContent.includes("送出中"),
    "the still in-flight command reads as busy in the freshly remounted instance",
  );

  // The command finally settles now, through the ORIGINAL (already unmounted)
  // instance's own execute() closure -- its own local `result` state update
  // is a no-op; this freshly mounted instance's own `result` was never set
  // either, since it never itself called execute() for this command.
  await act(async () => { resolveDecision(ok({ contract_id: CONTRACT, version: 4, adoption_report_id: "rep-1" })); });
  await until(
    () => !find('[role="status"]')?.textContent?.includes("送出中"),
    "the busy lock lifts once the in-flight command resolves",
  );
  assert.match(
    find('[role="status"]')?.textContent ?? "", /版本 4/,
    "the command's own settlement -- recorded in the shared registry, never observed locally by this mount's own execute() -- must still surface the version it actually settled at, not render blank",
  );
  assert.ok(button("重新讀取最新版本"), "the settled version is now a stale floor for this mount's still-unrefreshed view");
});

test("a verification GET started before a full-screen remount, but resolving AFTER one started by the freshly mounted instance, must never overwrite the fresher one's result", async (t) => {
  const row = { contract_id: CONTRACT, version: 3, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = (version) => ({ items: [{ ...row, version }], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) });
  let resolveFirstGet;
  let resolveSecondGet;
  const { calls, remount } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [
      () => new Promise((resolve) => { resolveFirstGet = resolve; }), // the verification GET started BEFORE the remount
      () => new Promise((resolve) => { resolveSecondGet = resolve; }), // the verification GET started by the freshly mounted instance, AFTER the remount
    ],
    // (1) the initial mount, (2) submit()'s own unconditional refresh() once
    // the withdrawal below settles, (3) the freshly remounted WithdrawalPanel
    // instance's own fresh mount.
    withdrawable: [
      () => ok(page(3)),
      () => ok({ items: [], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) }),
      () => ok({ items: [], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) }),
    ],
    authorization: [() => ok({ contract_id: CONTRACT, version: 4 })],
  });
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權"); // settles ok at version 4; the verification effect starts the FIRST GET, held pending
  await until(() => calls.detail === 1, "the withdrawal's own success starts its post-command verification GET");

  // Full navigation away and back: a brand-new MemberPortfolioScreen/
  // WithdrawalPanel instance mounts, but the shared registry (including the
  // still-unresolved settlement and the still-pending first verification
  // attempt, neither of which this fresh instance itself ever started) is
  // shared. Its own very first effect pass sees the same settlement with
  // nothing yet recorded in `verificationByContract` (the first GET has not
  // resolved) and so starts its OWN, independent, second verification GET --
  // exactly the shape of a real full-screen remount landing in the middle of
  // an already in-flight post-command check.
  await remount();
  await until(() => calls.detail === 2, "the freshly mounted instance's own first effect pass starts a second verification GET");

  // The SECOND (fresher) GET resolves first, confirming the withdrawal still
  // holds at the version it actually needs to be checked against.
  await act(async () => { resolveSecondGet(ok(workspace(5, WITHDRAWN))); });
  await until(() => document.querySelector("main").textContent.includes("已撤回資料授權"), "the fresher verification result is shown as soon as it resolves");

  // The FIRST (stale, pre-remount) GET finally resolves now, well after the
  // fresher one already wrote its result -- with a snapshot that, taken in
  // isolation, would misleadingly look like a re-grant.
  await act(async () => { resolveFirstGet(ok(workspace(4, { ...AUTHORIZED, version: 3, scopes: ["member_portfolio_analysis", "member_execution_reporting"] }))); });
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.ok(
    document.querySelector("main").textContent.includes("已撤回資料授權"),
    "the stale, earlier-started GET -- resolving only after a fresher one already wrote its result -- must never overwrite it, even though it resolves later in wall-clock time",
  );
});

test("a success or conflict settling for one command must only ever RAISE the shared stale-version floor -- never reduce it back down because a different, slower command's own target version happens to be lower, regardless of which one started first", async (t) => {
  const decisionRow = {
    decision_id: "d1", decided_at: "2026-11-01T00:00:00Z", research_kind: "shared",
    report_version_id: "rv1", publication_id: "pub1", adoption_status: "unknown", execution_status: "unknown",
  };
  const base = { decisions: [decisionRow], allowed_actions: ["report_member_portfolio_adoption"] };
  const TWO_SCOPES = Object.freeze({
    id: "auth-0001", version: 1, scopes: ["member_portfolio_analysis", "member_execution_reporting"],
    profile_version: 1, policy_version: "synthetic-member-portfolio-v1", recorded_at: "2026-12-01T00:00:00Z",
  });
  const row = (version) => ({ contract_id: CONTRACT, version, authorization_version: 1, scopes: ["member_portfolio_analysis", "member_execution_reporting"] });
  const page = (version) => ({ items: [row(version)], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) });
  let resolveDecision;
  const { remount } = await setupScreen(t, {
    showWithdrawal: true,
    detail: [() => ok(workspace(3, TWO_SCOPES, { ...base, adoption_reports: [] }))], // initial open
    // The report's own submission -- captured by `runCommand` while the
    // shared floor is still undefined -- stays unresolved across the full
    // navigation below, well past the point where the withdrawal's own real
    // 412 (targeting the higher version 4) has already raised the floor.
    decision: [() => new Promise((resolve) => { resolveDecision = resolve; })],
    // (1) WithdrawalPanel's own initial mount, BEFORE WorkspaceDetail is ever
    // opened -- version 3, consistent with the detail GET, so WorkspaceDetail's
    // own view is not pre-emptively locked by a separately-observed newer
    // version before the report is ever submitted; (2) the freshly remounted
    // instance's own mount, now showing a genuinely newer version 4 (an
    // independent write landed while the report was still in flight); (3)
    // submit()'s own unconditional refresh() once the 412 below settles,
    // still 4.
    withdrawable: [3, 4, 4, 4].map(version => () => ok(page(version))),
    authorization: [() => failed("STALE_AGGREGATE_VERSION", 412)],
  });
  await openWorkspaceDetail();
  await click("送出本人回報"); // targets version 3; stays unresolved (busy) across the full navigation below

  // A full navigation away (a real app-level route change, e.g. #/work --
  // simulated the same way as the existing full-remount tests above) is NOT
  // gated by WorkspaceDetail's own in-screen "返回契約清單" button (which stays
  // disabled while busy) -- the report's in-flight command keeps running
  // regardless, exactly like every other full-remount scenario in this file.
  await remount();
  await until(() => button("撤回這筆授權"));
  await click("撤回這筆授權");
  await click("確認撤回資料授權"); // targets version 4 (the withdrawable row); gets a real, immediate 412
  await until(() => find('[role="alert"]')?.textContent.includes("無法依原版本撤回"));
  await until(
    () => button("撤回這筆授權") && button("撤回這筆授權").disabled,
    "the real 412 locks the shared floor at version 4",
  );

  // The report's own response -- captured back when the floor was still
  // undefined, well before the withdrawal's 412 above -- finally arrives now,
  // targeting the strictly OLDER version 3.
  await act(async () => { resolveDecision(ok({ contract_id: CONTRACT, version: 3, adoption_report_id: "rep-1" })); });
  await new Promise((resolve) => setTimeout(resolve, 20)); // let the settlement propagate
  assert.equal(
    button("撤回這筆授權").disabled, true,
    "the floor must stay at the higher, already-known-rejected version 4 -- a later-settling command's own lower target version must never pull it back down",
  );
});

// PR 131, Codex review of 42c52f5. Only the transport is synthetic.
// The companion TestClient case checks real receipts and domain event counts.
const detailUrl = BASE + "/" + CONTRACT;
const ownUrl = BASE + "/withdrawable-authorizations";
const reportUrl = detailUrl + "/decisions/d1/adoption-reports";
const authUrl = detailUrl + "/authorization";
const receipt = version => ok({ contract_id: CONTRACT, version, adoption_report_id: version === 4 ? "r1" : null });
const denied = () => failed("MEMBER_WORKSPACE_NOT_FOUND", 404);
const conflict = () => failed("STALE_AGGREGATE_VERSION", 412);

async function mountApp(t, transport) {
  const dom = new JSDOM("<main></main>", { url: "https://example.invalid/admin/?as=member-a#/entitlements" });
  const originalFetch = globalThis.fetch;
  const { window } = dom;
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); globalThis.fetch = originalFetch; });
  const identities = ["member-a", "member-b"].map(key => ({ key, label: key, roles: ["member"], authorization: key }));
  let other;
  globalThis.fetch = async (url, init) => {
    if (url === "/health/ready") return ok({ status: "ready", modules: [{ module_id: "M02", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return ok({ items: identities });
    if (url === "/api/v1/work-items") return ok({ items: [] });
    if (init.headers.get("Authorization") === "member-b") return other(url, init);
    return transport(url, init);
  };
  const { App } = await import(pathToFileURL(join(screenOutDir, "app.js")).href);
  await act(async () => app.render(createElement(App)));
  assert.ok(find("#ux4-12"), document.body.textContent);
  const navigate = hash => act(async () => {
    window.history.replaceState(null, "", hash);
    window.dispatchEvent(new window.Event("hashchange"));
  });
  return async login => {
    if (login) {
      other = login;
      await act(async () => {
        const select = find(".identity select");
        select.value = "member-b";
        select.dispatchEvent(new window.Event("change", { bubbles: true }));
      });
    } else {
      await navigate("#/work");
      assert.equal(find("#ux4-12"), null);
      await navigate("#/entitlements");
    }
  };
}

async function recovery(t, decision, authorization) {
  const state = { version: 3, visible: true, own: true, gets: [], posts: [] };
  state.detail = () => ok(workspace(state.version, AUTHORIZED, {
    portfolio: portfolioRef(), allowed_actions: ["report_member_portfolio_adoption"],
    decisions: [{ decision_id: "d1", publication_id: "p1", adoption_status: "unknown", execution_status: "unknown" }],
  }));
  const report = queue(...decision);
  const auth = queue(...authorization);
  const remount = await mountApp(t, (url, init) => {
    if (init.method === "POST") {
      state.posts.push({ url, key: init.headers.get("Idempotency-Key"), match: init.headers.get("If-Match"), body: JSON.parse(init.body) });
      return url === reportUrl ? report() : auth();
    }
    state.gets.push(url);
    const row = { contract_id: CONTRACT, version: state.version, status: state.status ?? "active", authorization_version: 1, scopes: AUTHORIZED.scopes };
    if (url === BASE && state.mainRead) return state.mainRead();
    if (url === ownUrl && state.ownRead) return state.ownRead();
    if (state.listFailure && [BASE, ownUrl].includes(url)) return failed("UNAVAILABLE", 503);
    if (url === BASE) return ok({ items: state.visible ? [row] : [], next_cursor: null });
    if (url === ownUrl) return ok({ items: state.rows ?? (state.own ? [row] : []), next_cursor: null,
      policy_version: AUTHORIZED.policy_version, policy_sha256: "b".repeat(64) });
    if (url === detailUrl) return state.detail();
    throw new Error(url);
  });
  return Object.assign(state, { remount });
}

async function withdraw() {
  await click("撤回這筆授權");
  await click("確認撤回資料授權");
}

function checkPost(post, url, version, body) {
  assert.ok(post.key);
  assert.deepEqual(post, { url, match: '"' + version + '"', body, key: post.key });
}
const withdrawalBody = { scopes: [], policy_version: AUTHORIZED.policy_version, policy_sha256: "b".repeat(64) };

test("PR131 late list resend denial clears remounted detail and retains report", async t => {
  let release;
  const s = await recovery(t, [lost, () => new Promise(resolve => { release = resolve; }), () => receipt(4)], []);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.visible = false;
  s.version = 4;
  await click("返回契約清單");
  await click("重送原請求");
  s.visible = true;
  await s.remount();
  await openWorkspaceDetail();
  assert.ok(button("送出本人回報"));
  s.detail = denied;
  s.gets.length = 0;
  await act(async () => release(denied()));
  assert.deepEqual(s.gets, []);
  assert.doesNotMatch(document.body.textContent, /會員持倉來源|專屬投組可使用|送出本人回報/);
  s.detail = () => ok(workspace(4));
  await click("重送原請求");
  checkPost(s.posts[0], reportUrl, 3, { adoption: "adopted", executed_at: null });
  assert.deepEqual(s.posts, Array(3).fill(s.posts[0]));
  assert.match(document.body.textContent, /版本 4 生效/);
});

for (const status of [200, 412]) test("PR131 grant " + status + " invalidates v4 until explicit v5 read", async t => {
  const s = await recovery(t, [], [() => ok({ contract_id: CONTRACT, version: 4 }), status === 200 ? () => receipt(5) : conflict]);
  s.detail = () => ok(workspace(4, WITHDRAWN));
  await withdraw();
  assert.match(document.body.textContent, /已撤回資料授權/);
  s.version = 4;
  await openWorkspaceDetail();
  s.detail = () => failed("UNAVAILABLE", 503);
  await click("確認授權用途");
  await click("返回契約清單");
  assert.doesNotMatch(document.body.textContent, /已撤回資料授權/);
  assert.match(document.body.textContent, /現況待查/);
  s.version = 5;
  await s.remount();
  s.detail = () => ok(workspace(5, { ...AUTHORIZED, version: 3 }));
  await openWorkspaceDetail();
  await click("返回契約清單");
  assert.match(document.body.textContent, /目前已有新的授權/);
  checkPost(s.posts[0], authUrl, 3, withdrawalBody);
  checkPost(s.posts[1], authUrl, 4, { ...withdrawalBody, scopes: AUTHORIZED.scopes, policy_sha256: "a".repeat(64) });
  assert.equal(s.posts.length, 2);
});

for (const visible of [true, false]) test("PR131 two lost receipts independently recoverable, visible=" + visible, async t => {
  let release;
  const s = await recovery(t, [lost, () => failed("BUSY", 429), () => new Promise(resolve => { release = resolve; })],
    [lost, () => receipt(5)]);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.version = 4;
  await click("返回契約清單");
  await withdraw();
  s.version = 5;
  s.own = false;
  s.visible = visible;
  s.detail = () => ok(workspace(5, WITHDRAWN));
  await s.remount();
  const entries = () => [...document.querySelectorAll("button")].filter(b => b.textContent === "重送原請求");
  assert.equal(entries().length, 2);
  if (visible) await openWorkspaceDetail();
  const retry = async (label, version) => {
    const target = entries().find(b => b.closest("li")?.textContent.includes(label));
    assert.ok(target && !target.disabled);
    assert.match(target.closest("li").textContent, new RegExp(CONTRACT + ".*版本 " + version));
    await act(async () => target.click());
  };
  await retry("本人回報", 3);
  await retry("本人回報", 3);
  await retry("撤回", 4);
  assert.match(document.body.textContent, /撤回.*版本 5 生效/);
  await act(async () => release(receipt(4)));
  assert.equal(entries().length, 0);
  assert.match(document.body.textContent, /本人回報.*版本 4 生效/);
  const [report, withdrawal] = s.posts;
  checkPost(report, reportUrl, 3, { adoption: "adopted", executed_at: null });
  checkPost(withdrawal, authUrl, 4, withdrawalBody);
  assert.notEqual(report.key, withdrawal.key);
  assert.deepEqual(s.posts, [report, withdrawal, report, report, withdrawal]);
});

test("PR131 list resend 412 refreshes both lists exactly once", async t => {
  const s = await recovery(t, [], [lost, conflict]);
  s.visible = false;
  s.version = 5;
  await s.remount();
  await withdraw();
  s.own = false;
  s.gets.length = 0;
  await click("重送原請求");
  assert.deepEqual(s.gets.sort(), [BASE, ownUrl].sort());
  assert.ok(!button("撤回這筆授權") && !button("重送原請求"));
  checkPost(s.posts[0], authUrl, 5, withdrawalBody);
  assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
  assert.ok(anyAlertIncludes("工作區已更新"));
});

test("PR131 known denial prevents detail preload after independent withdrawal", async t => {
  const s = await recovery(t, [lost, denied], [() => receipt(5)]);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.detail = denied;
  await click("重送原請求");
  // Even a lagging main list still showing this contract cannot override a denial.
  s.version = 4;
  await click("返回契約清單");
  s.gets.length = 0;
  await withdraw();
  assert.deepEqual(s.gets.sort(), [BASE, ownUrl].sort());
  assert.match(document.body.textContent, /現況待查/);
  assert.deepEqual(s.posts[0], s.posts[1]);
  checkPost(s.posts[2], authUrl, 4, withdrawalBody);
});

test("PR131 late list denial belongs only to the submitting login", async t => {
  let release;
  const s = await recovery(t, [lost, () => new Promise(resolve => { release = resolve; })], []);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.visible = false;
  await click("返回契約清單");
  await click("重送原請求");
  const otherGets = [];
  await s.remount(async url => {
    otherGets.push(url);
    if (url === detailUrl) return ok(workspace(3));
    return ok({ items: url === BASE ? [workspace(3)] : [], next_cursor: null });
  });
  await openWorkspaceDetail();
  await act(async () => release(denied()));
  assert.deepEqual(otherGets.sort(), [BASE, ownUrl, detailUrl].sort());
  assert.equal(button("確認授權用途").disabled, false);
  assert.equal(button("重送原請求"), undefined);
  assert.doesNotMatch(document.body.textContent, /尚無法確認|命令結果|無法檢視/);
  checkPost(s.posts[0], reportUrl, 3, { adoption: "adopted", executed_at: null });
  assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
});

// Codex review of 441a8ee. Exercise both command slots through App's actual routes.
const restricted = /會員持倉來源|專屬投組可使用|決策 d1|送出本人回報/;
test("PR131 R1 late denial followed by an older detail cannot restore restricted data", async t => {
  let release;
  const s = await recovery(t, [lost, () => new Promise(resolve => { release = resolve; }), () => receipt(4)], []);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.visible = false;
  s.version = 4;
  await click("返回契約清單");
  await click("重送原請求");
  s.visible = true;
  await s.remount();
  await openWorkspaceDetail();
  assert.match(document.body.textContent, /會員持倉來源.*決策 d1/s);
  s.version = 3;
  s.gets.length = 0;
  await act(async () => release(denied()));
  assert.deepEqual(s.gets, []);
  assert.doesNotMatch(document.body.textContent, restricted);
  await click("重讀資料");
  assert.doesNotMatch(document.body.textContent, restricted);
  s.version = 4;
  await click("重讀資料");
  assert.match(document.body.textContent, /會員持倉來源.*決策 d1/s);
  await click("重送原請求");
  assert.deepEqual(s.gets, [detailUrl, detailUrl, detailUrl]);
  checkPost(s.posts[0], reportUrl, 3, { adoption: "adopted", executed_at: null });
  assert.deepEqual(s.posts, Array(3).fill(s.posts[0]));
});

test("PR131 R2 unknown grant supersedes a checked withdrawal even with failed or lagging lists", async t => {
  const s = await recovery(t, [], [() => receipt(4), lost, () => receipt(5)]);
  s.detail = () => ok(workspace(4, WITHDRAWN));
  await withdraw();
  assert.match(document.body.textContent, /已撤回資料授權/);
  s.version = 4;
  s.own = false;
  await openWorkspaceDetail();
  await click("確認授權用途");
  s.detail = () => failed("UNAVAILABLE", 503);
  await click("重讀資料");
  s.listFailure = true;
  await click("返回契約清單");
  for (const failedLists of [true, false]) {
    if (!failedLists) {
      s.listFailure = false;
      await s.remount();
    }
    assert.doesNotMatch(document.body.textContent, /已撤回資料授權/);
    assert.match(document.body.textContent, /現況待查/);
    assert.ok(button("重送原請求"));
  }
  s.version = 5;
  s.detail = () => ok(workspace(5, { ...AUTHORIZED, version: 3 }));
  await click("重送原請求");
  assert.match(document.body.textContent, /目前已有新的授權/);
  checkPost(s.posts[1], authUrl, 4, { ...withdrawalBody, scopes: AUTHORIZED.scopes, policy_sha256: "a".repeat(64) });
  assert.deepEqual(s.posts[2], s.posts[1]);
});

for (const detail of [false, true]) test("PR131 R3 temporary ownership loss before withdrawal replay, detail=" + detail, async t => {
  const s = await recovery(t, [], [lost, denied, () => receipt(4)]);
  if (detail) {
    s.detail = () => ok(workspace(3, AUTHORIZED, { portfolio: portfolioRef() }));
    await openWorkspaceDetail();
    await click("撤回資料授權");
  } else await withdraw();
  s.detail = denied;
  s.visible = s.own = false;
  await click(detail ? "重送原請求" : "確認撤回資料授權");
  assert.doesNotMatch(document.body.textContent, restricted);
  assert.ok(button("重送原請求"));
  await s.remount();
  assert.ok(anyAlertIncludes("尚無法確認撤回結果"));
  s.visible = true;
  s.version = 4;
  s.detail = () => ok(workspace(4, WITHDRAWN));
  await s.remount();
  await openWorkspaceDetail();
  await click("重送原請求");
  assert.match(document.body.textContent, /版本 4 生效/);
  checkPost(s.posts[0], authUrl, 3, { ...withdrawalBody, policy_sha256: (detail ? "a" : "b").repeat(64) });
  assert.deepEqual(s.posts, Array(3).fill(s.posts[0]));
});

test("PR131 R4 receipt after denied detail does not initiate a read until manual recovery", async t => {
  const s = await recovery(t, [lost, denied], [lost, () => receipt(5)]);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.version = 4;
  await click("返回契約清單");
  await withdraw();
  s.version = 5;
  s.own = false;
  await s.remount();
  await openWorkspaceDetail();
  s.detail = denied;
  await click("重送原請求");
  assert.doesNotMatch(document.body.textContent, restricted);
  s.gets.length = 0;
  const retry = [...document.querySelectorAll("button")].find(b => b.ariaLabel?.includes("撤回資料授權"));
  await act(async () => retry.click());
  assert.deepEqual(s.gets, []);
  assert.deepEqual(s.posts, [s.posts[0], s.posts[1], s.posts[0], s.posts[1]]);
  assert.doesNotMatch(document.body.textContent, restricted);
  s.detail = () => ok(workspace(5, WITHDRAWN));
  await click("重讀資料");
  assert.deepEqual(s.gets, [detailUrl]);
  assert.match(document.body.textContent, /尚無有效用途授權/);
});

test("PR131 R5 removed local confirmation does not lock the remaining contract after 412", async t => {
  const s = await recovery(t, [], [lost, conflict, lost]);
  const row = { contract_id: CONTRACT, version: 2, scopes: AUTHORIZED.scopes, authorization_version: 1 };
  s.visible = false;
  // Use a new contract for B so the initial page's trusted floor for A stays at 3.
  const second = "9d4b028d-9869-422c-8268-412424d707ad";
  s.rows = [{ ...row, contract_id: second }, { ...row, version: 3 }];
  await s.remount();
  await withdraw();
  await click("取消");
  await click("撤回這筆授權");
  s.rows = [{ ...s.rows[0], version: 3, authorization_version: 2 }];
  s.gets.length = 0;
  await click("重送原請求");
  assert.deepEqual(s.gets.sort(), [BASE, ownUrl].sort());
  assert.equal(button("撤回這筆授權").disabled, false);
  await withdraw();
  const url = BASE + "/" + second + "/authorization";
  checkPost(s.posts[0], url, 2, withdrawalBody);
  assert.deepEqual(s.posts[1], s.posts[0]);
  checkPost(s.posts[2], url, 3, withdrawalBody);
  assert.notEqual(s.posts[2].key, s.posts[0].key);
});

test("PR131 R1 a pre-denial GET arriving after the new denial cannot restore detail", async t => {
  let release;
  const s = await recovery(t, [lost, denied], []);
  await openWorkspaceDetail();
  await click("送出本人回報");
  const authorized = s.detail;
  s.detail = () => new Promise(resolve => { release = resolve; });
  s.gets.length = 0;
  await click("重讀資料");
  s.detail = denied;
  await click("重送原請求");
  assert.deepEqual(s.gets, [detailUrl]);
  assert.ok(anyAlertIncludes("無法檢視此工作區"));
  s.version = 4;
  await act(async () => release(authorized()));
  assert.doesNotMatch(document.body.textContent, restricted);
  assert.ok(anyAlertIncludes("無法檢視此工作區"));
  assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
  s.detail = authorized;
  await click("重讀資料");
  assert.match(document.body.textContent, /會員持倉來源.*決策 d1/s);
  assert.ok(button("重送原請求"));
});

// Codex #163 fec6f3c after #131 441a8ee. Exercise the real entitlements
// route and session store. Only the HTTP transport is simulated here.
for (const status of [401, 403, 404]) {
  const refuse = () => status === 404 ? denied()
    : failed(status === 401 ? "AUTHENTICATION_REQUIRED" : "COMPANY_CAPABILITY_NOT_APPROVED", status);
  test("PR163 late report refusal keeps original request and hides same-version data " + status, async t => {
    let release;
    const s = await recovery(t, [lost, () => new Promise(resolve => { release = resolve; }), () => receipt(4)], []);
    await openWorkspaceDetail();
    await click("送出本人回報");
    s.version = 4;
    await click("返回契約清單");
    await click("重送原請求");
    await s.remount();
    await openWorkspaceDetail();
    assert.ok(button("送出本人回報").disabled);
    s.gets.length = 0;
    await act(async () => release(refuse()));
    assert.ok(button("重送原請求"));
    assert.doesNotMatch(document.body.textContent, restricted);
    assert.deepEqual(s.gets, []);
    await click("重讀資料");
    assert.ok(button("送出本人回報").disabled);
    await click("重送原請求");
    assert.deepEqual(s.posts, Array(3).fill(s.posts[0]));
    assert.match(document.body.textContent, /版本 4 生效/);
  });

  test("PR163 withdrawal refusal after denied read never preloads detail " + status, async t => {
    const s = await recovery(t, [], [lost, refuse, () => receipt(4)]);
    const active = () => ok(workspace(3, AUTHORIZED, { portfolio: portfolioRef() }));
    s.detail = active;
    await openWorkspaceDetail();
    await click("撤回資料授權");
    s.detail = denied;
    await click("重讀資料");
    s.detail = active;
    s.gets.length = 0;
    await click("重送原請求");
    assert.ok(button("重送原請求"));
    assert.deepEqual(s.gets, []);
    assert.doesNotMatch(document.body.textContent, restricted);
    s.detail = () => ok(workspace(4, WITHDRAWN));
    await click("重讀資料");
    await click("重送原請求");
    assert.deepEqual(s.posts, Array(3).fill(s.posts[0]));
    assert.match(document.body.textContent, /版本 4 生效/);
  });
}

test("PR163 independent withdrawal survives disabled principal and route change", async t => {
  const s = await recovery(t, [], [lost, () => failed("MEMBER_ACTION_FORBIDDEN", 403), () => receipt(4)]);
  await withdraw();
  await click("確認撤回資料授權");
  s.own = false;
  await s.remount();
  assert.ok(anyAlertIncludes("尚無法確認撤回結果"));
  await click("重送原請求");
  assert.deepEqual(s.posts, Array(3).fill(s.posts[0]));
  assert.match(document.body.textContent, /版本 4 生效/);
});

test("PR163 grant refusal cannot revive an earlier withdrawal", async t => {
  const s = await recovery(t, [], [() => receipt(4), lost, () => failed("COMPANY_CAPABILITY_NOT_APPROVED", 403), () => receipt(5)]);
  s.detail = () => ok(workspace(4, WITHDRAWN));
  await withdraw();
  assert.match(document.body.textContent, /已撤回資料授權/);
  s.version = 4;
  await openWorkspaceDetail();
  await click("確認授權用途");
  s.listFailure = true;
  await click("返回契約清單");
  await click("重送原請求");
  assert.match(document.body.textContent, /現況待查/);
  assert.doesNotMatch(document.body.textContent, /已撤回資料授權/);
  await click("重送原請求");
  assert.deepEqual(s.posts.slice(1), Array(3).fill(s.posts[1]));
  assert.match(document.body.textContent, /版本 5 生效/);
  assert.equal(button("重送原請求"), undefined);
});

for (const detail of [false, true]) test("PR163 obsolete active status after verified withdrawal detail=" + detail, async t => {
  const s = await recovery(t, [], [() => receipt(4)]);
  const active = s.detail;
  s.detail = () => ok(workspace(4, WITHDRAWN, { status: "authorization_required" }));
  await withdraw();
  assert.match(document.body.textContent, /已撤回資料授權/);
  s.detail = active;
  s.own = false;
  await s.remount();
  if (detail) await openWorkspaceDetail();
  assert.doesNotMatch(document.body.textContent, /專屬投組可使用|決策 d1/);
  assert.ok(button("重新讀取最新版本"));
  s.version = 4;
  s.status = "authorization_required";
  s.detail = () => ok(workspace(4, WITHDRAWN, { status: s.status }));
  await click("重新讀取最新版本");
  assert.match(document.body.textContent, /待會員確認資料用途/);
  assert.doesNotMatch(document.body.textContent, restricted);
  assert.equal(button("重新讀取最新版本"), undefined);
});

for (const status of [401, 403]) {
  test("PR163 initial refusal is definitive even with an empty response " + status, async t => {
    const s = await recovery(t, [() => new Response(null, { status })], []);
    await openWorkspaceDetail();
    await click("送出本人回報");
    assert.equal(button("重送原請求"), undefined);
    assert.ok(anyAlertIncludes("無法檢視此工作區"));
    assert.doesNotMatch(document.body.textContent, restricted);
    await click("重試");
    assert.equal(button("送出本人回報").disabled, false);
    assert.equal(s.posts.length, 1);
  });

  test("PR163 detail read refusal blocks preloading after withdrawal replay " + status, async t => {
    const s = await recovery(t, [], [lost, () => receipt(4)]);
    s.detail = () => ok(workspace(3));
    await openWorkspaceDetail();
    await click("撤回資料授權");
    s.detail = () => new Response(null, { status });
    await click("重讀資料");
    assert.ok(anyAlertIncludes("無法檢視此工作區"));
    s.gets.length = 0;
    await click("重送原請求");
    assert.deepEqual(s.gets, []);
    assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
    s.detail = () => ok(workspace(4, WITHDRAWN, { status: "authorization_required" }));
    await click("重試");
    assert.match(document.body.textContent, /尚無有效用途授權/);
  });
}

// PR #163, Codex review of fc05749e after fec6f3ce. Exercise the mounted
// entitlements route with only the HTTP boundary under test control.
test("R1 replay requires a detail read after its receipt even at the same floor", async t => {
  const s = await recovery(t, [], [lost, () => receipt(4)]);
  await withdraw();
  s.version = 4;
  s.own = false;
  s.detail = () => ok(workspace(4, WITHDRAWN, { status: "authorization_required" }));
  await openWorkspaceDetail();
  await click("返回契約清單");
  s.gets.length = 0;
  s.detail = () => ok(workspace(5, { ...AUTHORIZED, version: 3 }));
  s.listFailure = true;
  await click("重送原請求");
  assert.match(document.body.textContent, /版本 4 生效.*現況待查/);
  assert.doesNotMatch(document.body.textContent, /已撤回資料授權/);
  assert.ok(!s.gets.includes(detailUrl));
  s.listFailure = false;
  await s.remount();
  assert.match(document.body.textContent, /目前已有新的授權/);
  assert.equal(s.gets.filter(url => url === detailUrl).length, 1);
  assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
});

test("R1 lost list access invalidates verified status without preloading detail", async t => {
  const s = await recovery(t, [], [() => receipt(4)]);
  s.detail = () => ok(workspace(4, WITHDRAWN));
  await withdraw();
  assert.match(document.body.textContent, /已撤回資料授權/);
  s.mainRead = s.ownRead = denied;
  s.gets.length = 0;
  await s.remount();
  assert.match(document.body.textContent, /現況待查/);
  assert.doesNotMatch(document.body.textContent, /已撤回資料授權/);
  assert.ok(!s.gets.includes(detailUrl));
});

test("R2 report replay 401 clears the mounted summary and unsubmitted confirmation", async t => {
  const s = await recovery(t, [lost, () => failed("AUTHENTICATION_REQUIRED", 401), () => receipt(4)], []);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.version = 4;
  await click("返回契約清單");
  await click("撤回這筆授權");
  assert.ok(button("確認撤回資料授權"));
  s.listFailure = true;
  await click("重送原請求");
  assert.doesNotMatch(document.body.textContent, /授權第|撤回這筆授權|確認撤回資料授權|專屬投組可使用/);
  s.listFailure = false;
  await click("重送原請求");
  assert.deepEqual(s.posts, Array(3).fill(s.posts[0]));
  assert.equal(button("撤回這筆授權").disabled, false);
  assert.equal(button("確認撤回資料授權"), undefined);
});

test("R2 workspace 403 alone preserves independent self withdrawal", async t => {
  const s = await recovery(t, [], [() => receipt(4)]);
  s.mainRead = denied;
  await s.remount();
  await withdraw();
  checkPost(s.posts[0], authUrl, 3, withdrawalBody);
  assert.ok(!s.gets.includes(detailUrl));
});

for (const detail of [true, false]) test("R3 lost withdrawal masks input version until newer read detail=" + detail, async t => {
  const s = await recovery(t, [], [lost, () => receipt(4)]);
  if (detail) {
    s.detail = () => ok(workspace(s.version, AUTHORIZED, {
      portfolio: portfolioRef(), decisions: [{ decision_id: "d1" }],
      allowed_actions: ["set_member_portfolio_authorization"],
    }));
    await openWorkspaceDetail();
    assert.match(document.body.textContent, /會員持倉來源/);
    await click("撤回資料授權");
    await click("重讀資料");
  } else {
    await withdraw();
    await s.remount();
  }
  assert.doesNotMatch(document.body.textContent, restricted);
  assert.match(document.body.textContent, /撤回.*待核對/);
  s.version = 4;
  s.own = false;
  s.status = "authorization_required";
  s.detail = () => ok(workspace(4, WITHDRAWN, { status: s.status }));
  if (detail) await click("重讀資料");
  else await s.remount();
  assert.match(document.body.textContent, /待會員確認資料用途/);
  await click("重送原請求");
  assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
});

test("R2 late successful self list cannot revive access after a report 401", async t => {
  let release;
  const s = await recovery(t, [lost, () => failed("AUTHENTICATION_REQUIRED", 401)], []);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.ownRead = () => new Promise(resolve => { release = resolve; });
  await click("返回契約清單");
  await click("重送原請求");
  await act(async () => release(ok({
    items: [{ contract_id: CONTRACT, version: 4, authorization_version: 1, scopes: AUTHORIZED.scopes }],
    next_cursor: null, policy_version: AUTHORIZED.policy_version, policy_sha256: "b".repeat(64),
  })));
  assert.doesNotMatch(document.body.textContent, /授權第|撤回這筆授權|專屬投組可使用/);
  assert.ok(button("重送原請求"));
  assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
});

test("R1 a late pre-receipt read cannot repair a stale post-replay check", async t => {
  let release;
  const s = await recovery(t, [], [lost, () => receipt(4)]);
  await withdraw();
  s.detail = () => new Promise(resolve => { release = resolve; });
  await openWorkspaceDetail();
  await click("返回契約清單");
  s.detail = () => ok(workspace(3));
  await click("重送原請求");
  assert.equal(s.gets.filter(url => url === detailUrl).length, 2);
  await act(async () => release(ok(workspace(4, WITHDRAWN))));
  assert.match(document.body.textContent, /現況待查/);
  assert.doesNotMatch(document.body.textContent, /已撤回資料授權/);
  s.detail = () => ok(workspace(5));
  await openWorkspaceDetail();
  await click("返回契約清單");
  assert.match(document.body.textContent, /目前已有新的授權/);
  assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
});

test("R2 main list 401 revokes both summaries until fresh reads", async t => {
  const s = await recovery(t, [], []);
  s.mainRead = () => new Response(null, { status: 401 });
  await s.remount();
  assert.doesNotMatch(document.body.textContent, /授權第|撤回這筆授權|專屬投組可使用/);
  s.mainRead = undefined;
  await s.remount();
  assert.equal(button("撤回這筆授權").disabled, false);
  assert.deepEqual(s.posts, []);
});

// PR #163, Codex review of 3888809 after fc05749. The self list has
// independent ownership checks, even when company approval is missing.
for (const access of ["disabled", "moved", "unavailable", "company"]) {
  test("R4 report refusal rechecks self access: " + access, async t => {
    const refuse = access === "moved" ? denied : () => failed("COMPANY_CAPABILITY_NOT_APPROVED", 403);
    const s = await recovery(t, [lost, refuse, () => receipt(4)], [() => receipt(5)]);
    await openWorkspaceDetail();
    await click("送出本人回報");
    s.version = 4;
    await click("返回契約清單");
    await click("撤回這筆授權");
    assert.ok(button("確認撤回資料授權"));
    s.gets.length = 0;
    if (access === "moved") s.own = s.visible = false;
    else s.mainRead = refuse;
    if (access === "disabled") s.ownRead = () => failed("MEMBER_ACTION_FORBIDDEN", 403);
    if (access === "unavailable") s.ownRead = () => failed("UNAVAILABLE", 503);
    await click("重送原請求");
    assert.ok(s.gets.includes(ownUrl));
    assert.ok(!s.gets.includes(detailUrl));
    assert.equal(button("確認撤回資料授權"), undefined);
    assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
    if (access === "company") {
      await withdraw();
      checkPost(s.posts[2], authUrl, 4, withdrawalBody);
      assert.ok(!s.gets.includes(detailUrl));
      return;
    }
    assert.doesNotMatch(document.body.textContent, /授權第|撤回這筆授權|專屬投組分析/);
    s.mainRead = s.ownRead = undefined;
    s.own = s.visible = true;
    await click("重送原請求");
    assert.deepEqual(s.posts, Array(3).fill(s.posts[0]));
    assert.equal(button("確認撤回資料授權"), undefined);
    assert.equal(button("撤回這筆授權").disabled, false);
  });
}

test("R4 pre-refusal self read cannot restore a removed authorization", async t => {
  let release;
  const s = await recovery(t, [lost, denied], []);
  await openWorkspaceDetail();
  await click("送出本人回報");
  s.ownRead = () => new Promise(resolve => { release = resolve; });
  await click("返回契約清單");
  s.ownRead = undefined;
  s.own = s.visible = false;
  await click("重送原請求");
  await act(async () => release(ok({ items: [
    { contract_id: CONTRACT, version: 4, authorization_version: 1, scopes: AUTHORIZED.scopes },
  ], next_cursor: null })));
  assert.doesNotMatch(document.body.textContent, /授權第|撤回這筆授權/);
  assert.ok(button("重送原請求"));
});

test("R5 lost reporting revocation keeps analysis and independent withdrawal", async t => {
  const s = await recovery(t, [], [lost, () => receipt(4)]);
  const both = { ...AUTHORIZED, scopes: [...AUTHORIZED.scopes, "member_execution_reporting"] };
  s.rows = [{ contract_id: CONTRACT, version: 3, authorization_version: 1, scopes: both.scopes }];
  s.detail = () => ok(workspace(3, both, {
    portfolio: portfolioRef(), decisions: [{ decision_id: "d1", publication_id: "p1" }],
    allowed_actions: ["set_member_portfolio_authorization", "report_member_portfolio_adoption"],
  }));
  await openWorkspaceDetail();
  const checkbox = () => find('#ux4-12 input[type="checkbox"]');
  assert.equal(checkbox().checked, true);
  await act(async () => checkbox().click());
  await click("確認授權用途");
  checkPost(s.posts[0], authUrl, 3, { ...withdrawalBody, scopes: AUTHORIZED.scopes, policy_sha256: "a".repeat(64) });
  await click("重讀資料");
  assert.match(document.body.textContent, /會員執行回報待核對/);
  assert.equal(checkbox().checked, false);
  assert.ok(button("送出本人回報").disabled);
  assert.match(document.body.textContent, /會員持倉來源/);
  await click("返回契約清單");
  assert.match(document.body.textContent, /專屬投組分析、會員執行回報待核對/);
  assert.equal(button("撤回這筆授權").disabled, false);
  assert.equal(button("確認撤回資料授權"), undefined);
  s.version = 4;
  s.rows = undefined;
  await click("重送原請求");
  assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
  assert.doesNotMatch(document.body.textContent, /會員執行回報待核對/);
});

for (const access of ["owned", "empty", "refused"]) {
  test("R6 stale empty self page can be rechecked after regrant: " + access, async t => {
    const s = await recovery(t, [], [lost, () => receipt(4)]);
    await withdraw();
    s.version = 4;
    s.own = false;
    s.detail = () => ok(workspace(4, WITHDRAWN));
    await openWorkspaceDetail();
    await click("返回契約清單");
    s.listFailure = true;
    await click("重送原請求");
    s.listFailure = false;
    s.detail = () => ok(workspace(5, { ...AUTHORIZED, version: 3 }));
    await s.remount();
    assert.match(document.body.textContent, /目前已有新的授權/);
    assert.doesNotMatch(document.body.textContent, /目前沒有可撤回/);
    assert.equal(button("撤回這筆授權"), undefined);
    s.version = 5;
    if (access === "owned") s.rows = [{ contract_id: CONTRACT, version: 5, authorization_version: 3, scopes: AUTHORIZED.scopes }];
    if (access === "refused") s.ownRead = () => failed("MEMBER_ACTION_FORBIDDEN", 403);
    await click("重新讀取最新版本");
    s.gets.length = 0;
    await click("重新讀取本人授權");
    assert.deepEqual(s.gets, [ownUrl]);
    if (access === "owned") {
      assert.match(document.body.textContent, /授權第 3 版/);
      assert.equal(button("撤回這筆授權").disabled, false);
    } else {
      assert.equal(button("撤回這筆授權"), undefined);
      assert.match(document.body.textContent, access === "empty" ? /清單未列出可撤回/ : /無法讀取授權/);
    }
    assert.deepEqual(s.posts, [s.posts[0], s.posts[0]]);
  });
}

test("the independent owner list submits a deletion request without an active service read", async t => {
  const row = { contract_id: CONTRACT, version: 7, authorization_version: 1, scopes: ["member_portfolio_analysis"] };
  const page = { items: [row], next_cursor: null, policy_version: "synthetic-member-portfolio-v1", policy_sha256: "b".repeat(64) };
  const empty = () => ok({ items: [], next_cursor: null });
  const posts = [];
  await setupScreen(t, {
    showWithdrawal: true, list: [empty, empty],
    withdrawable: [() => ok(page), () => ok({ ...page, items: [{ ...row, version: 8 }] })],
    privacy: options => {
      posts.push(options);
      return ok({ contract_id: CONTRACT, version: 8 });
    },
  });
  await until(() => button("送出歷史資料刪除申請"));
  const input = find("input[name=reason]");
  await act(async () => input.closest("details").querySelector("summary").click());
  input.value = "  契約已終止  ";
  await click("送出歷史資料刪除申請");
  assert.equal(posts.length, 1);
  assert.equal(posts[0].headers["If-Match"], '"7"');
  assert.ok(posts[0].headers["Idempotency-Key"]);
  assert.deepEqual(JSON.parse(posts[0].body), { kind: "delete", reason: "契約已終止" });
});

test("contract review retains the exact resolution, workspace version and key after receipt loss", async t => {
  const posts = [];
  const review = { review_id: "withdrawal-v3", reason: "member_withdrew_consent", recorded_at: "2026-12-27", remaining_scopes: [] };
  await setupScreen(t, {
    detail: [
      () => ok(workspace(5, null, { allowed_actions: ["resolve_member_remaining_review"], remaining_reviews: [review] })),
      () => ok(workspace(6, null, { allowed_actions: [] })),
    ],
    review: options => {
      posts.push(options);
      return posts.length === 1 ? lost() : ok({ contract_id: CONTRACT, version: 6 });
    },
  });
  await openWorkspaceDetail();
  await until(() => button("核定剩餘服務"));
  const input = button("核定剩餘服務").form.querySelector("input");
  await act(async () => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(input, "保留訂閱");
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  });
  await click("核定剩餘服務");
  await until(() => button("重送原請求"));
  await click("重送原請求");
  await until(() => !button("核定剩餘服務"));
  assert.equal(posts.length, 2);
  assert.equal(posts[0].headers["If-Match"], '"5"');
  assert.ok(posts[0].headers["Idempotency-Key"]);
  assert.deepEqual(posts[1].headers, posts[0].headers);
  assert.equal(posts[1].body, posts[0].body);
  assert.deepEqual(JSON.parse(posts[0].body), { review_id: review.review_id, resolution_note: "保留訂閱" });
});
