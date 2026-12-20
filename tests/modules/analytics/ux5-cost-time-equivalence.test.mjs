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

// Only facts are synthetic. AnalyticsService computes summary, groups, role filtering,
// records and ledger shares; every payload is validated against api/openapi.yaml.
const fixtures = JSON.parse(execFileSync("python3", ["-c", `
import copy, json, yaml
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

def make_pages(envelope_meta, all_rows, p0_mut, p1_mut, p0_extra=None, invalid_offsets=()):
    rows0 = copy.deepcopy(all_rows[0:20])
    p0_mut(rows0[0])
    if p0_extra:
        p0_extra(rows0)
    replay = copy.deepcopy(all_rows[0])
    p1_mut(replay)
    rows1 = [replay, *copy.deepcopy(all_rows[20:39])]
    rows2 = [copy.deepcopy(all_rows[39])]
    pages = []
    rec_validator = validator("RecordResult")
    for offset, rows, nxt in [(0, rows0, 20), (20, rows1, 40), (40, rows2, None)]:
        page = {
            **copy.deepcopy(envelope_meta),
            "records": rows,
            "gaps": [],
            "total": 40,
            "next_offset": nxt,
        }
        if offset in invalid_offsets:
            errors = [e.message for e in rec_validator.iter_errors(page)]
            assert errors and all("does not match" in msg for msg in errors), errors
            pages.append(page)
        else:
            pages.append(checked("RecordResult", page))
    return pages

def set_times(record_at=None, source0_at=None, source1_at=None, numerator=None, version_suffix=None):
    def mutate(row):
        if record_at is not None:
            row["at"] = record_at
        if source0_at is not None:
            row["sources"][0]["at"] = source0_at
        if source1_at is not None:
            row["sources"][1]["at"] = source1_at
        if numerator is not None:
            row["numerator"] = numerator
        if version_suffix is not None:
            row["sources"][0]["version"] += version_suffix
    return mutate

REC_SHORT = "2026-12-02T01:00:00.1234Z"
REC_PADDED = "2026-12-02T01:00:00.123400Z"
REC_ONE_US = "2026-12-02T01:00:00.123401Z"
REC_OFFSET = "2026-12-02T09:00:00.123400+08:00"
SRC_PLAIN = "2026-12-02T01:00:00Z"
SRC_PADDED = "2026-12-02T01:00:00.000000Z"
SRC_ONE_US = "2026-12-02T01:00:00.000001Z"
SRC_OFFSET = "2026-12-02T09:00:00+08:00"
BND_PLAIN = "2026-11-30T16:00:00Z"
BND_PADDED = "2026-11-30T16:00:00.000000Z"
BEFORE_PERIOD = "2026-11-30T15:59:59.999999Z"
AFTER_CUTOFF = "2026-12-20T03:30:00.123457Z"

out = {"actors": {}, "openApiRejections": {}}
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
    variants = {
        "recordOnlyForward": make_pages(meta, all_rows,
            set_times(record_at=REC_SHORT), set_times(record_at=REC_PADDED)),
        "recordOnlySwapped": make_pages(meta, all_rows,
            set_times(record_at=REC_PADDED), set_times(record_at=REC_SHORT)),
        "sourceOnlyForward": make_pages(meta, all_rows,
            set_times(source0_at=SRC_PLAIN), set_times(source0_at=SRC_PADDED)),
        "sourceOnlySwapped": make_pages(meta, all_rows,
            set_times(source0_at=SRC_PADDED), set_times(source0_at=SRC_PLAIN)),
        "bothForward": make_pages(meta, all_rows,
            set_times(record_at=REC_SHORT, source0_at=SRC_PLAIN, source1_at=SRC_PLAIN),
            set_times(record_at=REC_PADDED, source0_at=SRC_PADDED, source1_at=SRC_PADDED)),
        "bothSwapped": make_pages(meta, all_rows,
            set_times(record_at=REC_PADDED, source0_at=SRC_PADDED, source1_at=SRC_PADDED),
            set_times(record_at=REC_SHORT, source0_at=SRC_PLAIN, source1_at=SRC_PLAIN)),
        "recordOneMicro": make_pages(meta, all_rows,
            set_times(record_at=REC_PADDED), set_times(record_at=REC_ONE_US)),
        "sourceOneMicro": make_pages(meta, all_rows,
            set_times(source0_at=SRC_PLAIN), set_times(source0_at=SRC_ONE_US)),
        "amountChanged": make_pages(meta, all_rows,
            set_times(record_at=REC_SHORT, source0_at=SRC_PLAIN, source1_at=SRC_PLAIN),
            set_times(record_at=REC_PADDED, source0_at=SRC_PADDED, source1_at=SRC_PADDED, numerator="2.49")),
        "sourceVersionChanged": make_pages(meta, all_rows,
            set_times(record_at=REC_SHORT, source0_at=SRC_PLAIN, source1_at=SRC_PLAIN),
            set_times(record_at=REC_PADDED, source0_at=SRC_PADDED, source1_at=SRC_PADDED, version_suffix="-changed")),
        "recordOffsetForward": make_pages(meta, all_rows,
            set_times(record_at=REC_SHORT), set_times(record_at=REC_OFFSET), invalid_offsets=(20,)),
        "recordOffsetSwapped": make_pages(meta, all_rows,
            set_times(record_at=REC_OFFSET), set_times(record_at=REC_SHORT), invalid_offsets=(0,)),
        "sourceOffsetForward": make_pages(meta, all_rows,
            set_times(source0_at=SRC_PLAIN), set_times(source0_at=SRC_OFFSET), invalid_offsets=(20,)),
        "sourceOffsetSwapped": make_pages(meta, all_rows,
            set_times(source0_at=SRC_OFFSET), set_times(source0_at=SRC_PLAIN), invalid_offsets=(0,)),
        "bothOffsetSame": make_pages(meta, all_rows,
            set_times(record_at=REC_OFFSET, source0_at=SRC_OFFSET),
            set_times(record_at=REC_OFFSET, source0_at=SRC_OFFSET), invalid_offsets=(0, 20)),
        "boundaryEquivalent": make_pages(meta, all_rows,
            set_times(record_at=BND_PLAIN, source0_at=SRC_PLAIN),
            set_times(record_at=BND_PADDED, source0_at=SRC_PADDED)),
        "outsidePeriod": make_pages(meta, all_rows,
            set_times(record_at=BEFORE_PERIOD), set_times(record_at=BND_PADDED)),
        "recordAfterCutoff": make_pages(meta, all_rows,
            set_times(record_at=AFTER_CUTOFF), set_times(record_at=REC_PADDED)),
        "sourceAfterCutoff": make_pages(meta, all_rows,
            set_times(source0_at=AFTER_CUTOFF), set_times(source0_at=SRC_PADDED)),
    }
    out["actors"][actor] = {"overview": overview, "economics": economics, "variants": variants}

rec_sample = copy.deepcopy(out["actors"]["finance-operator"]["variants"]["bothForward"][0])
rec_bad = copy.deepcopy(rec_sample)
rec_bad["records"][0]["at"] = "2026-12-02T09:00:00.123400+08:00"
src_bad = copy.deepcopy(rec_sample)
src_bad["records"][0]["sources"][0]["at"] = "2026-12-02T09:00:00+08:00"
rec_validator = validator("RecordResult")
out["openApiRejections"] = {
    "recordOffset": [e.message for e in rec_validator.iter_errors(rec_bad)],
    "sourceOffset": [e.message for e in rec_validator.iter_errors(src_bad)],
}
print(json.dumps(out))
`], { maxBuffer: 8 * 1024 * 1024, env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, encoding: "utf8" }));

const taipeiFormatter = new Intl.DateTimeFormat("zh-TW", {
  timeZone: "Asia/Taipei", dateStyle: "short", timeStyle: "medium",
});

function buildData(actor, variant) {
  const base = fixtures.actors[actor];
  return {
    overview: structuredClone(base.overview),
    economics: structuredClone(base.economics),
    pages: structuredClone(base.variants[variant]),
  };
}

async function mount(t, route, data, finance, identity = "finance-operator") {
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
        await finance;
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
  const ready = () => amount("總服務成本") === String(Number(data.economics?.total_cost));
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
  await until(() => open() && (!data.overview.can_view_economics || finance || ready()));
  return { window, reads, change, click, button, rows, ready, conflict, amount, open, find, metricText };
}

test("OpenAPI keeps UTC Z-only contract for record.at and source.at", () => {
  assert.equal(fixtures.openApiRejections.recordOffset.length, 1);
  assert.match(fixtures.openApiRejections.recordOffset[0], /does not match/);
  assert.equal(fixtures.openApiRejections.sourceOffset.length, 1);
  assert.match(fixtures.openApiRejections.sourceOffset[0], /does not match/);
});

const equivalentVariants = [
  "recordOnlyForward",
  "recordOnlySwapped",
  "sourceOnlyForward",
  "sourceOnlySwapped",
  "bothForward",
  "bothSwapped",
];

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const actor of ["finance-operator", "service-supervisor"]) {
    const finance = actor === "finance-operator";
    for (const variant of equivalentVariants) {
      test(`${route} ${actor} equivalent Z timestamps ${variant} across overlapping pages`, async t => {
        const data = buildData(actor, variant);
        const v = await mount(t, route, data, undefined, actor);
        const expectedTime = taipeiFormatter.format(new Date(data.pages[0].records[0].at));
        const noFinance = () => assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));

        await v.click("查看每戶服務成本來源", () => v.rows()?.length === 20);
        assert.match(v.rows()[0].textContent, /customer-00/);
        assert.ok(v.rows()[0].cells[0].textContent.includes(expectedTime));

        // Overlapping offset=20 with equivalent Z timestamp must NOT trigger false conflict.
        await v.click("下一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")) || v.conflict());
        assert.ok(!v.conflict(), `${route} ${actor} ${variant} raised false conflict at offset 20`);
        assert.equal(v.rows().length, 20);
        assert.match(v.rows()[0].textContent, /customer-00/);
        assert.match(v.rows()[19].textContent, /customer-38/);
        assert.ok(v.rows()[0].cells[0].textContent.includes(expectedTime));

        // Revisit offset=0.
        await v.click("上一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-19")) || v.conflict());
        assert.ok(!v.conflict(), `${route} ${actor} ${variant} raised false conflict revisiting offset 0`);
        assert.match(v.rows()[19].textContent, /customer-19/);

        // Advance offset=0 -> 20 -> 40 to accumulate all 40 unique records (= 100 TWD).
        // Double-counting sample-00 would reach 41 rows / 102.50 TWD and trigger conflict.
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

    if (finance) {
      test(`${route} finance-operator late economics after equivalent Z overlapping pages`, async t => {
        const data = buildData(actor, "bothForward");
        const gate = Promise.withResolvers();
        const v = await mount(t, route, data, gate.promise, actor);
        await v.click("查看每戶服務成本來源", () => v.rows()?.length === 20);
        await v.click("下一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")) || v.conflict());
        assert.ok(!v.conflict(), `${route} ${actor} bothForward raised false conflict during late finance`);
        await v.click("下一頁", () => (v.rows()?.length === 1 && v.rows()[0].textContent.includes("customer-39")) || v.conflict());
        assert.ok(!v.conflict(), `${route} ${actor} bothForward raised false conflict at offset 40`);
        v.button("收合來源紀錄").click();
        await until(() => !v.rows());
        gate.resolve();
        await until(() => v.ready() || v.conflict());
        assert.ok(!v.conflict());
        assert.equal(v.amount("總服務成本"), "100");
        assert.equal(v.amount("服務貢獻"), "5,700");
      });
    }

    for (const variant of [
      "recordOneMicro", "sourceOneMicro", "amountChanged", "sourceVersionChanged",
      "recordOffsetForward", "recordOffsetSwapped",
      "sourceOffsetForward", "sourceOffsetSwapped",
      "bothOffsetSame",
    ]) {
      test(`${route} ${actor} conflict, sticky error and safe reread for ${variant}`, async t => {
        const data = buildData(actor, variant);
        const v = await mount(t, route, data, undefined, actor);
        const noFinance = () => assert.ok(!v.reads.some(r => r.pathname.endsWith("/service-economics")));

        await v.click("查看每戶服務成本來源", () => v.rows()?.length === 20);
        await v.click("下一頁", () => v.conflict() || (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")));
        assert.ok(v.conflict(), `${route} ${actor} ${variant} did not trigger cost conflict at offset 20`);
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
        Object.assign(data, buildData(actor, "bothForward"));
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
        assert.ok(!v.conflict(), `${route} ${actor} ${variant} failed reread with equivalent Z pages`);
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

  test(`${route} identity switch clears conflict and isolates evidence`, async t => {
    const data = buildData("finance-operator", "recordOneMicro");
    const v = await mount(t, route, data);
    await v.click("查看每戶服務成本來源", () => v.rows()?.length === 20);
    await v.click("下一頁", () => v.conflict());
    assert.ok(v.conflict());

    v.change(".identity select", "delivery-operator");
    await until(() => v.reads.some(r => r.actor === "delivery-operator") && !v.conflict());
    assert.ok(!v.open() && !v.rows() && !v.find(".analytics-economics"));
    assert.ok(v.reads.filter(r => r.actor === "delivery-operator").every(r => r.pathname.endsWith("/metrics")));

    v.change(".identity select", "finance-operator");
    await until(() => v.find(".analytics select")?.value === "module_data" && v.reads.at(-1).actor === "finance-operator");
    Object.assign(data, buildData("finance-operator", "bothForward"));
    v.change(".analytics select", "mock_reconciliation");
    await delay(0);
    v.button("套用").click();
    await until(() => v.ready() && v.open());
    await v.click("查看每戶服務成本來源", () => v.rows()?.length === 20);
    await v.click("下一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")) || v.conflict());
    assert.ok(!v.conflict(), `${route} identity switch recovery failed with equivalent Z pages`);
    await v.click("下一頁", () => (v.rows()?.length === 1 && v.rows()[0].textContent.includes("customer-39")) || v.conflict());
    assert.ok(!v.conflict());
  });

  test(`${route} snapshot change, Taipei boundary, cutoff rejection and invalid calendar day`, async t => {
    const data = buildData("finance-operator", "outsidePeriod");
    const v = await mount(t, route, data);

    // Record before Taipei period start (2026-11-30T15:59:59.999999Z) is rejected by useDrill.
    v.open().click();
    await until(() => v.find(".analytics-drill [role=alert]")?.textContent.includes("期間或快照"));
    assert.ok(!v.conflict() && v.ready());

    // Record 1 µs after snapshot cutoff is rejected by useDrill.
    const alert0 = v.find(".analytics-drill [role=alert]");
    Object.assign(data, buildData("finance-operator", "recordAfterCutoff"));
    await v.click("重試", () => {
      const next = v.find(".analytics-drill [role=alert]");
      return next && next !== alert0 && next.textContent.includes("期間或快照");
    });
    assert.ok(!v.conflict() && v.ready());

    // Source 1 µs after snapshot cutoff is rejected by useDrill.
    const alert1 = v.find(".analytics-drill [role=alert]");
    Object.assign(data, buildData("finance-operator", "sourceAfterCutoff"));
    await v.click("重試", () => {
      const next = v.find(".analytics-drill [role=alert]");
      return next && next !== alert1 && next.textContent.includes("期間或快照");
    });
    assert.ok(!v.conflict() && v.ready());

    // New snapshot (+1 µs on as_of) with Taipei midnight boundary equivalent Z timestamps succeeds.
    Object.assign(data, buildData("finance-operator", "boundaryEquivalent"));
    const nextCutoff = cutoff.replace("123456", "123457");
    for (const response of [data.overview, data.economics, ...data.pages]) {
      response.period.as_of = nextCutoff;
    }
    const metricsBefore = v.reads.filter(r => r.pathname.endsWith("/metrics")).length;
    v.button("套用").click();
    await until(() => v.reads.filter(r => r.pathname.endsWith("/metrics")).length > metricsBefore &&
      v.reads.some(r => r.pathname.endsWith("/service-economics") && r.as_of === nextCutoff) &&
      !v.rows() && v.ready() && v.open());
    await v.click("查看每戶服務成本來源", () => v.rows()?.length === 20);
    await v.click("下一頁", () => (v.rows()?.length === 20 && v.rows()[19].textContent.includes("customer-38")) || v.conflict());
    assert.ok(!v.conflict(), `${route} Taipei boundary equivalent Z timestamps raised false conflict`);
    await v.click("下一頁", () => (v.rows()?.length === 1 && v.rows()[0].textContent.includes("customer-39")) || v.conflict());
    assert.ok(!v.conflict());

    // Invalid calendar day (2026-02-29) is rejected client-side without issuing analytics GET requests.
    const readsBefore = v.reads.length;
    const setter = Object.getOwnPropertyDescriptor(v.window.HTMLInputElement.prototype, "value").set;
    const startInput = v.window.document.querySelectorAll('.analytics input[type="date"]')[0];
    setter.call(startInput, "2026-02-29");
    startInput.dispatchEvent(new v.window.Event("input", { bubbles: true }));
    await delay(0);
    v.button("套用").click();
    await until(() => v.find("#analytics-range")?.getAttribute("role") === "alert");
    assert.match(v.find("#analytics-range").textContent, /完整日期/);
    assert.equal(v.reads.length, readsBefore);
  });
}
