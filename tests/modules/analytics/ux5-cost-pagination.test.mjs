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
const identities = ["finance-operator", "delivery-operator"].map((key, i) => ({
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

// Only facts are synthetic. The service computes groups, role filtering, pages and ledger shares.
const fixtures = JSON.parse(execFileSync("python3", ["-c", `
import json, yaml
from datetime import datetime
from decimal import Decimal
from dataclasses import replace
from jsonschema import Draft202012Validator
from modules.analytics.mock_facts import MockFacts, START, source
from modules.analytics.service import AnalyticsService
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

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
            numerator=Decimal(100)/size, detail_roles=None if i < 40 else frozenset({"service_supervisor"}),
            evidence=(source("active_service_customer", f"customer-{i:02}", START), r.evidence[2+i%5]))
            for i in range(size)))

p = PERSONAS_BY_KEY["finance-operator"].principal()
facts = Costs(str(p.tenant_id))
service = AnalyticsService(facts, facts, clock=lambda: datetime.fromisoformat("${cutoff}"))
args = ("2026-12-01", "2027-01-01", "mock_reconciliation", None)
doc = yaml.safe_load(open("api/openapi.yaml"))
def checked(name, value):
    Draft202012Validator({"components":doc["components"], "$ref":"#/components/schemas/Analytics"+name}).validate(value)
    return value
out = {}
for size in (40, 50):
    overview = checked("Overview", service.view(p, *args))
    pages = [service.records(p, "service_cost_per_customer", *args, None, offset, 20) for offset in (0,20)]
    out[str(size)] = dict(overview=overview, economics=checked("Economics", service.economics(p, *args)),
                          pages=[checked("RecordResult", page) for page in pages])
    if size == 40:
        over = json.loads(json.dumps(pages))
        for page in over:
            for row in page["records"]:
                row["numerator"] = "3"
            checked("RecordResult", page)
        out["over"] = dict(out["40"], pages=over)
print(json.dumps(out))
`], { env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, encoding: "utf8" }));

async function mount(t, route, data, finance) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=finance-operator#" + route, runScripts: "outside-only", pretendToBeVisual: true,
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
    if (params.mode === "mock_reconciliation" && actor === "finance-operator") {
      if (pathname.endsWith("/metrics")) return Response.json(data.overview);
      assert.equal(params.as_of, data.overview.period.as_of);
      if (pathname.endsWith("/service-economics")) {
        await finance;
        return Response.json(data.economics);
      }
      if (pathname.endsWith("/service_cost_per_customer/records")) return Response.json(data.pages[Number(params.offset) / 20]);
    }
    if (pathname.endsWith("/metrics")) return Response.json({ mode: params.mode, metric_version: "ux4-kpi-v2",
      period: { start: params.period_start, end: params.period_end, timezone: "Asia/Taipei", as_of: cutoff },
      can_view_economics: false, metrics: [] });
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
  async function click(name) {
    const before = reads.length;
    const target = button(name);
    assert.ok(target && !target.disabled, name);
    target.click();
    await until(() => reads.length > before && (rows() || conflict()));
  }
  await until(() => button("套用"));
  change(".analytics select", "mock_reconciliation");
  await delay(0);
  button("套用").click();
  await until(() => open() && (finance || ready()));
  await click("查看每戶服務成本來源");
  assert.equal(rows().length, 20);
  return { reads, change, click, button, rows, ready, conflict, amount, open, find };
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  test(route + " 20 × 3 + 20 × 3 exceeds verified 100", async t => {
    const data = structuredClone(fixtures.over);
    const records = data.pages.flatMap(page => page.records);
    assert.equal(new Set(records.map(row => row.id)).size, 40);
    assert.ok(records.every(row => row.state === "observed" && row.numerator === "3" && row.sources.length));
    const v = await mount(t, route, data);
    await v.click("下一頁");
    assert.deepEqual(v.reads.filter(r => r.offset).map(r => r.offset), ["0", "20"]);
    assert.ok(v.conflict(), "120 > 100, displayed total " + v.amount("總服務成本"));
    assert.equal(v.amount("服務貢獻"), "不可計算");
    assert.ok(!v.rows());
  });
}
