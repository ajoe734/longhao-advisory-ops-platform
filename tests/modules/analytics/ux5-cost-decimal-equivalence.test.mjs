// The shipped App, authenticated UI-21 and UI-30 forms, with synthetic GET responses only.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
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
const identities = ["finance-operator", "service-supervisor"].map((key, i) => ({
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

// Only facts are synthetic. AnalyticsService computes summary, groups, role filtering,
// records and ledger shares; base payloads are validated against api/openapi.yaml.
const fixtures = JSON.parse(execFileSync("python3", ["-c", `
import json, yaml
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from jsonschema import Draft202012Validator
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.analytics.mock_facts import MockFacts, START, source
from modules.analytics.service import AnalyticsService

class Costs(MockFacts):
    def economy(self, tenant, period):
        d = super().economy(tenant, period)
        return replace(d, costs=tuple(replace(c, amount=Decimal(20), weights=(("guided_member", 1),))
                                      for c in d.costs))

    def metric(self, tenant, identifier, period, principal):
        d = super().metric(tenant, identifier, period, principal)
        if identifier != "service_cost_per_customer":
            return d
        r = next(row for row in d.samples if row.group == "guided_member")
        return replace(d, samples=tuple(replace(r, id=f"sample-{i:02}", denominator=Decimal(1),
            numerator=Decimal(100) / 40,
            evidence=(source("active_service_customer", f"customer-{i:02}", START), r.evidence[2 + i % 5]))
            for i in range(40)))

args = ("2026-12-01", "2027-01-01", "mock_reconciliation", None)
doc = yaml.safe_load(open("api/openapi.yaml"))
def validator(name):
    return Draft202012Validator({"components": doc["components"], "$ref": "#/components/schemas/Analytics" + name})
def checked(name, value):
    validator(name).validate(value)
    return value

out = {}
for actor in ("finance-operator", "service-supervisor"):
    p = PERSONAS_BY_KEY[actor].principal()
    facts = Costs(str(p.tenant_id))
    service = AnalyticsService(facts, facts, clock=lambda: datetime.fromisoformat("${cutoff}"))
    overview = checked("Overview", service.view(p, *args))
    economics = checked("Economics", service.economics(p, *args)) if overview["can_view_economics"] else None
    raw0 = checked("RecordResult", service.records(p, "service_cost_per_customer", *args, None, 0, 20))
    raw1 = checked("RecordResult", service.records(p, "service_cost_per_customer", *args, None, 20, 20))
    all_rows = raw0["records"] + raw1["records"]
    assert len(all_rows) == 40
    meta = {k: raw0[k] for k in ("period", "mode", "metric_version", "metric", "source_version")}
    out[actor] = {"overview": overview, "economics": economics, "pages": [
        checked("RecordResult", dict(meta, records=rows, gaps=[], total=40, next_offset=nxt))
        for rows, nxt in [(all_rows[:20], 20), ([all_rows[0], *all_rows[20:39]], 40), (all_rows[39:], None)]
    ]}
print(json.dumps(out))
`], { maxBuffer: 8 * 1024 * 1024, env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, encoding: "utf8" }));

async function mount(t, route, data, identity) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=" + identity + "#" + route,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const reads = [];
  window.fetch = async (url, init = {}) => {
    const { pathname, searchParams } = new URL(url, window.location.href);
    assert.equal(init.method ?? "GET", "GET");
    if (pathname === "/health/ready") return Response.json({ modules: ["M10", "M14"].map(module_id => ({ module_id, status: "loaded" })) });
    if (pathname.endsWith("/dev-identities")) return Response.json({ items: identities });
    if (pathname.endsWith("/revenue-runs")) return Response.json({ items: [], next_cursor: null });
    const actor = identities.find(i => i.authorization === new Headers(init.headers).get("Authorization"))?.key;
    const params = Object.fromEntries(searchParams);
    if (pathname.startsWith("/api/v1/analytics/")) reads.push({ pathname, actor, ...params });
    if (params.mode === "mock_reconciliation" && actor === identity) {
      if (pathname.endsWith("/metrics")) return Response.json(data.overview);
      assert.equal(params.as_of, data.overview.period.as_of);
      if (pathname.endsWith("/service-economics")) {
        return Response.json(data.economics);
      }
      if (pathname.endsWith("/service_cost_per_customer/records")) {
        const index = Number(params.offset) / 20;
        return Response.json(data.pages[index]);
      }
    }
    if (pathname.endsWith("/metrics")) return Response.json({
      mode: params.mode, metric_version: "ux4-kpi-v2",
      period: { start: params.period_start, end: params.period_end, timezone: "Asia/Taipei", as_of: cutoff },
      can_view_economics: false, metrics: [],
    });
    return new Response(null, { status: 403 });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = name => [...window.document.querySelectorAll(".analytics button")].find(b => b.textContent === name);
  const change = (selector, value) => {
    const select = find(selector);
    select.value = value;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  const open = () => button("查看每戶服務成本來源");
  const conflict = () => button("重新核對成本");
  const rows = () => find(".analytics-drill tbody")?.rows;
  const amount = label => [...(find(".analytics-economics table")?.rows ?? [])].find(r => r.cells[0].textContent === label)?.cells[1].textContent;
  const ready = () => amount("總服務成本") === "100";
  const metricText = () => find(".analytics-table")?.textContent ?? "";
  async function click(name, expectChange = () => true) {
    const before = reads.length;
    const target = button(name);
    assert.ok(target && !target.disabled, name);
    target.click();
    await until(() => reads.length > before && expectChange());
  }
  await until(() => button("套用"));
  change(".analytics select", "mock_reconciliation");
  await delay(0);
  button("套用").click();
  await until(() => open() && (!data.overview.can_view_economics || ready()));
  return { reads, click, button, rows, ready, conflict, amount, open, find, metricText };
}

// DEV-14 overlap: sample-00 appears at offsets 0 and 20. Keep the full
// 40-customer total at 100 even when the replayed observation is free.
function overlap(actor, first, second) {
  const data = structuredClone(fixtures[actor]);
  const [page, replay] = data.pages;
  if (first.numerator?.startsWith("0")) page.records[1].numerator = "5";
  Object.assign(page.records[0], first);
  Object.assign(replay.records[0], second);
  return data;
}

const padded = { numerator: "2.500000", denominator: "1.000000" };
const equivalents = {
  numerator: [{}, { numerator: "2.50" }],
  denominator: [{}, { denominator: "1.000" }],
  both: [{}, padded],
  missingCount: [{ denominator: "" }, { denominator: "", numerator: "2.50" }],
  zero: [{ numerator: "0" }, { numerator: "0.000000" }],
};

const conflicts = {
  numeratorMicro: [{}, { numerator: "2.500001" }],
  denominatorMicro: [{}, { denominator: "1.000001" }],
  nullVsZero: [{ denominator: null }, { denominator: "0" }, 0],
  emptyVsZero: [{ denominator: "" }, { denominator: "0" }],
  sameInvalid: [{ denominator: "1e0" }, { denominator: "1e0" }],
  sameNull: [{ denominator: null }, { denominator: null }, 0],
  negativeZero: [{ numerator: "0" }, { numerator: "-0" }],
  tooLong: [{}, { denominator: "0".repeat(120) + "1" }],
  excessScale: [{}, { denominator: "1.0000000" }],
  whitespace: [{}, { denominator: " 1" }],
  numericType: [{}, { denominator: 1 }],
  numericTypeFirst: [{ denominator: 1 }, {}, 0],
  unsafeInteger: [
    { state: "diagnostic", numerator: "9007199254740992" },
    { state: "diagnostic", numerator: "9007199254740993" },
  ],
};

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const actor of ["finance-operator", "service-supervisor"]) {
    const finance = actor === "finance-operator";
    for (const [variant, pair] of Object.entries(equivalents)) {
      for (const order of ["forward", "swapped"]) {
        test(`${route} ${actor} equivalent ${variant} ${order}`, async t => {
          const data = overlap(actor, ...(order === "forward" ? pair : pair.toReversed()));
          const v = await mount(t, route, data, actor);
          const noFinance = () => assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));

          await v.click("查看每戶服務成本來源", () => v.rows()?.length === 20);
          assert.match(v.rows()[0].textContent, /customer-00/);

          await v.click("下一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")) || v.conflict());
          assert.ok(!v.conflict(), `${route} ${actor} ${variant} raised false conflict at offset 20`);
          assert.equal(v.rows().length, 20);
          assert.match(v.rows()[0].textContent, /customer-00/);
          assert.match(v.rows()[19].textContent, /customer-38/);

          // Revisit offset=0.
          await v.click("上一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-19")) || v.conflict());
          assert.ok(!v.conflict(), `${route} ${actor} ${variant} raised false conflict revisiting offset 0`);
          assert.match(v.rows()[19].textContent, /customer-19/);

          // Advance offset=0 -> 20 -> 40 to accumulate all 40 unique records (= 100 TWD).
          // Double-counting sample-00 would reach 41 rows and trigger conflict.
          await v.click("下一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")) || v.conflict());
          assert.ok(!v.conflict());
          await v.click("下一頁", () => (v.rows()?.length === 1 && v.rows()[0].textContent.includes("customer-39")) || v.conflict());
          assert.ok(!v.conflict(), `${route} ${actor} ${variant} double-counted overlapping row`);
          assert.equal(v.rows().length, 1);
          assert.match(v.rows()[0].textContent, /customer-39/);
          assert.match(v.metricText(), /2\.5 元/);
          if (finance) {
            assert.equal(v.amount("總服務成本"), "100");
            assert.equal(v.amount("服務貢獻"), "5,700");
          } else {
            noFinance();
          }
          assert.deepEqual(
            v.reads.filter(r => r.offset !== undefined).map(r => r.offset),
            ["0", "20", "0", "20", "40"],
          );
        });
      }
    }

    for (const [variant, [first, second, conflictOffset = 20]] of Object.entries(conflicts)) {
      test(`${route} ${actor} conflict, sticky error and safe reread for ${variant}`, async t => {
        const data = overlap(actor, first, second);
        const v = await mount(t, route, data, actor);
        const noFinance = () => assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));

        await v.click("查看每戶服務成本來源", () => v.conflict() || v.rows()?.length === 20);
        if (conflictOffset === 20) {
          assert.ok(!v.conflict(), `${variant} raised a premature conflict`);
          await v.click("下一頁", () => v.conflict() || (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")));
        }
        assert.ok(v.conflict(), `${route} ${actor} ${variant} did not trigger cost conflict at offset ${conflictOffset}`);
        assert.deepEqual(v.reads.filter(r => r.offset !== undefined).map(r => r.offset),
          conflictOffset === 0 ? ["0"] : ["0", "20"]);
        assert.ok(!v.rows() && !v.open());
        assert.match(v.metricText(), /成本來源不一致，待核對/);
        assert.doesNotMatch(v.metricText(), /2\.5 元/);
        if (finance) {
          assert.equal(v.amount("已認列收入"), "5,800");
          assert.equal(v.amount("總服務成本"), "—");
          assert.equal(v.amount("服務貢獻"), "不可計算");
        } else {
          noFinance();
        }

        // Error remains sticky after inspecting data gaps.
        v.button("查資料缺口").click();
        await until(() => v.find('.analytics section[aria-label="資料缺口"]'));
        assert.ok(v.conflict() && !v.open() && !v.rows());

        // Safe reread with consistent equivalent pages restores view.
        Object.assign(data, overlap(actor, {}, {}));
        v.conflict().click();
        await until(() => v.open() && (!finance || v.ready()));
        assert.equal(
          v.reads.filter(r => r.mode === "mock_reconciliation" && r.pathname.endsWith("/metrics")).length,
          2,
        );
        if (finance) {
          assert.equal(
            v.reads.filter(r => r.mode === "mock_reconciliation" && r.pathname.endsWith("/service-economics")).length,
            2,
          );
        } else {
          noFinance();
        }
        await v.click("查看每戶服務成本來源", () => v.rows()?.length === 20);
        await v.click("下一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")) || v.conflict());
        assert.ok(!v.conflict(), `${route} ${actor} ${variant} failed reread with consistent pages`);
        await v.click("下一頁", () => (v.rows()?.length === 1 && v.rows()[0].textContent.includes("customer-39")) || v.conflict());
        assert.ok(!v.conflict(), `${route} ${actor} ${variant} double-counted after reread`);
        assert.ok(!v.conflict());
        assert.match(v.metricText(), /2\.5 元/);
        if (finance) {
          assert.equal(v.amount("服務貢獻"), "5,700");
        }
      });
    }
  }
}
