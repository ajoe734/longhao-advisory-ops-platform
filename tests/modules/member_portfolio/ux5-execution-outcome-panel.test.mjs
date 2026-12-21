// Real App, /entitlements and the member workspace. Only HTTP is synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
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
  assert.match(text, /缺歷史成本/);
  assert.match(text, /缺資料，不顯示精準總獲利/);
  assert.doesNotMatch(text, /TWD 700\.00/);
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

test("a version change mid-read is rejected as stale, with an explicit requery action", async t => {
  const responses = [() => refused(409), () => Response.json(outcome())];
  const reads = await mount(t, () => responses.shift()());
  await click(open, card(0));
  assert.match(card(0).textContent, /工作區於查詢期間已變更，請重新查詢/);
  await click("重新查詢", card(0));
  assert.match(card(0).textContent, /已驗證本人對帳單/);
  assert.deepEqual(reads, [outcomePath(), outcomePath()]);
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
    const responses = [() => pending.promise, () => refused(403)];
    const reads = await mount(t, () => responses.shift()());
    await click(open, card(0));
    assert.ok(card(0).querySelector('[aria-busy="true"]'));
    if (action === "close and reopen") await click(close, card(0));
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
    const before = screen().textContent;
    await act(async () => pending.resolve(Response.json(outcome())));
    await flush();
    assert.equal(screen().textContent, before, "The late, now-stale response must never surface under the new context");
    assert.deepEqual(reads, [outcomePath()]);
  });
}
