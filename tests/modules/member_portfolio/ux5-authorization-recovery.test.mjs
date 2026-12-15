// UX5-MEMBER-DEV: WorkspaceDetail and WithdrawalPanel recovery after an "unknown
// result" (lost response). The old judgment cleared the pending command the
// instant "重讀資料" was clicked, before any reread even returned -- losing the
// original request's identifier on a failed reread, or falsely declaring
// recovery while the reread still showed the pre-command version. The fix only
// clears it once a reread proves a strictly newer version, or once the resend
// (safe: same Idempotency-Key as the lost attempt) reaches a definitive result.
//
// From apps/admin: npm install --no-save --no-package-lock jsdom@26.1.0 vite@8.3.8
// node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";
import { JSDOM } from "jsdom";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { build } from "vite";

const ADMIN_ROOT = fileURLToPath(new URL("../../../apps/admin/", import.meta.url));
const CONTRACT = "9d4b028d-9869-422c-8268-412424d707ac";
const BASE = `/api/v1/member-portfolio-workspaces`;

const AUTHORIZED = Object.freeze({
  id: "auth-0001", version: 1, scopes: ["member_portfolio_analysis"],
  profile_version: 1, policy_version: "synthetic-member-portfolio-v1", recorded_at: "2026-12-01T00:00:00Z",
});
const WITHDRAWN = Object.freeze({ ...AUTHORIZED, version: 2, scopes: [] });

function workspace(version, authorization = AUTHORIZED) {
  return {
    contract_id: CONTRACT, customer_id: "c0000000-0000-0000-0000-000000000001", member_portfolio_ref: null,
    version, status: "active", policy_status: "TBD", policy_version: "synthetic-member-portfolio-v1",
    policy_sha256: "a".repeat(64), policy_text: "親帶專屬投組僅使用已授權的會員資料提供建議。",
    authorization, authorization_history: [], portfolio: null, source_history: [],
    entitlement_id: "ent-0001", entitlement_valid_until: "2027-01-01T00:00:00Z",
    decisions: [], adoption_reports: [], allowed_actions: ["set_member_portfolio_authorization"],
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

async function setupScreen(t, { showWithdrawal = false, detail, authorization, withdrawable } = {}) {
  const dom = new JSDOM("<main></main>");
  const { window } = dom;
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });

  const detailQueue = queue(...(detail ?? [() => ok(workspace(5))]));
  const authorizationQueue = queue(...(authorization ?? []));
  const withdrawableQueue = queue(...(withdrawable ?? []));
  const calls = { detail: 0, authorization: 0, withdrawable: 0 };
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
