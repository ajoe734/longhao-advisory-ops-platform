// The shipped App, authenticated UI-21 and UI-30 forms, with synthetic GET responses only.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;

const cutoff = "2026-12-20T03:30:00.123456Z";
const identities = ["finance-operator", "delivery-operator", "sales-supervisor"].map((key, i) => ({
  key, label: key, group: "合成測試", roles: [key.replace("-", "_")], actor_type: "human",
  actor_id: "00000000-0000-4000-8000-00000000000" + i, authorization: "Bearer synthetic-" + key,
}));
async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

const categories = ["shared_research", "ai", "data", "labor", "fulfilment"];
const chains = ["online_model", "standard_advisory", "guided_member"];
const costs = amount => Object.fromEntries(categories.map(key => [key, amount]));

function statement(amount = "10", total = "50") {
  const source = id => ({ id, module: "M14", resource: "合成單據", at: cutoff, link: null, version: "cost-v1" });
  const flows = { recognized: "0", refunded: null, collected: null, prepaid: null,
    commission_paid: null, psp_fee: null, settled: null, receivable: null };
  return {
    state: "complete", policy_state: "TBD", currency: "TWD", close_state: "mock_closed", gaps: [],
    consolidated: flows, cost_totals: costs(amount), total_cost: total, contribution: "-" + total,
    chains: chains.map((id, i) => ({ id, flows, costs: costs(i ? "0" : amount),
      total_cost: i ? "0" : total, contribution: i ? "0" : "-" + total })),
    entries: chains.map(chain => ({ kind: "recognized", chain, currency: "TWD", source: source(chain), amount: "0" })),
    allocations: categories.map(category => ({ currency: "TWD", category, source_cost: "10",
      shares: [{ chain: chains[0], amount: "10", weight: 1 }], source: source(category) })),
  };
}

async function mount(t, data, route = "/crm/funnel") {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=finance-operator#" + route, runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const reads = [];
  window.fetch = async (url, init = {}) => {
    const { pathname, searchParams } = new URL(url, "https://example.invalid");
    assert.equal(init.method ?? "GET", "GET");
    if (pathname === "/health/ready") return Response.json({ modules: ["M10", "M14"].map(module_id => ({ module_id, status: "loaded" })) });
    if (pathname.endsWith("/dev-identities")) return Response.json({ items: identities });
    if (pathname.endsWith("/revenue-runs")) return Response.json({ items: [], next_cursor: null });
    const actor = identities.find(i => i.authorization === new Headers(init.headers).get("Authorization"))?.key;
    const params = Object.fromEntries(searchParams);
    const envelope = { mode: params.mode, metric_version: "ux4-kpi-v2",
      period: { start: params.period_start, end: params.period_end, timezone: "Asia/Taipei", as_of: cutoff } };
    if (pathname.endsWith("/metrics")) return Response.json({ ...envelope, can_view_economics: actor === "finance-operator", metrics: [] });
    if (pathname.endsWith("/service-economics")) {
      reads.push([actor, params.as_of]);
      return Response.json({ ...envelope, ...data });
    }
    return new Response(null, { status: 403 });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const row = label => [...find(".analytics-economics table").rows].find(r => r.cells[0].textContent === label);
  const cells = label => [...row(label).cells].slice(1).map(td => td.textContent);
  const button = name => [...window.document.querySelectorAll(".analytics button")].find(b => b.textContent === name);
  await until(() => find(".analytics-economics table"));
  assert.deepEqual(reads, [["finance-operator", cutoff]]);
  return { window, find, cells, button, reads };
}

function rejected(v) {
  assert.deepEqual(v.cells("總服務成本"), Array(4).fill("—"));
  assert.deepEqual(v.cells("服務貢獻"), Array(4).fill("不可計算"));
  assert.deepEqual(v.cells("已認列收入"), Array(4).fill("0"));
  assert.match(v.find(".analytics-economics p").textContent, /不可計算.*分攤/);
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  test(route + " rejects 999 per category backed by only 10", async t => {
    const data = statement("999", "4995");
    const v = await mount(t, data, route);
    rejected(v);
    v.button("查資料缺口").click();
    const panel = '.analytics section[aria-label="資料缺口"]';
    await until(() => v.find(panel));
    assert.match(v.find(panel).textContent, /服務成本與貢獻.*分攤.*共用研究/);
    v.find(".analytics-economics summary").click();
    assert.match(v.find(".analytics-economics details").textContent, /共用研究 10 TWD.*cost-v1/);
    Object.assign(data, statement());
    v.button("套用").click();
    await until(() => v.find(".analytics-economics table") && v.cells("服務貢獻")[0] === "-50");
    assert.deepEqual(v.cells("總服務成本"), ["50", "50", "0", "0"]);
    assert.equal(v.reads.length, 2);
  });
}
