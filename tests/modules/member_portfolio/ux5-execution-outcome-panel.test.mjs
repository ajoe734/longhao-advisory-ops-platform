// Real App, /entitlements and the member workspace. Only HTTP is synthetic.
import assert from "node:assert/strict";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { act, createElement } = require("react");
let out;
test.before(async () => {
  out = await mkdtemp(fileURLToPath(new URL(".ux5-execution-outcome-", admin)));
  await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    build: {
      outDir: out,
      lib: { entry: "src/App.tsx", formats: ["es"], fileName: () => "app.js" },
      rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
    },
  });
});
test.after(async () => { if (out) await rm(out, { recursive: true, force: true }); });

const base = "/api/v1/member-portfolio-workspaces";
const id = n => "30000000-0000-4000-8000-" + String(n).padStart(12, "0");
const contract = id(1);
const other = id(2);
const decisionA = id(21);
const decisionB = id(22);
const when = "2026-12-01T00:00:00Z";
const open = "檢視實績證據";
const close = "收合實績證據";

function workspace(contract_id, { reportingScope = true } = {}) {
  const decision = (n, hasPublication) => ({
    decision_id: id(n), research_kind: "shared", report_version_id: hasPublication ? id(n + 200) : null,
    publication_id: hasPublication ? id(n + 100) : null, decided_at: when,
    adoption_status: "adopted", execution_status: "member_reported",
  });
  const portfolio = {
    member_portfolio_ref: id(4), advisor_id: id(60), profile_version: 1,
    agent_ref: "synthetic-agent", source_snapshot_id: id(61), source_ref: "synthetic-holdings",
    source_kind: "authorized_member_snapshot", source_as_of: when, source_received_at: when,
    source_valid_until: "2027-01-01T00:00:00Z", source_sha256: "2".repeat(64),
    investment_condition_ref: "synthetic-conditions", bound_at: when,
  };
  return {
    contract_id, customer_id: id(3), member_portfolio_ref: portfolio.member_portfolio_ref,
    version: 8, status: "active", policy_status: "TBD", policy_version: "synthetic-v1",
    policy_sha256: "a".repeat(64), policy_text: "合成政策",
    authorization: {
      id: id(6), version: 1,
      scopes: reportingScope ? ["member_portfolio_analysis", "member_execution_reporting"] : ["member_portfolio_analysis"],
      policy_version: "synthetic-v1", profile_version: 1, recorded_at: when,
    },
    authorization_history: [], portfolio, source_history: [portfolio],
    entitlement_id: id(7), entitlement_valid_until: "2027-01-01T00:00:00Z",
    decisions: [decision(21, true), decision(22, false)],
    adoption_reports: [],
    allowed_actions: ["report_member_portfolio_adoption"],
  };
}

function outcome(extra = {}) {
  return {
    decision_id: decisionA, purpose: "service", unavailable: null,
    adoption_status: "adopted", execution_status: "member_reported",
    report_id: id(70), reported_at: when, reported_execution_at: when,
    verified_execution: true, source_kind: "verified_member_statement",
    observed_at: when, period_start: when, period_end: "2026-12-10T00:00:00Z",
    currency: "TWD", method: "period_value_before_costs_v1", gaps: [],
    net_profit_minor: 70000, change_minor: null, version: 1, previous_version: null,
    correction_reason: null, evidence_ref: "f".repeat(64),
    ...extra,
  };
}

const screen = () => document.querySelector("#ux4-12");
const card = index => screen().querySelectorAll(".member-decision")[index];
const button = (label, within = screen()) => [...within.querySelectorAll("button")].find(el => el.textContent === label);
async function flush() {
  for (let i = 0; i < 2; i++) await act(async () => { await new Promise(resolve => setImmediate(resolve)); });
}
async function click(label, within = screen()) {
  const target = button(label, within);
  assert.ok(target && !target.disabled, "Missing enabled " + label + " in " + within.textContent);
  await act(async () => target.click());
  await flush();
}

async function mount(t, respond, { key = "reader", reportingScope = true } = {}) {
  const { window } = new JSDOM("<main></main>", { url: "https://example.invalid/admin/?as=" + key + "#/entitlements" });
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  const { createRoot } = require("react-dom/client");
  const root = createRoot(document.querySelector("main"));
  const originalFetch = globalThis.fetch;
  const reads = [];
  const unexpected = [];
  const identities = [
    { key: "reader", roles: ["member_portfolio_supervisor", "analyst"] },
    { key: "supervisor", roles: ["member_portfolio_supervisor"] },
    { key: "member", roles: ["member"] },
  ].map(person => ({ ...person, label: person.key, authorization: "synthetic-" + person.key }));
  t.after(() => {
    act(() => root.unmount());
    window.close();
    globalThis.fetch = originalFetch;
    assert.deepEqual(unexpected, [], "No commands or unexpected requests");
  });
  globalThis.fetch = async (url, init = {}) => {
    if ((init.method ?? "GET") === "GET") {
      if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M02", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
      if (url === "/api/v1/work-items") return Response.json({ items: [] });
      if (url === base + "/withdrawable-authorizations") return Response.json({ items: [], next_cursor: null });
      if (url === base) {
        const items = [contract, other].map(id => workspace(id, { reportingScope }))
          .map(({ contract_id, customer_id, member_portfolio_ref, version, status }) =>
            ({ contract_id, customer_id, member_portfolio_ref, version, status }));
        return Response.json({ items, next_cursor: null });
      }
      for (const id of [contract, other]) {
        if (url === base + "/" + id) return Response.json(workspace(id, { reportingScope }));
      }
      if (url.startsWith(base + "/" + contract + "/decisions/") && url.endsWith("/execution-outcome")) {
        reads.push(url);
        return respond(url);
      }
    }
    unexpected.push([init.method, url]);
    return new Response(null, { status: 500 });
  };
  const { App } = await import(pathToFileURL(join(out, "app.js")).href);
  await act(async () => root.render(createElement(App)));
  await flush();
  assert.ok(screen());
  await click(contract);
  assert.ok(card(0));
  return reads;
}

const outcomePath = (c = contract, decision = decisionA) => `${base}/${c}/decisions/${decision}/execution-outcome`;
const refused = status => Response.json({ code: "DENIED", detail: "private-detail" }, { status });

test("explicit query shows self-report and verified execution as separate, non-recomputed groups", async t => {
  const reads = await mount(t, () => Response.json(outcome()));
  assert.equal(button(open, card(1)), undefined, "No query entry for a decision without a publication");
  assert.deepEqual(reads, []);
  await click(open, card(0));
  assert.deepEqual(reads, [outcomePath()]);
  const text = card(0).textContent;
  assert.match(text, /本人自述/);
  assert.match(text, /可信成交/);
  assert.match(text, /已驗證本人對帳單/);
  assert.match(text, /TWD 700\.00/);
  assert.ok(text.includes("f".repeat(64)), "The content-hash evidence reference is shown as an opaque reference");
});

test("no configured source stays explicitly unknown and never shows a profit figure", async t => {
  await mount(t, () => Response.json(outcome({
    unavailable: "no_provider", verified_execution: null, source_kind: null, observed_at: null,
    period_start: null, period_end: null, currency: null, method: null, gaps: [],
    net_profit_minor: null, change_minor: null, version: null, previous_version: null,
    correction_reason: null, evidence_ref: null,
  })));
  await click(open, card(0));
  const text = card(0).textContent;
  assert.match(text, /實際執行與報酬未知/);
  assert.doesNotMatch(text, /TWD \d/);
  assert.match(text, /已採納/); // the self-report side is untouched by the unavailable source
});

test("incomplete period withholds the profit figure but lists the missing facts", async t => {
  await mount(t, () => Response.json(outcome({
    gaps: ["costs"], net_profit_minor: null, change_minor: null,
  })));
  await click(open, card(0));
  const text = card(0).textContent;
  assert.match(text, /歷史成本或當期費用資料不完整/);
  assert.match(text, /缺資料，不顯示精準總獲利/);
  assert.doesNotMatch(text, /TWD 700\.00/);
});

test("a corrected period without a computed change gets neutral wording, not a same-period claim", async t => {
  // Mirrors execution_view.py's `_correction_kind`: the active fills are
  // unchanged but `period.end` moved, so the backend classifies this as
  // "valuation_adjusted" even though no numeric delta was computed (F5).
  await mount(t, () => Response.json(outcome({
    period_end: "2026-12-11T00:00:00Z", change_minor: null, correction_reason: "valuation_adjusted",
    version: 2, previous_version: 1,
  })));
  await click(open, card(0));
  const text = card(0).textContent;
  assert.match(text, /對帳期間或金額已更正/);
  assert.doesNotMatch(text, /同期間估值已更正/, "must not claim the period is unchanged when it moved");
});

test("a fully cancelled execution keeps the traceable version and evidence but never a profit figure", async t => {
  // Mirrors test_ux5_execution_view.py's final, fully-cancelled revision: the
  // period/method/observed_at facts stay populated, only the money figures
  // and `verified_execution` are withheld (F4).
  await mount(t, () => Response.json(outcome({
    verified_execution: null, gaps: ["execution"], net_profit_minor: null, change_minor: null,
    version: 3, previous_version: 2, correction_reason: "fill_cancelled", evidence_ref: "c".repeat(64),
  })));
  await click(open, card(0));
  const text = card(0).textContent;
  assert.match(text, /目前無有效成交，實際執行與報酬未知/);
  assert.match(text, /已驗證本人對帳單/, "the source kind stays visible even without an active fill");
  assert.ok(text.includes("（前版 2）"), "the previous version is still traceable");
  assert.match(text, /本版已撤銷先前成交/);
  assert.ok(text.includes("c".repeat(64)), "the evidence reference stays traceable");
  assert.doesNotMatch(text, /TWD \d/);
  assert.match(text, /已採納/); // the self-report side is untouched
});

test("a correction surfaces version and change without any client-side recomputation", async t => {
  await mount(t, () => Response.json(outcome({
    version: 3, previous_version: 2, change_minor: -110000, correction_reason: "fill_cancelled",
  })));
  await click(open, card(0));
  const text = card(0).textContent;
  assert.ok(text.includes("（前版 2）"), "The previous version is shown alongside the current one");
  assert.match(text, /本版已撤銷先前成交/);
  assert.match(text, /TWD -1100\.00/);
});

test("requerying after a version change reloads the whole workspace, not just the panel (F3)", async t => {
  // A "重新查詢" click must not just reread this one panel -- the decision's
  // own adoption/execution summary line (rendered from the surrounding
  // workspace snapshot) came from the SAME stale read and would otherwise
  // keep showing the old answer next to a freshly requeried panel. Reloading
  // the whole workspace is what this screen already remounts on a version
  // change, which keeps the summary and the panel pointed at the same
  // decision and version -- it replaces the previous, narrower design where
  // "重新查詢" only reread this single execution-outcome endpoint.
  const reads = await mount(t, () => refused(409));
  await click(open, card(0));
  assert.match(card(0).textContent, /已採納・會員已回報執行/);
  assert.match(card(0).textContent, /工作區於查詢期間已變更，請重新查詢/);

  const beforeRequery = globalThis.fetch;
  globalThis.fetch = async (url, init = {}) => {
    if ((init.method ?? "GET") === "GET" && url === base + "/" + contract) {
      const fresh = workspace(contract);
      return Response.json({
        ...fresh, version: 9,
        decisions: fresh.decisions.map((row, i) => i === 0 ? { ...row, adoption_status: "not_adopted", execution_status: "unknown" } : row),
      });
    }
    return beforeRequery(url, init);
  };
  await click("重新查詢", card(0));
  assert.ok(card(0), "The decision card is still present after the workspace reload");
  assert.doesNotMatch(card(0).textContent, /已採納・會員已回報執行/, "the stale summary is gone, not shown next to the fresh panel");
  assert.match(card(0).textContent, /未採納・執行狀態未知/);
  assert.ok(button(open, card(0)), "the panel is reset, not left showing the old 'changed' message");
  assert.deepEqual(reads, [outcomePath()], "requerying reloads the workspace, it does not reread this endpoint directly");
});

test("a successful read whose self-report disagrees with the workspace summary is treated as stale (F3)", async t => {
  // No 409 here at all -- the GET succeeds, but it answers with self-report
  // fields that disagree with the decision summary rendered from the same
  // workspace snapshot (e.g. the member reported after this snapshot was
  // fetched). Showing that fresh-but-mismatched body next to the old summary
  // would be exactly the "new and old report side by side" bug; it must be
  // treated the same as a 409 instead.
  const reads = await mount(t, () => Response.json(outcome({
    adoption_status: "not_adopted", execution_status: "unknown",
  })));
  await click(open, card(0));
  assert.match(card(0).textContent, /已採納・會員已回報執行/, "the summary line is untouched until a reload");
  assert.match(card(0).textContent, /工作區於查詢期間已變更，請重新查詢/, "a mismatched self-report is surfaced as stale, not as fresh data");
  assert.equal(card(0).querySelector('[aria-label="本人自述"]'), null, "the mismatched response body itself is never rendered");
  assert.deepEqual(reads, [outcomePath()]);
});

test("closing and reopening after a staleness signal keeps the warning without a second read (F3)", async t => {
  // Collapsing the panel must not let a reopen -- of the same decision or any
  // other -- quietly retry the read and risk showing fresh panel data next to
  // a summary already known to disagree with it. Only a full workspace
  // reload (covered above) may clear this, not close/reopen.
  const reads = await mount(t, () => refused(409));
  await click(open, card(0));
  assert.match(card(0).textContent, /工作區於查詢期間已變更，請重新查詢/);
  assert.deepEqual(reads, [outcomePath()]);
  await click(close, card(0));
  assert.equal(button(open, card(0)).textContent, open);
  await click(open, card(0));
  assert.match(card(0).textContent, /工作區於查詢期間已變更，請重新查詢/, "the known-stale state survives collapsing the panel");
  assert.deepEqual(reads, [outcomePath()], "reopening a known-stale workspace must not issue a second read");
});

test("G17/G19: corrected period shows original figure alongside model and pool references separately", async t => {
  await mount(t, () => Response.json(outcome({
    net_profit_minor: -600, change_minor: null, version: 2, previous_version: 1,
    correction_reason: "valuation_adjusted",
    period_end: "2026-12-12T00:00:00Z",
    member_return_bps: -600, return_method_status: "TBD",
    original_version: 1, original_net_profit_minor: 700,
    original_period_start: when, original_period_end: "2026-12-10T00:00:00Z",
    model_reference: {
      kind: "model", reference_id: "MODEL-SYN-01", label: "模型參考組合",
      period_start: when, period_end: "2026-12-12T00:00:00Z", return_bps: 320, policy_status: "TBD",
    },
    pool_reference: {
      kind: "pool", reference_id: "POOL-SYN-01", label: "投資公司 pool 參考",
      period_start: when, period_end: "2026-12-12T00:00:00Z", return_bps: 410, policy_status: "TBD",
    },
  })));
  await click(open, card(0));
  const text = card(0).textContent;
  assert.match(text, /TWD -6\.00/);
  assert.match(text, /原版與更正版對照/);
  assert.match(text, /TWD 7\.00/);
  assert.match(text, /模型與投資公司 pool 參照/);
  assert.match(text, /MODEL-SYN-01/);
  assert.match(text, /POOL-SYN-01/);
  assert.match(text, /僅供分欄參考，不取代本人實績/);
});

test("S09.1/S09.2/S10.2: drawer, pending unknown mapping, fresh-source notice, and delivered-unread render with tokens", async t => {
  const { window } = new JSDOM("<main></main>", { url: "https://example.invalid/admin/?as=supervisor#/entitlements" });
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  Object.defineProperty(window, "innerWidth", { value: 1440, configurable: true });
  Object.defineProperty(window, "innerHeight", { value: 900, configurable: true });
  const { createRoot } = require("react-dom/client");
  const root = createRoot(document.querySelector("main"));
  const originalFetch = globalThis.fetch;
  const identities = [
    { key: "supervisor", roles: ["member_portfolio_supervisor"] },
  ].map(person => ({ ...person, label: person.key, authorization: "synthetic-" + person.key }));
  const ws = {
    ...workspace(contract),
    status: "mapping_pending",
    portfolio: null,
    source_history: [],
    allowed_actions: ["bind_member_portfolio_source", "reconcile_member_external_reference"],
    reference_requests: [{
      id: id(88), status: "pending_unknown", requested_at: when, resolved_at: null,
    }],
    decisions: [{
      decision_id: decisionA, research_kind: "supplemental", report_version_id: id(221),
      publication_id: id(121), decided_at: when, adoption_status: "unknown", execution_status: "unknown",
      delivery_id: id(301), delivery_state: "delivered", accepted_at: when, delivered_at: when, read_at: null,
    }],
  };
  t.after(() => {
    act(() => root.unmount());
    window.close();
    globalThis.fetch = originalFetch;
  });
  globalThis.fetch = async (url, init = {}) => {
    if ((init.method ?? "GET") === "GET") {
      if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M02", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
      if (url === "/api/v1/work-items") return Response.json({ items: [] });
      if (url === base) return Response.json({ items: [{ contract_id: contract, customer_id: ws.customer_id, member_portfolio_ref: null, version: ws.version, status: ws.status }], next_cursor: null });
      if (url === base + "/" + contract) return Response.json(ws);
    }
    return new Response(null, { status: 404 });
  };
  const { App } = await import(pathToFileURL(join(out, "app.js")).href);
  await act(async () => root.render(createElement(App)));
  await flush();
  await click(contract);
  assert.match(screen().textContent, /映射待查/);
  assert.match(screen().textContent, /送達未讀（非失敗）/);
  await click("檢視啟用條件");
  assert.ok(screen().querySelector('[aria-label="S09.2 專屬服務啟用與授權變更抽屜"]'));
  assert.match(screen().textContent, /建立結果未知/);
  assert.equal(button("確認資料並申請參照"), undefined, "Duplicate create is hidden while pending_unknown");
  assert.ok(button("查原建立結果"), "Original request lookup must be available");
  await click("關閉");
  assert.equal(screen().querySelector('[aria-label="S09.2 專屬服務啟用與授權變更抽屜"]'), null);
});

test("DEV-13: source_conflict, reference_confirmed, data-update, discrepancy, commercial opt-in and styles.css tokens", async t => {
  const css = await readFile(new URL("../../../apps/admin/src/features/member_portfolio/styles.css", import.meta.url), "utf8");
  // Every color value must come from a var(--token, ...) expression (no standalone hardcoded hex).
  const stripped = css.replace(/var\([^)]*\)/g, "");
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(stripped), false, "styles.css contains hardcoded hex color outside var(--token)");
  assert.match(css, /--text-primary/);
  assert.match(css, /--warning-bg/);
  assert.match(css, /--danger-bg/);
  assert.match(css, /--success-bg/);
  assert.match(css, /--focus/);

  const { window } = new JSDOM("<main></main>", { url: "https://example.invalid/admin/?as=member#/entitlements" });
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  Object.defineProperty(window, "innerWidth", { value: 1440, configurable: true });
  Object.defineProperty(window, "innerHeight", { value: 900, configurable: true });
  const { createRoot } = require("react-dom/client");
  const root = createRoot(document.querySelector("main"));
  const originalFetch = globalThis.fetch;
  const identities = [
    { key: "member", roles: ["member"] },
    { key: "advisor", roles: ["member_portfolio_advisor"] },
  ].map(person => ({ ...person, label: person.key, authorization: "synthetic-" + person.key }));
  let currentKey = "member";
  const memberWs = {
    ...workspace(contract),
    status: "reference_confirmed",
    allowed_actions: ["set_member_portfolio_authorization"],
    source_conflict: {
      source_as_of: when,
      source_snapshot_ids: [id(91), id(92)],
      resolved_at: null,
    },
  };
  const advisorWs = {
    ...workspace(contract),
    status: "source_conflict",
    allowed_actions: ["request_member_data_update", "report_member_execution_discrepancy"],
    source_conflict: memberWs.source_conflict,
  };
  t.after(() => {
    act(() => root.unmount());
    window.close();
    globalThis.fetch = originalFetch;
  });
  globalThis.fetch = async (url, init = {}) => {
    if ((init.method ?? "GET") === "GET") {
      if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M02", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
      if (url === "/api/v1/work-items") return Response.json({ items: [] });
      if (url === base + "/withdrawable-authorizations") return Response.json({ items: [], next_cursor: null });
      const activeWs = currentKey === "member" ? memberWs : advisorWs;
      if (url === base) return Response.json({ items: [{ contract_id: contract, customer_id: activeWs.customer_id, member_portfolio_ref: null, version: activeWs.version, status: activeWs.status }], next_cursor: null });
      if (url === base + "/" + contract) return Response.json(activeWs);
    }
    return new Response(null, { status: 404 });
  };
  const { App } = await import(pathToFileURL(join(out, "app.js")).href);
  await act(async () => root.render(createElement(App)));
  await flush();
  await click(contract);
  assert.match(screen().textContent, /外部參照已確認，待關聯來源並啟用/);
  assert.match(screen().textContent, /來源矛盾，新建議已暫停/);
  assert.match(screen().textContent, /另行同意內部商業分析用途（未核定政策 TBD，可不勾選）/);

  // Switch to advisor to verify data-update request and discrepancy forms.
  currentKey = "advisor";
  const select = document.querySelector(".identity select");
  await act(async () => {
    select.value = "advisor";
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
  await flush();
  await click(contract);
  assert.match(screen().textContent, /請求資料更新原因/);
  assert.ok(button("請求資料更新"));
  assert.ok(button("提出資料差異"));
});

for (const status of [403, 404]) {
  test(status + " denies the query and keeps the self-report untouched", async t => {
    await mount(t, () => refused(status));
    await click(open, card(0));
    assert.ok(card(0).querySelector('[data-state="denied"][role="alert"]'));
    assert.match(card(0).textContent, /已採納/);
  });
}

test("without the member_execution_reporting scope there is no query entry at all", async t => {
  const reads = await mount(t, () => Response.json(outcome()), { reportingScope: false });
  assert.equal(button(open, card(0)), undefined);
  assert.equal(button(open, card(1)), undefined);
  assert.deepEqual(reads, []);
});

for (const action of ["close and reopen", "switch contract", "switch identity"]) {
  test("late response for the same decision cannot land after " + action, async t => {
    const pending = Promise.withResolvers();
    const responses = [() => pending.promise, () => Response.json(outcome({ correction_reason: "other" }))];
    const reads = await mount(t, () => responses.shift()());
    await click(open, card(0));
    assert.ok(card(0).querySelector('[aria-busy="true"]'));
    if (action === "switch contract") {
      await click("返回契約清單");
      await click(other);
    }
    if (action === "switch identity") {
      const select = document.querySelector(".identity select");
      await act(async () => {
        select.value = "supervisor";
        select.dispatchEvent(new window.Event("change", { bubbles: true }));
      });
      await flush();
      await click(contract);
    }
    if (action === "close and reopen") {
      // Closing alone already aborts the in-flight read (the `switch *` paths
      // both tear down the old AbortController by remounting instead), so
      // merely closing without actually reopening never exercises a second,
      // live read racing the first one's late resolution. Press "open" again
      // so a fresh read genuinely settles before the stale first one does.
      await click(close, card(0));
      await click(open, card(0));
      assert.match(card(0).textContent, /本版內容已更正/, "the reopened read settles with its own, independent result");
    }
    const before = screen().textContent;
    await act(async () => pending.resolve(Response.json(outcome({ correction_reason: "fill_cancelled" }))));
    await flush();
    assert.equal(screen().textContent, before, "The late, now-stale response must never surface under the new context");
    assert.deepEqual(reads, action === "close and reopen" ? [outcomePath(), outcomePath()] : [outcomePath()]);
  });
}
