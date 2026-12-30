import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
// Mount the shipped workbench. Only GET responses and the optional adapter boundary are synthetic.
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), logLevel: "error", configLoader: "native",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  plugins: [{
    name: "workbench-harness",
    resolveId(id) { if (id.endsWith("/harness")) return fileURLToPath(new URL("src/harness.tsx", admin)); },
    load(id) {
      if (id.endsWith("/harness.tsx")) return `
        import {createRoot} from "react-dom/client";
        import {AnalyticsWorkbench} from "./features/analytics/AnalyticsWorkbench";
        const root = createRoot(document.querySelector("#root"));
        window.render = () => root.render(<AnalyticsWorkbench fetcher={window.fetch} improvementPort={window.port}/>);
        window.render();`;
    },
  }],
  build: { write: false, lib: { entry: "harness", formats: ["iife"], name: "Harness" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const fields = {
  owner_id: "00000000-0000-4000-8000-000000000001", problem: "轉換不足", measure: "檢查規則",
  target: "0.750000", observe_from: "2027-01-02", observe_until: "2027-02-01",
};
async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(5);
  }
  assert.fail(String(check));
}
async function mount(t, port, cost, { compare = false, drillOnly = false, summaryOnly = false } = {}) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/#/crm/funnel", runScripts: "outside-only", pretendToBeVisual: true,
  });
  const find = selector => window.document.querySelector(selector);
  const button = label => [...window.document.querySelectorAll("button")].find(b => b.textContent === label);
  const click = async label => {
    await until(() => button(label) && !button(label).disabled).catch(() => assert.fail(label + window.document.body.textContent));
    button(label).click();
    await delay(10);
  };
  function edit(selector, value) {
    const el = find(selector);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, value);
    el.dispatchEvent(new window.Event("change", { bubbles: true }));
  }
  const selection = { metric: "rule_conversion_rate", group: "S03／A@v1／2／2026-12／一般／活動",
    start: "2026-12-01", end: "2027-01-01", as_of: "2026-12-31T16:00:00.123456Z", record_id: "r1" };
  const evidence = [{ module: "M10", resource: "source_generation", version: "S03@2.1", id: "g1", at: "2026-12-10T00:00:00Z" }];
  const snapshot = { selection, metric_version: "v2", source_version: "m10-source-generation-v1", rule_versions: ["S03@2.1"],
    value: "0.5", numerator: "1", denominator: "2", unit: "ratio", evidence, fingerprint: "a".repeat(64) };
  const state = { can_drill: true, source_version: snapshot.source_version };
  const reads = [];
  window.fetch = async (url, init) => {
    reads.push([url, init?.method ?? "GET"]);
    const params = Object.fromEntries(new URL(url, window.location.href).searchParams);
    if (cost) return Response.json(url.includes("/records") ? cost.page : url.includes("service-economics") ? cost.ledger : cost.overview);
    const base = { mode: params.mode, metric_version: "v2", period: { start: params.period_start, end: params.period_end,
      as_of: selection.as_of, timezone: "Asia/Taipei" } };
    const summary = { state: "complete", value: "0.5", numerator: "1", denominator: "2", observations: 2, pending: 0, gaps: [] };
    return Response.json(url.includes("/records") ? {
      ...base, metric: selection.metric, source_version: state.source_version, gaps: [], total: 2, next_offset: null,
      records: ["r1", "r2"].map((id,i) => ({ id, at: evidence[0].at, group: selection.group, state: "observed",
        numerator: String(i), denominator: "1", sources: evidence.map(ref => ({ ...ref, link: null })) })),
    } : { ...base, can_view_economics: false, metrics: [{ ...summary, ...state, state: "segmented", id: selection.metric,
      unit: "ratio", title: "轉換率", source: "指派", formula: "成功 / 指派", denominator_label: "指派",
      groups: [{ ...summary, key: selection.group }] }] });
  };
  const sent = [];
  if (port) window.port = {
    expected_version: 7,
    preview: async input => {
      const source = cost?.source ?? snapshot;
      assert.deepEqual({ ...input }, source.selection);
      return port.preview ? port.preview(source) : source;
    },
    submit: async request => { sent.push(JSON.parse(JSON.stringify(request))); return port.submit(request); },
    recover: port.recover && (async request => { sent.push(JSON.parse(JSON.stringify(request))); return port.recover(request); }),
  };
  t.after(() => {
    window.close();
    assert.ok(reads.every(([url, method]) => method === "GET" && (url.startsWith("/api/v1/analytics/metrics") || (cost && url.startsWith("/api/v1/analytics/service-economics")))));
  });
  window.eval(script);
  await until(() => button("套用"));
  edit('[aria-describedby="analytics-range"]', selection.start);
  edit('form label:nth-child(3) input', selection.end);
  if (compare) {
    edit("form label:nth-child(4) input", selection.start);
    edit("form label:nth-child(5) input", selection.end);
    await click("比較同口徑群組");
    const group = () => [...window.document.querySelectorAll(".analytics-comparison tbody tr")]
      .find(row => row.textContent.includes(selection.group));
    await until(group);
    for (const button of group().querySelectorAll("button")) button.click();
    await until(() => window.document.querySelectorAll(".analytics-drill tbody").length === 2);
  } else {
    await click("套用");
    if (summaryOnly) return { find, button };
    await click("查看分層來源");
  }
  await until(() => find(".analytics-drill tbody"));
  if (drillOnly) return { find, button, sent };
  await click("提出改善");
  const form = () => find('form[aria-label="改善提案"]');
  await until(form);
  for (const [name, value] of Object.entries(fields)) edit('[name="'+name+'"]', value);
  await delay(10);
  return { window, button, click, find, edit, form, state, snapshot, sent, reads };
}

test("正式分層下鑽固定來源與台北快照，未接通僅保留草稿", async t => {
  const { form, snapshot, reads, button } = await mount(t);
  const count = reads.length;
  for (const value of [...Object.values(snapshot.selection), snapshot.metric_version, snapshot.source_version, "S03@2.1", "0.5", "M10"]) {
    assert.ok(form().textContent.includes(value), value);
  }
  assert.match(form().textContent, /未接通.*尚未建立/);
  assert.equal(button("送出改善提案"), undefined);
  assert.equal(form().elements.measure.value, fields.measure);
  assert.equal(reads.length, count);
});

test("合成承接只傳 DEV-18 Request，連點與確認後不重送", async t => {
  const { click, sent, form, snapshot, button } = await mount(t, { submit: () => ({ state: "confirmed", work_id: "W1" }) });
  assert.deepEqual([...form().querySelectorAll("input")].map(i => i.name), Object.keys(fields));
  await click("核對改善來源");
  await until(() => button("送出改善提案") && !button("送出改善提案").disabled);
  const submit = button("送出改善提案");
  submit.click();
  submit.click();
  await until(() => form().textContent.includes("已確認改善工作 W1"));
  assert.equal(button("送出改善提案"), undefined);
  assert.match(sent[0].idempotency_key, /^[A-Za-z0-9._:-]{8,128}$/);
  assert.deepEqual(sent, [{ ...fields, module: "M10", selection: snapshot.selection,
    expected_version: 7, fingerprint: snapshot.fingerprint, idempotency_key: sent[0].idempotency_key }]);
});

test("非同步預覽未就緒零送件，啟用後連點仍恰送一筆", async t => {
  const pending = Promise.withResolvers();
  const { click, sent, form, snapshot, button } = await mount(t, {
    preview: () => pending.promise,
    submit: () => ({ state: "confirmed", work_id: "W1" }),
  });
  await click("核對改善來源");
  await until(() => form().textContent.includes("正在核對完整群組與來源"));
  assert.equal(button("送出改善提案"), undefined);
  assert.equal(button("核對改善來源"), undefined);
  assert.equal(sent.length, 0);
  pending.resolve(snapshot);
  await until(() => button("送出改善提案") && !button("送出改善提案").disabled);
  const submit = button("送出改善提案");
  submit.click();
  submit.click();
  await until(() => form().textContent.includes("已確認改善工作 W1"));
  assert.equal(button("送出改善提案"), undefined);
  assert.equal(sent.length, 1);
  assert.match(sent[0].idempotency_key, /^[A-Za-z0-9._:-]{8,128}$/);
  assert.deepEqual(sent, [{ ...fields, module: "M10", selection: snapshot.selection,
    expected_version: 7, fingerprint: snapshot.fingerprint, idempotency_key: sent[0].idempotency_key }]);
});

test("責任人、問題、措施、比例精度、台北跨日與半開觀察期驗證", async t => {
  const { edit, button, sent } = await mount(t, {});
  for (const [name, value] of [["owner_id", "00000000-0000-0000-0000-000000000000"], ["problem", " "],
    ["measure", " "], ["measure", "字".repeat(1001)], ["target", "1.000001"], ["target", "-1"],
    ["target", "1e-2"], ["target", "0.1234567"], ["observe_from", "2027-01-01"], ["observe_until", fields.observe_from]]) {
    edit('[name="'+name+'"]', value);
    await until(() => button("核對改善來源").disabled);
    edit('[name="'+name+'"]', fields[name]);
    await until(() => !button("核對改善來源").disabled);
  }
  assert.equal(sent.length, 0);
});

for (const [status, message] of [[403, "權限不足"], [409, "版本或來源不一致"], [412, "版本或來源不一致"]]) {
  test("合成承接 " + status + " 保留唯讀草稿且不可重播", async t => {
    const { click, button, sent, form } = await mount(t, { submit() { throw { status }; } });
    await click("核對改善來源");
    await click("送出改善提案");
    await until(() => form().textContent.includes(message));
    assert.ok(form().textContent.includes(message));
    assert.equal(form().elements.measure.value, fields.measure);
    assert.ok(form().elements.measure.readOnly);
    assert.equal(button("送出改善提案"), undefined);
    assert.equal(button("以原提案查回並續辦"), undefined);
    assert.equal(sent.length, 1);
  });
}

test("未知、斷線與缺工作編號都不自動重送，明示續辦沿用原鍵與全部欄位", async t => {
  const results = [null, { state: "confirmed" }, { state: "confirmed", work_id: "W2" }];
  const { click, sent, form, window } = await mount(t, { submit: () => ({ state: "unknown" }), recover() {
    const result = results.shift();
    if (!result) throw new Error("timeout");
    return result;
  } });
  await click("核對改善來源");
  await click("送出改善提案");
  for (let count = 1; count <= 3; count++) {
    window.render();
    await delay(25);
    assert.equal(sent.length, count);
    await until(() => form().textContent.includes("結果未知"));
    assert.match(form().textContent, /結果未知/);
    assert.ok(form().elements.target.readOnly);
    assert.equal(form().elements.target.value, fields.target);
    await click("以原提案查回並續辦");
    assert.deepEqual(sent[count], sent[0]);
  }
  await until(() => form().textContent.includes("已確認改善工作 W2"));
  assert.match(form().textContent, /已確認改善工作 W2/);
});

test("核對發現來源換版或數值、規則、證據不符時禁止送出", async t => {
  for (const change of [{ source_version: "v3" }, { value: "1" }, { rule_versions: ["new"] }, { evidence: [] }]) {
    const { click, form, sent, button } = await mount(t, { preview: source => ({ ...source, ...change }) });
    await click("核對改善來源");
    await until(() => form().textContent.includes("來源不一致"));
    assert.match(form().textContent, /來源不一致/);
    assert.equal(button("送出改善提案"), undefined);
    assert.equal(sent.length, 0);
  }
});

test("切換群組篩選使延遲核對失效，重新下鑽不帶舊草稿", async t => {
  const pending = Promise.withResolvers();
  const { click, edit, form, snapshot, sent, button } = await mount(t, { preview: () => pending.promise });
  await click("核對改善來源");
  edit('select[name="source"]', "S03");
  await until(() => !form());
  pending.resolve(snapshot);
  await click("查看分層來源");
  await click("提出改善");
  assert.equal(form().elements.measure.value, "");
  assert.equal(button("送出改善提案"), undefined);
  assert.equal(sent.length, 0);
});

test("期間編輯、重新套用與撤權移除舊來源及續辦入口", async t => {
  const { click, edit, form, state, sent, button, find } = await mount(t, { submit: () => ({ state: "unknown" }) });
  await click("核對改善來源");
  await click("送出改善提案");
  await until(() => button("以原提案查回並續辦"));
  assert.ok(button("以原提案查回並續辦"));
  edit('[aria-describedby="analytics-range"]', "2026-12-02");
  await until(() => !form());
  state.can_drill = false;
  await click("套用");
  await until(() => find("caption"));
  assert.equal(button("查看分層來源"), undefined);
  assert.equal(form(), null);
  assert.equal(button("以原提案查回並續辦"), undefined);
  assert.equal(sent.length, 1);
});

test("承接版本改變拒絕舊鍵重播", async t => {
  const { click, window, form, sent, button } = await mount(t, { submit: () => ({ state: "unknown" }) });
  await click("核對改善來源");
  await click("送出改善提案");
  await until(() => button("以原提案查回並續辦"));
  assert.ok(button("以原提案查回並續辦").disabled);
  button("以原提案查回並續辦").click();
  window.port.expected_version++;
  window.render();
  await until(() => form().textContent.includes("版本或來源不一致"));
  assert.match(form().textContent, /版本或來源不一致/);
  assert.equal(sent.length, 1);
});

function costFixture() {
  return JSON.parse(execFileSync("python3", ["-c", `
import json
from datetime import datetime
from dataclasses import replace
from modules.analytics.mock_facts import MockFacts, START
from modules.analytics.domain import Evidence
from modules.analytics.service import AnalyticsService
from modules.analytics.improvement_handoff import ImprovementHandoff
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY

metric = "service_cost_per_customer"
class Costs(MockFacts):
    def metric(self, tenant, identifier, period, principal):
        data = super().metric(tenant, identifier, period, principal)
        if identifier != metric:
            return data
        return replace(data, samples=tuple(replace(row, id=row.group,
            evidence=(*row.evidence, Evidence("M14", "active_contract_service", row.group, START, data.version)))
            for row in data.samples))

p = PERSONAS_BY_KEY["finance-operator"].principal()
facts = Costs(str(p.tenant_id))
service = AnalyticsService(facts, facts, clock=lambda: datetime.fromisoformat("2026-12-31T16:00:00Z"))
args = ("2026-12-01", "2027-01-01", "module_data")
overview = service.view(p, *args)
overview["metrics"] = [m for m in overview["metrics"] if m["id"] == metric]
group = overview["metrics"][0]["groups"][0]["key"]
cutoff = overview["period"]["as_of"]
selection = dict(metric=metric, group=group, start=args[0], end=args[1], as_of=cutoff, record_id=group)
print(json.dumps(dict(overview=overview, ledger=service.economics(p, *args, cutoff),
    page=service.records(p, metric, *args, cutoff, group, 0, 20),
    source=ImprovementHandoff(service).preview(p, selection).model_dump())))
`], { env: { ...process.env, PYTHONPATH: "apps/api/src", PYTHONDONTWRITEBYTECODE: "1" } }));
}

test("不可計算分層的零分母保留明細但不能提案", async t => {
  const cost = costFixture();
  cost.overview.metrics[0].groups[0].denominator = "0";
  const { find, button, sent } = await mount(t, {}, cost, { drillOnly: true });
  const row = button("查看分層來源").closest("tr");
  assert.match(row.textContent, /不可計算/);
  assert.match(row.textContent, /缺少有效的分子、戶數或金額/);
  assert.equal(!!button("提出改善"), false);
  assert.equal(find('select[name="record"]'), null);
  assert.equal(sent.length, 0);
});

test("不可計算分層的三位小數分子觸發成本衝突並停用下鑽與提案", async t => {
  const cost = costFixture();
  cost.overview.metrics[0].groups[0].numerator = "120.555";
  const { find, button } = await mount(t, {}, cost, { summaryOnly: true });
  await until(() => button("重新核對成本"));
  assert.match(find('[role="alert"]').textContent, /成本來源不一致/);
  assert.equal(button("查看分層來源"), undefined);
  assert.equal(button("提出改善"), undefined);
});

test("M13 使用正式 AnalyticsService 與 DEV-18 預覽，合成帳務與承接，金額可大於一", async t => {
  const cost = costFixture();
  const { click, edit, form, sent } = await mount(t, { submit: () => ({ state: "not_connected" }) }, cost);
  edit('[name="target"]', "120.55");
  await click("核對改善來源");
  await click("送出改善提案");
  await until(() => form().textContent.includes("未接通"));
  assert.equal(sent[0].module, "M13");
  assert.equal(sent[0].target, "120.55");
  assert.equal(sent[0].fingerprint, cost.source.fingerprint);
  assert.match(form().textContent, /未接通.*尚未建立/);
  assert.equal(form().elements.target.value, "120.55");
});

test("改選第二筆授權依據不沿用第一筆，換版重讀不保留送出能力", async t => {
  const { click, edit, form, state, sent, button } = await mount(t, {});
  await click("核對改善來源");
  await until(() => button("送出改善提案") && !button("送出改善提案").disabled);
  await click("關閉提案");
  edit('select[name="record"]', "1");
  await click("提出改善");
  assert.match(form().textContent, /紀錄 r2/);
  assert.equal(form().elements.measure.value, "");
  state.source_version = "v3";
  await click("套用");
  await click("查看分層來源");
  await click("提出改善");
  assert.match(form().textContent, /來源版本 v3/);
  assert.equal(button("送出改善提案"), undefined);
  assert.equal(sent.length, 0);
});

test("比較雙欄在開啟及關閉改善提案時維持分析與基準兩個容器", async t => {
  const { find, form, click, button } = await mount(t, undefined, undefined, { compare: true });
  const periods = find(".analytics-periods");
  function check(control) {
    assert.equal(periods.children.length, 2);
    const [analysis, baseline] = periods.children;
    assert.match(analysis.querySelector("h3").textContent, /分析期間/);
    assert.match(baseline.querySelector("h3").textContent, /基準期間/);
    assert.ok(analysis.contains(control));
    assert.equal(baseline.querySelector('select[name="record"], form'), null);
  }
  check(form());
  await click("關閉提案");
  check(button("提出改善"));
});

for (const status of [400, 422]) {
  test("明確拒收 " + status + " 可修正草稿，重新核對後以新鍵送出", async t => {
    const { click, form, edit, button, sent } = await mount(t, { submit() { throw { status }; } });
    await click("核對改善來源");
    await click("送出改善提案");
    await until(() => form().textContent.includes("驗證未通過"));
    assert.doesNotMatch(form().textContent, /結果未知|已確認改善工作/);
    assert.match(form().textContent, /驗證未通過/);
    assert.equal(form().elements.measure.value, fields.measure);
    assert.equal(form().elements.measure.readOnly, false);
    assert.equal(button("以原提案查回並續辦"), undefined);
    assert.equal(button("送出改善提案"), undefined);
    edit('[name="measure"]', "覆核分層規則");
    await click("核對改善來源");
    assert.equal(sent.length, 1);
    await click("送出改善提案");
    assert.equal(sent.length, 2);
    assert.equal(sent[1].measure, "覆核分層規則");
    assert.notEqual(sent[1].idempotency_key, sent[0].idempotency_key);
    await click("關閉提案");
    assert.equal(form(), null);
  });
}
