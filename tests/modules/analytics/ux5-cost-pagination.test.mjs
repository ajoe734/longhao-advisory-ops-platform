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
const identities = ["finance-operator", "delivery-operator", "service-supervisor"].map((key, i) => ({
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
from modules.analytics.service import AnalyticsService, Period, summarize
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
            numerator=Decimal(100)/self.size, detail_roles=None if i < 40 else frozenset({self.hidden_role}),
            evidence=(source("active_service_customer", f"customer-{i:02}", START), r.evidence[2+i%5]))
            for i in range(self.size)))

args = ("2026-12-01", "2027-01-01", "mock_reconciliation", None)
doc = yaml.safe_load(open("api/openapi.yaml"))
def checked(name, value):
    Draft202012Validator({"components":doc["components"], "$ref":"#/components/schemas/Analytics"+name}).validate(value)
    return value
def merge_guided(rows):
    return (replace(rows[0], numerator=rows[0].numerator + rows[1].numerator, denominator=Decimal(2)), *rows[2:])

class SplitCosts(Costs):
    online = Decimal("0.01")
    guided_weight = 1999

    def economy(self, tenant, period):
        d = super().economy(tenant, period)
        return replace(d, costs=tuple(replace(c, weights=(("guided_member",self.guided_weight),("online_model",1)))
            if c.category == "shared_research" else c for c in d.costs))

    def metric(self, tenant, identifier, period, principal):
        d = super().metric(tenant, identifier, period, principal)
        if identifier != "service_cost_per_customer":
            return d
        rows = [replace(r, numerator=Decimal("2.50")) for r in d.samples]
        rows[-2] = replace(rows[-2], numerator=Decimal("5" if self.size == 40 else "2.50") - self.online,
                           denominator=Decimal(2 if self.size == 40 else 1))
        rows[-1] = replace(rows[-1], group="online_model", numerator=self.online)
        if self.variant == "guided_only":
            rows.pop()
        elif self.variant == "hidden_guided":
            rows.append(replace(rows[0], id="hidden-guided", numerator=Decimal(0),
                                detail_roles=frozenset({self.hidden_role})))
        return replace(d, samples=merge_guided(rows) if self.variant == "merged" else tuple(rows))

class ZeroOnlineCosts(SplitCosts):
    online = Decimal(0)
    guided_weight = 19999

class HouseholdCosts(Costs):
    def economy(self, tenant, period):
        d = super().economy(tenant, period)
        return replace(d, costs=tuple(replace(c, amount=Decimal("3.28")) for c in d.costs))

    def metric(self, tenant, identifier, period, principal):
        d = super().metric(tenant, identifier, period, principal)
        if identifier != "service_cost_per_customer":
            return d
        rows = tuple(replace(r, numerator=Decimal("0.41" if i < 40 else "0"))
                                        for i, r in enumerate(d.samples))
        return replace(d, samples=merge_guided(rows) if self.variant == "merged" else rows)

def samples(actor, hidden_role, parent=False, split=None, households=False):
    p = PERSONAS_BY_KEY[actor].principal()
    facts = (HouseholdCosts if households else split or Costs)(str(p.tenant_id))
    service = AnalyticsService(facts, facts, clock=lambda: datetime.fromisoformat("${cutoff}"))
    out = {}
    for size in (40, 41 if split or households else 50):
        facts.size, facts.hidden_role = size, hidden_role
        facts.variant = None
        overview = checked("Overview", service.view(p, *args))
        if split:
            if size == 40:
                out["known40"] = json.loads(json.dumps(overview))
            m = next(m for m in overview["metrics"] if m["id"] == "service_cost_per_customer")
            m["groups"][0]["observations"] = None
            if split is ZeroOnlineCosts:
                m["groups"][1]["observations"] = None
            checked("Overview", overview)
        if households:
            segmented = json.loads(json.dumps(overview))
            next(m for m in segmented["metrics"] if m["id"] == "service_cost_per_customer")["groups"][0]["observations"] = None
            out["segmented" + str(size)] = checked("Overview", segmented)
        if parent:
            # view normally segments this metric. Exercise the complete parent allowed by OpenAPI.
            m = next(m for m in overview["metrics"] if m["id"] == "service_cost_per_customer")
            period = Period.parse(*args[:2], None, service.clock())
            d = facts.metric(str(p.tenant_id), m["id"], period, p)
            m.update(summarize(list(d.samples), d.gaps), groups=[])
            checked("Overview", overview)
        pages = [service.records(p, "service_cost_per_customer", *args, None, offset, 20) for offset in (0,20)]
        out[str(size)] = dict(overview=overview,
            economics=checked("Economics", service.economics(p, *args)) if overview["can_view_economics"] else None,
            pages=[checked("RecordResult", page) for page in pages])
        if size == 40 and (households or split is SplitCosts):
            # Merge two guided rows in the summary only. Amount and households stay constant.
            facts.variant = "merged"
            fewer = service.view(p, *args)
            facts.variant = None
            metric = next(m for m in fewer["metrics"] if m["id"] == "service_cost_per_customer")
            assert metric["observations"] == 39
            metric["groups"][0]["observations"] = None
            out["segmented39"] = checked("Overview", fewer)
            cheaper = json.loads(json.dumps(pages))
            cheaper[1]["records"][-1 if households else -2]["numerator"] = "0.40" if households else "4.98"
            out["centLess"] = [checked("RecordResult", page) for page in cheaper]
        if split is ZeroOnlineCosts:
            if size == 40:
                unknown = json.loads(json.dumps(overview))
                next(m for m in unknown["metrics"] if m["id"] == "service_cost_per_customer")["groups"][1]["denominator"] = None
                out["unknown"] = checked("Overview", unknown)
            continue
        if split:
            # Both variants keep the same authorized rows as the original pages.
            facts.variant = "hidden_guided" if size == 40 else "guided_only"
            alternate = checked("Overview", service.view(p, *args))
            assert pages == [service.records(p, "service_cost_per_customer", *args, None, offset, 20) for offset in (0,20)]
            if size == 40:
                out["known41"] = alternate
            else:
                out["guided"] = dict(out["41"], overview=alternate)
        if households:
            if size == 40:
                short = json.loads(json.dumps(overview))
                summary = next(m for m in short["metrics"] if m["id"] == "service_cost_per_customer")
                summary.update(summarize([replace(d.samples[0], denominator=Decimal(2)), *d.samples[1:]], d.gaps))
                out["short"] = dict(out["40"], overview=checked("Overview", short))
                unknown = json.loads(json.dumps(short))
                next(m for m in unknown["metrics"] if m["id"] == "service_cost_per_customer")["observations"] = None
                out["unknown"] = dict(out["40"], overview=checked("Overview", unknown))
                fewer = json.loads(json.dumps(overview))
                parent_metric = next(m for m in fewer["metrics"] if m["id"] == "service_cost_per_customer")
                merged = replace(d.samples[-2], numerator=Decimal("0.82"), denominator=Decimal(2))
                parent_metric.update(summarize([*d.samples[:-2], merged], d.gaps))
                out["excess"] = dict(out["40"], overview=checked("Overview", fewer))
                diagnostic = json.loads(json.dumps(pages))
                diagnostic[1]["records"][-2].update(numerator="0.82", denominator="2")
                diagnostic[1]["records"][-1].update(state="diagnostic", numerator="999")
                out["diagnostic"] = dict(out["excess"], pages=[checked("RecordResult", page) for page in diagnostic])
                cheaper = json.loads(json.dumps(pages))
                cheaper[1]["records"][-1]["numerator"] = "0.40"
                out["excess cent"] = dict(out["excess"], pages=[checked("RecordResult", page) for page in cheaper])
                missing = json.loads(json.dumps(pages))
                missing[1]["records"][-1]["denominator"] = ""
                out["missing"] = dict(out["40"], pages=[checked("RecordResult", page) for page in missing])
            continue
        if size == 40 and not split:
            over = json.loads(json.dumps(pages))
            for page in over:
                for row in page["records"]:
                    row["numerator"] = "3"
                checked("RecordResult", page)
            out["over"] = dict(out["40"], pages=over)
            short = json.loads(json.dumps(pages))
            short[1]["records"][-1]["numerator"] = "2.49"
            out["short"] = dict(out["40"], pages=[checked("RecordResult", page) for page in short])
            if parent:
                extra = json.loads(json.dumps(pages))
                extra[1]["records"][-1]["numerator"] = "2.51"
                out["extra"] = dict(out["40"], pages=[checked("RecordResult", page) for page in extra])
                unknown = json.loads(json.dumps(overview))
                next(m for m in unknown["metrics"] if m["id"] == "service_cost_per_customer")["observations"] = None
                out["unknown"] = dict(out["short"], overview=checked("Overview", unknown))
    return out
out = samples("finance-operator", "service_supervisor")
out["supervisor"] = samples("service-supervisor", "finance_operator")
out["parent"] = samples("service-supervisor", "finance_operator", parent=True)
out["finance-operator"] = samples("finance-operator", "service_supervisor", split=SplitCosts)
out["service-supervisor"] = samples("service-supervisor", "finance_operator", split=SplitCosts)
extra = json.loads(json.dumps(out["service-supervisor"]["40"]["pages"]))
extra[1]["records"][-2]["numerator"] = "5"
out["extraOnline"] = [checked("RecordResult", page) for page in extra]
out["zero"] = {actor: samples(actor, hidden, split=ZeroOnlineCosts)
               for actor, hidden in [("finance-operator", "service_supervisor"), ("service-supervisor", "finance_operator")]}
out["households"] = {actor: samples(actor, hidden, parent=True, households=True)
                     for actor, hidden in [("finance-operator", "service_supervisor"), ("service-supervisor", "finance_operator")]}
print(json.dumps(out))
`], { maxBuffer: 4 * 1024 * 1024, env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, encoding: "utf8" }));

async function mount(t, route, data, finance, identity = "finance-operator") {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=" + identity + "#" + route, runScripts: "outside-only", pretendToBeVisual: true,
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
  const ready = () => amount("總服務成本") === String(Number(data.economics?.total_cost));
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
  await until(() => open() && (!data.overview.can_view_economics || finance || ready()));
  await click("查看每戶服務成本來源");
  assert.equal(rows().length, 20);
  return { window, reads, change, click, button, rows, ready, conflict, amount, open, find };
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

const costMetric = data => data.overview.metrics.find(m => m.id === "service_cost_per_customer");
for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const late of [false, true]) {
    for (const scenario of ["exact", "subset", "diagnostic", "+0.01", "-0.01", "parent only", "unknown coverage"]) {
      test(`${route} ${scenario}, late finance ${late}`, async t => {
        const data = structuredClone(fixtures[scenario === "subset" ? 50 : 40]);
        const metric = costMetric(data);
        assert.equal(metric.observations, scenario === "subset" ? 50 : 40);
        assert.equal(data.pages[1].total, 40);
        assert.equal(data.pages[1].next_offset, null);
        const row = data.pages[1].records.at(-1);
        if (scenario === "diagnostic") Object.assign(row, { state: "diagnostic", numerator: "999" });
        if (scenario === "+0.01") row.numerator = "2.51";
        if (["-0.01", "parent only", "unknown coverage"].includes(scenario)) row.numerator = "2.49";
        if (["parent only", "unknown coverage"].includes(scenario)) metric.groups[0].observations = null;
        if (scenario === "unknown coverage") metric.observations = null;
        const gate = Promise.withResolvers();
        const v = await mount(t, route, data, late && gate.promise);
        await v.click("下一頁");
        if (late) {
          assert.equal(v.rows().length, 20);
          assert.match(v.rows()[19].textContent, /customer-39/);
          v.button("收合來源紀錄").click();
          await until(() => !v.rows());
          gate.resolve();
          await until(() => v.ready() || v.conflict());
        }
        if (["-0.01", "+0.01", "parent only"].includes(scenario)) {
          assert.ok(v.conflict());
          assert.equal(v.amount("總服務成本"), "—");
          assert.equal(v.amount("已認列收入"), "5,800");
          assert.ok(!v.open());
          Object.assign(data, structuredClone(fixtures[40]));
          v.conflict().click();
          await until(() => v.ready() && v.open());
          for (const path of ["/metrics", "/service-economics"]) {
            assert.equal(v.reads.filter(r => r.mode === "mock_reconciliation" && r.pathname.endsWith(path)).length, 2);
          }
          await v.click("查看每戶服務成本來源");
          await v.click("下一頁");
        } else {
          assert.ok(v.ready() && !v.conflict());
          if (late) await v.click("查看每戶服務成本來源");
          else await v.click("上一頁");
          assert.match(v.rows()[0].textContent, /customer-00/);
          await v.click("下一頁");
        }
        assert.equal(v.rows().length, 20);
        assert.match(v.rows()[19].textContent, /customer-39/);
        assert.equal(v.amount("服務貢獻"), "5,700");
      });
    }
  }

  for (const change of ["same", "amount", "source", "state"]) {
    test(route + " overlapping pages, same ID " + change, async t => {
      const data = structuredClone(fixtures[40]);
      const replay = structuredClone(data.pages[0].records[0]);
      if (change === "amount") replay.numerator = "2.49";
      if (change === "source") replay.sources[0].version += "-changed";
      if (change === "state") replay.state = "diagnostic";
      data.pages[1].records[0] = replay;
      const v = await mount(t, route, data);
      await v.click("下一頁");
      if (change === "same") {
        assert.ok(v.ready() && !v.conflict());
        await v.click("上一頁");
        assert.ok(v.ready() && v.rows());
      } else {
        assert.ok(v.conflict() && !v.rows());
        v.button("查資料缺口").click();
        await until(() => v.find('.analytics section[aria-label="資料缺口"]'));
        assert.ok(v.conflict() && !v.open());
      }
    });
  }

  for (const reset of ["apply", "identity", "snapshot", "version"]) {
    test(route + " new evidence after " + reset, async t => {
      const data = structuredClone(fixtures.over);
      const v = await mount(t, route, data);
      Object.assign(data, structuredClone(fixtures[40]));
      if (reset === "snapshot") {
        for (const response of [data.overview, data.economics, ...data.pages]) {
          response.period.as_of = cutoff.replace("123456", "123457");
        }
      }
      if (reset === "version") {
        costMetric(data).source_version += "-new";
        for (const page of data.pages) page.source_version = costMetric(data).source_version;
      }
      if (reset === "identity") {
        v.change(".identity select", "delivery-operator");
        await until(() => v.reads.some(r => r.actor === "delivery-operator") && !v.rows());
        assert.ok(!v.open() && !v.find(".analytics-economics"));
        assert.ok(v.reads.filter(r => r.actor === "delivery-operator").every(r => r.pathname.endsWith("/metrics")));
        v.change(".identity select", "finance-operator");
        await until(() => v.find(".analytics select")?.value === "module_data" && v.reads.at(-1).actor === "finance-operator");
        v.change(".analytics select", "mock_reconciliation");
        await delay(0);
      }
      v.button("套用").click();
      await until(() => !v.rows() && v.ready() && v.open());
      await v.click("查看每戶服務成本來源");
      await v.click("下一頁");
      assert.ok(v.ready() && !v.conflict());
      assert.equal(v.rows().length, 20);
    });
  }
}

test("comparison isolates identical snapshots across analysis and baseline", async t => {
  const data = structuredClone(fixtures.over);
  const v = await mount(t, "/crm/funnel", data);
  const setter = Object.getOwnPropertyDescriptor(v.window.HTMLInputElement.prototype, "value").set;
  for (const [index, value] of [[2, "2026-12-01"], [3, "2027-01-01"]]) {
    const input = v.window.document.querySelectorAll('.analytics input[type="date"]')[index];
    setter.call(input, value);
    input.dispatchEvent(new v.window.Event("input", { bubbles: true }));
    await delay(0);
  }
  v.button("比較同口徑群組").click();
  const periods = () => [...v.window.document.querySelectorAll(".analytics-periods > div")];
  const sources = () => [...v.find(".analytics-comparison tbody").rows]
    .find(row => row.cells[0].textContent.startsWith("每戶服務成本")).querySelectorAll("button");
  await until(() => v.window.document.querySelectorAll(".analytics-economics table").length === 2);
  sources()[0].click();
  await until(() => periods()[0].querySelector(".analytics-drill tbody"));
  data.pages = structuredClone(fixtures[40].pages);
  sources()[1].click();
  await until(() => periods()[1].querySelector(".analytics-drill tbody"));
  assert.ok(!v.conflict());
  v.button("下一頁").click();
  await until(v.conflict);
  assert.ok(!periods()[0].querySelector(".analytics-drill"));
  assert.equal(periods()[1].querySelector(".analytics-drill tbody").rows.length, 20);
  assert.ok(!periods()[1].textContent.includes("重新核對成本"));
});

test("rejected source version cannot enter evidence, retry keeps the valid first page", async t => {
  const data = structuredClone(fixtures.over);
  const v = await mount(t, "/finance/revenue", data);
  data.pages[1].source_version += "-stale";
  v.button("下一頁").click();
  await until(() => v.find(".analytics-drill [role=alert]")?.textContent.includes("來源版本"));
  assert.ok(!v.conflict() && v.ready());
  data.pages[1] = fixtures[40].pages[1];
  await v.click("重試");
  assert.ok(v.conflict(), "60 + 50 exceeds 100 after retry");
});

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const scenario of ["over", "short", "40", "50", "parent short", "parent extra", "parent 40", "parent 50", "parent unknown"]) {
    test(route + " service supervisor " + scenario, async t => {
      const parent = scenario.startsWith("parent ");
      const cases = parent ? fixtures.parent : fixtures.supervisor;
      const key = scenario.replace(/^parent /, "");
      const data = structuredClone(cases[key]);
      const metric = costMetric(data);
      const summary = parent ? metric : metric.groups.find(g => g.key === "guided_member");
      if (parent) {
        assert.deepEqual(metric.groups, []);
        assert.equal(Number(metric.denominator), key === "50" ? 50 : 40);
        const rows = data.pages.flatMap(page => page.records);
        assert.equal(new Set(rows.map(row => row.id)).size, 40);
        assert.ok(rows.every(row => row.id.trim() && row.state === "observed" &&
          row.group === "guided_member" && Number(row.denominator) === 1));
        assert.equal(rows.reduce((sum, row) => sum + Math.round(Number(row.numerator) * 100), 0),
          { short: 9999, extra: 10001, 40: 10000, 50: 8000, unknown: 9999 }[key]);
      }
      assert.equal(data.overview.can_view_economics, false);
      assert.equal(metric.can_drill, true);
      assert.equal(summary.state, "complete");
      assert.equal(Number(summary.numerator), 100);
      assert.equal(summary.observations, key === "unknown" ? null : key === "50" ? 50 : 40);
      assert.equal(data.pages[1].total, 40);
      assert.equal(data.pages[1].next_offset, null);
      const v = await mount(t, route, data, undefined, "service-supervisor");
      const noFinance = () => assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));
      await v.click("下一頁");
      noFinance();
      assert.deepEqual(v.reads.filter(r => r.offset).map(r => r.offset), ["0", "20"]);
      if (["over", "short", "extra"].includes(key)) {
        assert.ok(v.conflict(), "expected reread, visible rows " + v.rows()?.length);
        assert.ok(!v.rows() && !v.open());
        assert.doesNotMatch(v.find(".analytics table").textContent, /2\.5 元/);
        v.button("查資料缺口").click();
        await until(() => v.find('.analytics section[aria-label="資料缺口"]'));
        assert.ok(v.conflict() && !v.open());
        Object.assign(data, structuredClone(cases[40]));
        v.conflict().click();
        await until(v.open);
        assert.equal(v.reads.filter(r => r.mode === "mock_reconciliation" && r.pathname.endsWith("/metrics")).length, 2);
        await v.click("查看每戶服務成本來源");
        await v.click("下一頁");
      }
      assert.ok(!v.conflict() && v.open());
      assert.equal(v.rows().length, 20);
      assert.match(v.rows()[19].textContent, /customer-39/);
      assert.match(v.find(".analytics table").textContent, key === "50" ? /2 元/ : /2\.5 元/);
      noFinance();
    });
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const actor of ["service-supervisor", "finance-operator"]) {
    const finance = actor === "finance-operator";
    for (const late of finance ? [false, true] : [false]) {
      for (const scenario of ["39+1", "40/41", "absent", "known count", "amount only", "count only",
          "zero online absent", "zero online 39+1", "zero online 40/41", "zero online unknown"]) {
        if (finance && scenario === "count only") continue; // isolate count evidence from ledger comparisons
        test(`${route} segmented coverage ${actor} ${scenario}, late ${late}`, async t => {
          const zero = scenario.startsWith("zero online");
          const split = zero ? fixtures.zero[actor] : fixtures[actor];
          const subset = scenario.endsWith("40/41");
          const data = structuredClone(split[subset ? 41 : 40]);
          const metric = costMetric(data);
          assert.equal(metric.state, "segmented");
          assert.equal(metric.observations, subset ? 41 : 40);
          assert.deepEqual(metric.groups.map(g => [g.key, g.state, g.observations]),
            [["guided_member", "complete", null], ["online_model", "complete", zero ? null : 1]]);
          const unknown = scenario === "zero online unknown";
          const reject = !scenario.endsWith("39+1") && !subset && !unknown;
          if (zero) {
            assert.deepEqual(metric.groups.map(g => [+g.numerator, +g.denominator]), [[100, 40], [0, 1]]);
            if (unknown) data.overview = structuredClone(split.unknown);
          }
          if (reject || unknown) data.pages = structuredClone(split[41].pages);
          if (scenario === "known count") metric.groups[0].observations = 39;
          if (scenario === "amount only") metric.groups[1].observations = null;
          if (scenario === "count only") Object.assign(metric.groups[1], { numerator: "0", value: "0" });
          const records = data.pages.flatMap(page => page.records);
          assert.equal(new Set(records.map(r => r.id)).size, 40);
          assert.ok(records.every(r => r.state === "observed" && r.id.trim()));
          assert.equal(records.filter(r => r.group === "guided_member").length, scenario.endsWith("39+1") ? 39 : 40);
          assert.equal(data.pages[1].total, 40);
          assert.equal(data.pages[1].next_offset, null);
          const gate = Promise.withResolvers();
          const v = await mount(t, route, data, late && gate.promise, actor);
          await v.click("下一頁");
          if (late) {
            assert.equal(v.rows().length, 20);
            v.button("收合來源紀錄").click();
            await until(() => !v.rows());
            gate.resolve();
            await until(() => v.ready() || v.conflict());
          }
          const groupValues = () => {
            const row = [...v.find(".analytics-table tbody").rows].find(r => r.cells[0].textContent.includes(metric.title));
            return [...row.cells[1].querySelectorAll("li > strong")].map(el => el.textContent);
          };
          if (reject) {
            assert.ok(v.conflict(), "visible rows " + v.rows()?.length + ", cost " + v.amount("總服務成本"));
            assert.ok(!v.rows() && !v.open());
            assert.deepEqual(groupValues(), Array(2).fill("成本來源不一致，待核對"));
            if (finance) {
              assert.equal(v.amount("已認列收入"), "5,800");
              assert.equal(v.amount("總服務成本"), "—");
              assert.equal(v.amount("服務貢獻"), "不可計算");
            }
            v.button("查資料缺口").click();
            await until(() => v.find('.analytics section[aria-label="資料缺口"]'));
            assert.ok(v.conflict() && !v.open());
            Object.assign(data, structuredClone(split[40]));
            v.conflict().click();
            await until(() => v.open() && (!finance || v.ready()));
          }
          if (reject || late) {
            await v.click("查看每戶服務成本來源");
            await v.click("下一頁");
          }
          assert.ok(!v.conflict() && v.rows().length === 20);
          if (unknown) assert.equal(groupValues()[0], "2.5 元");
          else assert.deepEqual(groupValues(), zero ? ["2.5 元", "0 元"] : ["2.49975 元", "0.01 元"]);
          assert.equal(v.reads.filter(r => r.mode === "mock_reconciliation" && r.pathname.endsWith("/metrics")).length,
            reject ? 2 : 1);
          if (finance) assert.equal(v.amount("服務貢獻"), "5,700");
          else assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));
        });
      }
    }
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const actor of ["service-supervisor", "finance-operator"]) {
    const finance = actor === "finance-operator";
    for (const late of finance ? [false, true] : [false]) {
      for (const scenario of ["group short", "guided", "parent short", "parent excess", "parent excess cent", "40", "41", "unknown", "missing"]) {
        test(`${route} exact coverage ${actor} ${scenario}, late ${late}`, async t => {
          const grouped = scenario === "group short" || scenario === "guided";
          const cases = grouped ? fixtures[actor] : fixtures.households[actor];
          const valid = cases[grouped ? "guided" : 40];
          const excess = scenario.startsWith("parent excess");
          const reject = excess || scenario.endsWith("short");
          const data = structuredClone(grouped ? valid : cases[scenario.replace("parent ", "")]);
          if (scenario === "group short") data.pages = structuredClone(cases[40].pages);
          const metric = costMetric(data);
          const rows = data.pages.flatMap(p => p.records);
          assert.equal(new Set(rows.map(r => r.id)).size, 40);
          assert.ok(rows.every(r => r.id.trim() && r.state === "observed" && r.group));
          assert.equal(data.pages[1].total, 40);
          assert.equal(data.pages[1].next_offset, null);
          assert.equal(metric.observations, excess ? 39 : scenario === "unknown" ? null : scenario === "41" ? 41 : 40);
          if (grouped) {
            assert.equal(metric.state, "segmented");
            assert.deepEqual(metric.groups.map(g => [g.key, g.state, g.observations, +g.denominator, +g.numerator]),
              [["guided_member", "complete", 40, 40, 99.99]]);
            assert.equal(rows.filter(r => r.group === "guided_member").length, reject ? 39 : 40);
          } else {
            assert.equal(metric.state, "complete");
            assert.deepEqual(metric.groups, []);
            assert.equal(+metric.numerator, 16.4);
            assert.equal(+metric.denominator, excess || ["40", "missing"].includes(scenario) ? 40 : 41);
            assert.ok(rows.every((r, i) => +r.numerator === (scenario.endsWith("cent") && i === 39 ? 0.40 : 0.41)));
            assert.equal(rows.filter(r => +r.denominator === 1).length, scenario === "missing" ? 39 : 40);
          }
          const gate = Promise.withResolvers();
          const v = await mount(t, route, data, late && gate.promise, actor);
          await v.click("下一頁");
          assert.deepEqual(v.reads.filter(r => r.offset).map(r => r.offset), ["0", "20"]);
          if (late) {
            v.button("收合來源紀錄").click();
            await until(() => !v.rows());
            gate.resolve();
            await until(() => v.ready() || v.conflict());
          }
          const table = () => v.find(".analytics-table").textContent;
          if (reject) {
            assert.ok(v.conflict(), "visible rows " + v.rows()?.length + ", cost " + v.amount("總服務成本"));
            assert.ok(!v.rows() && !v.open());
            assert.match(table(), /成本來源不一致，待核對/);
            assert.doesNotMatch(table(), /2\.49975 元|0\.41? 元/);
            if (finance) {
              assert.equal(v.amount("已認列收入"), "5,800");
              assert.equal(v.amount("總服務成本"), "—");
              assert.equal(v.amount("服務貢獻"), "不可計算");
            }
            v.button("查資料缺口").click();
            await until(() => v.find('.analytics section[aria-label="資料缺口"]'));
            assert.ok(v.conflict() && !v.open());
            Object.assign(data, structuredClone(valid));
            v.conflict().click();
            await until(() => v.open() && (!finance || v.ready()));
          }
          if (reject || late) {
            await v.click("查看每戶服務成本來源");
            await v.click("下一頁");
          }
          assert.ok(!v.conflict() && v.rows().length === 20);
          assert.ok(table().includes(grouped ? "2.49975 元" : +costMetric(data).value + " 元"));
          assert.equal(v.reads.filter(r => r.mode === "mock_reconciliation" && r.pathname.endsWith("/metrics")).length,
            reject ? 2 : 1);
          if (finance) assert.equal(v.amount("服務貢獻"), grouped ? "5,700" : "5,783.6");
          else assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));
        });
      }
    }
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const actor of ["service-supervisor", "finance-operator"]) {
    test(route + " parent 39 plus diagnostic " + actor, async t => {
      const data = fixtures.households[actor].diagnostic;
      assert.equal(costMetric(data).observations, 39);
      const v = await mount(t, route, data, undefined, actor);
      await v.click("下一頁");
      assert.ok(!v.conflict() && v.rows().length === 20);
      assert.match(v.find(".analytics-table").textContent, /0\.41 元/);
    });
  }
  test(route + " exact coverage supervisor extra online cent", async t => {
    const data = { ...fixtures.supervisor[40], pages: fixtures.extraOnline };
    const v = await mount(t, route, data, undefined, "service-supervisor");
    await v.click("下一頁");
    assert.ok(v.conflict() && !v.open() && !v.rows());
    assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));
  });

  for (const actor of ["service-supervisor", "finance-operator"]) {
    for (const size of [40, 41]) {
      test(`${route} exact coverage ${actor} known 39+1 of ${size}`, async t => {
        const split = fixtures[actor];
        const data = { ...split[40], overview: split["known" + size] };
        assert.equal(costMetric(data).groups[0].observations, size - 1);
        const v = await mount(t, route, data, undefined, actor);
        await v.click("下一頁");
        assert.ok(!v.conflict() && v.open() && v.rows().length === 20);
        if (actor === "service-supervisor") assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));
      });
    }
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const actor of ["service-supervisor", "finance-operator"]) {
    const finance = actor === "finance-operator";
    for (const split of [false, true]) {
      const cases = split ? fixtures[actor] : fixtures.households[actor];
      const valid = { ...cases[40], overview: split ? cases[40].overview : cases.segmented40 };
      for (const scenario of ["equal", "cent less", "40/40", "40/41", "diagnostic"]) {
        if (split && scenario === "diagnostic") continue;
        const reject = scenario === "equal" || scenario === "cent less";
        for (const late of finance && reject ? [false, true] : [false]) {
          test(`${route} segmented limit ${actor} split ${split} ${scenario}, late ${late}`, async t => {
            const size = scenario === "40/41" ? 41 : scenario === "40/40" ? 40 : 39;
            const data = { ...cases[size === 41 ? 41 : 40] };
            data.overview = size === 39 ? cases.segmented39 : split ? cases[size].overview : cases["segmented" + size];
            if (scenario === "diagnostic") data.pages = cases.diagnostic.pages;
            if (scenario === "cent less") data.pages = cases.centLess;
            const metric = costMetric(data);
            assert.equal(metric.state, "segmented");
            assert.equal(metric.observations, size);
            assert.deepEqual(metric.groups.map(g => [g.key, g.state, g.observations]),
              split ? [["guided_member", "complete", null], ["online_model", "complete", 1]]
                : [["guided_member", "complete", null]]);
            const rows = data.pages.flatMap(p => p.records);
            assert.deepEqual(data.pages.map(p => p.records.length), [20, 20]);
            assert.equal(new Set(rows.map(r => r.id)).size, 40);
            const observed = rows.filter(r => r.state === "observed");
            assert.equal(observed.length, scenario === "diagnostic" ? 39 : 40);
            assert.ok(observed.every(r => r.id.trim() && metric.groups.some(g => g.key === r.group)));
            assert.equal(observed.reduce((sum, r) => sum + Math.round(+r.numerator * 100), 0),
              (split ? 10000 : 1640) - Number(scenario === "cent less" || (split && size === 41)));
            const gate = Promise.withResolvers();
            const v = await mount(t, route, data, late && gate.promise, actor);
            await v.click("下一頁");
            assert.deepEqual(v.reads.filter(r => r.offset).map(r => r.offset), ["0", "20"]);
            if (late) {
              v.button("收合來源紀錄").click();
              await until(() => !v.rows());
              gate.resolve();
              await until(() => v.ready() || v.conflict());
            }
            const table = () => v.find(".analytics-table").textContent;
            if (reject) {
              assert.ok(v.conflict(), "visible rows " + v.rows()?.length + ", cost " + v.amount("總服務成本"));
              assert.ok(!v.rows() && !v.open());
              assert.match(table(), /成本來源不一致，待核對/);
              assert.doesNotMatch(table(), /2\.49975 元|0\.41 元|0\.01 元/);
              if (finance) {
                assert.equal(v.amount("已認列收入"), "5,800");
                assert.equal(v.amount("總服務成本"), "—");
                assert.equal(v.amount("服務貢獻"), "不可計算");
              }
              v.button("查資料缺口").click();
              await until(() => v.find('.analytics section[aria-label="資料缺口"]'));
              assert.ok(v.conflict() && !v.open());
              Object.assign(data, valid);
              v.conflict().click();
              await until(() => v.open() && (!finance || v.ready()));
              await v.click("查看每戶服務成本來源");
              await v.click("下一頁");
            }
            assert.ok(!v.conflict() && v.rows().length === 20);
            assert.ok(table().includes(+costMetric(data).groups[0].value + " 元"));
            assert.equal(v.reads.filter(r => r.mode === "mock_reconciliation" && r.pathname.endsWith("/metrics")).length,
              reject ? 2 : 1);
            if (finance) assert.equal(v.amount("服務貢獻"), split ? "5,700" : "5,783.6");
            else assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));
          });
        }
      }
    }
  }
}
