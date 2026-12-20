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

async function mount(t, data, route = "/crm/funnel", metrics = [], snapshot) {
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
    if (snapshot && params.mode === "mock_reconciliation") {
      if (pathname.endsWith("/metrics")) return Response.json(snapshot.overview);
      if (pathname.endsWith("/records")) return Response.json(snapshot.records);
      if (pathname.endsWith("/service-economics")) {
        await snapshot.waitForFinance;
        return Response.json(snapshot.economics);
      }
    }
    const envelope = { mode: params.mode, metric_version: "ux4-kpi-v2",
      period: { start: params.period_start, end: params.period_end, timezone: "Asia/Taipei", as_of: cutoff } };
    if (pathname.endsWith("/metrics")) return Response.json({ ...envelope, can_view_economics: actor === "finance-operator", metrics: actor === "finance-operator" ? metrics : [] });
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
  if (snapshot) {
    const select = find(".analytics select");
    select.value = "mock_reconciliation";
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
    await delay(0);
    button("套用").click();
  }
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

for (const [field, change, location] of [
  ["category total", d => { d.cost_totals.ai = "10.01"; }, "全體 · AI"],
  ["grand total", d => { d.total_cost = "49.99"; }, "全體 · 總服務成本"],
  ["chain total", d => { d.chains[0].total_cost = "0"; }, "線上訂閱 · 總服務成本"],
  ["positive share reported as zero", d => { d.chains[0].costs.data = "0"; }, "線上訂閱 · 資料"],
  ["balanced chain swap", d => {
    d.chains[0].costs.labor = "9";
    d.chains[1].costs.labor = "1";
    d.chains[0].total_cost = "49";
    d.chains[1].total_cost = "1";
  }, "線上訂閱 · 人工"],
  ["missing field plus contradiction", d => {
    d.cost_totals.ai = null;
    d.chains[0].costs.fulfilment = "10.001";
  }, "線上訂閱 · 履約"],
]) {
  test("rejects " + field, async t => {
    const data = statement();
    change(data);
    const v = await mount(t, data);
    rejected(v);
    assert.ok(v.find(".analytics-economics p").textContent.includes(location));
  });
}

test("multiple sources, exact cents beyond Number precision, explicit zero and one-cent mismatch", async t => {
  const data = statement();
  const ai = data.allocations[1];
  ai.source_cost = ai.shares[0].amount = "0";
  data.cost_totals.ai = data.chains[0].costs.ai = "0";
  data.allocations.push({ ...ai, category: "labor", source: { ...ai.source, id: "extra" },
    source_cost: "9007199254740993.01", shares: [{ chain: chains[0], amount: "9007199254740993.01", weight: 1 }] });
  data.cost_totals.labor = data.chains[0].costs.labor = "9007199254741003.01";
  data.total_cost = data.chains[0].total_cost = "9007199254741033.01";
  data.contribution = data.chains[0].contribution = "-" + data.total_cost;
  const v = await mount(t, data);
  assert.deepEqual(v.cells("AI"), ["0", "0", "0", "0"]);
  assert.equal(v.cells("服務貢獻")[0], "-9,007,199,254,741,033.01");
  data.total_cost = "9007199254741033.02";
  v.button("套用").click();
  await until(() => v.find(".analytics-economics p")?.textContent.includes("分攤金額不一致"));
  rejected(v);
});

test("missing cells remain absent and only dependent contributions are withheld", async t => {
  const data = statement();
  data.cost_totals.ai = null;
  data.chains[1].total_cost = null;
  const v = await mount(t, data);
  assert.deepEqual(v.cells("AI"), ["—", "10", "0", "0"]);
  assert.deepEqual(v.cells("總服務成本"), ["50", "50", "—", "0"]);
  assert.deepEqual(v.cells("服務貢獻"), ["不可計算", "-50", "不可計算", "0"]);
});

test("switching identity drops finance evidence and its open gap", async t => {
  const v = await mount(t, statement("999", "4995"));
  rejected(v);
  v.button("查資料缺口").click();
  const panel = '.analytics section[aria-label="資料缺口"]';
  await until(() => v.find(panel));
  const select = v.find(".identity select");
  select.value = "delivery-operator";
  select.dispatchEvent(new v.window.Event("change", { bubbles: true }));
  await until(() => !v.find(panel) && v.button("查資料缺口"));
  v.button("查資料缺口").click();
  await until(() => v.find(panel)?.textContent.includes("沒有可核對的指標"));
  assert.doesNotMatch(v.find(".analytics").textContent, /分攤金額不一致|cost-v1|三條服務鏈的收入與成本/);
  assert.equal(v.reads.length, 1);
});

test("a contradictory statement masks the cost KPI, a ledger-only gap preserves its independent evidence", async t => {
  const data = statement();
  const metric = costMetric();
  data.cost_totals.ai = "11";
  const v = await mount(t, data, "/finance/revenue", [metric]);
  rejected(v);
  assert.match(v.find(".analytics table").textContent, /每戶服務成本.*不可計算.*分攤/);
  assert.doesNotMatch(v.find(".analytics table").textContent, /25 元/);
  data.state = "unavailable";
  data.gaps = ["缺少收入認列證據"];
  data.entries = [];
  data.consolidated.recognized = null;
  for (const row of data.chains) {
    row.costs = costs(null);
    row.total_cost = row.contribution = null;
  }
  data.cost_totals = costs(null);
  data.total_cost = data.contribution = null;
  v.button("套用").click();
  await until(() => v.find(".analytics-economics")?.textContent.includes("缺少收入認列證據"));
  assert.match(v.find(".analytics table").textContent, /25 元/);
  assert.deepEqual(v.cells("總服務成本"), Array(4).fill("—"));
  assert.deepEqual(v.cells("服務貢獻"), Array(4).fill("不可計算"));
});

function costMetric(numerator = "50", value = "25") {
  return {
    id: "service_cost_per_customer", title: "每戶服務成本", unit: "TWD", source: "服務成本清冊",
    formula: "成本 ÷ 有效戶", denominator_label: "有效戶", source_version: "cost-v1", state: "segmented",
    can_drill: false, numerator: null, denominator: null, value: null, observations: 1, pending: 0, gaps: [],
    groups: [{ key: chains[0], numerator, denominator: "2", value,
      state: "complete", observations: 1, pending: 0, gaps: [] }],
  };
}

function missingRevenue(data) {
  data.state = "unavailable";
  data.gaps = ["缺少收入認列證據"];
  data.entries = [];
  data.consolidated.recognized = data.contribution = null;
  for (const row of data.chains) row.flows.recognized = row.contribution = null;
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  test(route + " rejects duplicate chain", async t => {
    const data = statement();
    data.chains[1] = structuredClone(data.chains[0]);
    const v = await mount(t, data, route);
    rejected(v);
    v.button("查資料缺口").click();
    const panel = '.analytics section[aria-label="資料缺口"]';
    await until(() => v.find(panel));
    assert.match(v.find(panel).textContent, /線上訂閱.*重複/);
  });

  test(route + " accepts reordered chains", async t => {
    const data = statement();
    data.chains.reverse();
    const v = await mount(t, data, route);
    assert.deepEqual(v.cells("服務貢獻"), ["-50", "0", "0", "-50"]);
  });

  for (const replay of [true, false]) {
    test(route + (replay ? " rejects duplicate source" : " accepts distinct sources"), async t => {
      const data = statement();
      const extra = structuredClone(data.allocations[0]);
      if (!replay) extra.source.id = "another";
      data.allocations.push(extra);
      data.cost_totals.shared_research = data.chains[0].costs.shared_research = "20";
      data.total_cost = data.chains[0].total_cost = "60";
      data.contribution = data.chains[0].contribution = "-60";
      const v = await mount(t, data, route);
      if (replay) {
        rejected(v);
        assert.match(v.find(".analytics-economics p").textContent, /共用研究.*來源重複/);
      } else {
        assert.deepEqual(v.cells("服務貢獻"), ["-60", "-60", "0", "0"]);
      }
    });
  }

  for (const scenario of ["unavailable", "missing chain total", "income only"]) {
    test(route + " checks group numerator with " + scenario, async t => {
      const data = scenario === "unavailable" ? statement("999", "4995") : statement();
      if (scenario === "missing chain total") data.chains[0].total_cost = data.chains[0].contribution = null;
      else missingRevenue(data);
      const valid = scenario === "income only";
      const v = await mount(t, data, route, [valid ? costMetric() : costMetric("4995", "2497.5")]);
      const metrics = v.find(".analytics table").textContent;
      if (valid) assert.match(metrics, /25 元/);
      else {
        assert.doesNotMatch(metrics, /2,497\.5 元/);
        assert.match(metrics, /每戶服務成本.*成本來源不一致/);
      }
      assert.deepEqual(v.cells("總服務成本"), Array(4).fill("—"));
      assert.deepEqual(v.cells("服務貢獻"), Array(4).fill("不可計算"));
      assert.deepEqual(v.cells("已認列收入"), Array(4).fill(scenario === "missing chain total" ? "0" : "—"));
    });
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  test(route + " checks a single unit-cost sample even without finance rows", async t => {
    const data = statement();
    missingRevenue(data);
    data.chains = [];
    data.cost_totals = costs(null);
    data.total_cost = null;
    const v = await mount(t, data, route, [costMetric("4995", "2497.5")]);
    assert.doesNotMatch(v.find(".analytics table").textContent, /2,497\.5 元/);
    assert.match(v.find(".analytics table").textContent, /成本來源不一致/);
    assert.deepEqual(v.cells("總服務成本"), ["—"]);
  });
}

const finance = JSON.parse(execFileSync("python3", ["tests/modules/analytics/test_ux5_snapshot_consistency.py"], {
  cwd: new URL("../../../", import.meta.url), env: { ...process.env, PYTHONPATH: ".:apps/api/src" },
  input: "", encoding: "utf8",
}))["finance-operator"];

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const count of [2, null]) {
    for (const amount of ["10", "999"]) {
      test(route + " revenue gap omitted chain, amount " + amount + ", observations " + count, async t => {
        const data = amount === "10" ? statement() : statement("999", "4995");
        missingRevenue(data);
        data.chains.shift();
        const metric = costMetric("4995", "2497.5");
        metric.observations = metric.groups[0].observations = count;
        const v = await mount(t, data, route, [metric]);
        assert.doesNotMatch(v.find(".analytics table").textContent, /2,497\.5 元/);
        assert.ok(v.button("重新核對成本"));
        assert.deepEqual(v.cells("總服務成本"), Array(3).fill("—"));
      });
    }

    for (const [numerator, value, offset, standard = "complete"] of [
      ["4995", "2497.5", false], ["313.34", "156.67", false],
      ["313.32", "156.66", false], ["313.34", "156.67", true],
      ["551.67", "275.835", false, "absent"], ["551.67", "275.835", false, "unavailable"],
      ["313.34", "156.67", false, "absent"], ["323.33", "161.665", false, "unavailable"],
      ...["absent", "unavailable"].flatMap(shape => [
        ["313.332", "156.666", false, shape], ["4995.001", "2497.5005", false, shape], ["-100", "-50", false, shape],
      ]),
    ]) {
      test(route + " revenue gap omitted guided " + numerator + ", standard " + standard + ", offset " + offset + ", observations " + count, async t => {
        const snapshot = structuredClone(finance.otherVersion);
        const data = snapshot.economics;
        data.state = "unavailable";
        data.gaps = ["缺少收入認列證據"];
        data.entries = data.entries.filter(row => row.chain !== "guided_member" || row.kind !== "recognized");
        data.chains = data.chains.filter(row => row.id !== "guided_member");
        if (offset) {
          data.entries = data.entries.filter(row => row.chain !== "online_model" || row.kind !== "recognized");
          data.chains = data.chains.filter(row => row.id !== "online_model");
        }
        data.consolidated.recognized = offset ? "1800" : "2400";
        data.cost_totals = costs(null);
        data.total_cost = data.contribution = null;
        for (const chain of data.chains) {
          chain.costs = costs(null);
          chain.total_cost = chain.contribution = null;
        }
        const metric = snapshot.overview.metrics.find(row => row.id === "service_cost_per_customer");
        const group = metric.groups.find(row => row.key === "guided_member");
        Object.assign(group, { numerator, value, observations: count });
        const online = metric.groups.find(row => row.key === "online_model");
        if (offset) Object.assign(online, { numerator: "248.34", value: "124.17", observations: count });
        if (standard === "absent") metric.groups = metric.groups.filter(row => row.key !== "standard_advisory");
        if (standard === "unavailable") {
          Object.assign(metric.groups.find(row => row.key === "standard_advisory"), {
            state: "unavailable", numerator: null, value: null, denominator: "0", gaps: ["該期間沒有可用分母。"],
          });
        }
        metric.observations = count === null ? null : metric.groups.length + (offset ? 2 : 1);
        const revenue = offset ? "1,800" : "2,400";
        const v = await mount(t, statement(), route, [], snapshot);
        await until(() => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === revenue);
        assert.match(v.find(".analytics table").textContent, /成本來源不一致/);
        assert.doesNotMatch(v.find(".analytics table").textContent, /(?:2,497\.5|156\.67|156\.66|156\.666|2,497\.5005|-50|124\.17|161\.665|275\.835|124\.175) 元/);
        if (offset) Object.assign(online, { numerator: "248.35", value: "124.175" });
        Object.assign(group, { numerator: "313.33", value: "156.665" });
        v.button("重新核對成本").click();
        await until(() => v.find(".analytics-economics table") && v.find(".analytics table")?.textContent.includes("156.665 元"));
        assert.deepEqual(v.cells("總服務成本"), Array(offset ? 2 : 3).fill("—"));
        assert.equal(v.cells("已認列收入")[0], revenue);
      });
    }

    test(route + " omitted chain with observations " + count, async t => {
      const data = statement();
      data.chains.shift();
      const metric = costMetric("4995", "2497.5");
      metric.observations = metric.groups[0].observations = count;
      const v = await mount(t, data, route, [metric]);
      assert.doesNotMatch(v.find(".analytics table").textContent, /2,497\.5 元/);
      assert.match(v.find(".analytics table").textContent, /成本來源不一致/);
      assert.deepEqual(v.cells("總服務成本"), ["—", "—", "—"]);
      assert.deepEqual(v.cells("服務貢獻"), Array(3).fill("不可計算"));
      assert.deepEqual(v.cells("已認列收入"), ["0", "0", "0"]);
      Object.assign(metric.groups[0], { numerator: "50", value: "25" });
      v.button("重新核對成本").click();
      await until(() => v.find(".analytics table")?.textContent.includes("25 元") && v.find(".analytics-economics table"));
      assert.deepEqual(v.cells("總服務成本"), ["50", "0", "0"]);
    });
  }

  for (const [kind, reason, change] of [
    ["aggregate", "全體 · 總服務成本", data => { data.total_cost = "800.02"; }],
    ["duplicate chain", "鏈別重複", data => { data.chains[1] = structuredClone(data.chains[0]); }],
    ["duplicate source", "分攤來源重複", data => { data.allocations.push(structuredClone(data.allocations[0])); }],
    ["duplicate equal guided", "鏈別重複", data => {
      data.chains[0] = structuredClone(data.chains.find(row => row.id === "guided_member"));
    }],
    ["duplicate without total", "鏈別重複", data => {
      data.chains[1] = structuredClone(data.chains[0]);
      const guided = data.chains.find(row => row.id === "guided_member");
      guided.total_cost = guided.contribution = null;
    }],
    ["duplicate guided", "鏈別重複", data => {
      const guided = data.chains.find(row => row.id === "guided_member");
      data.chains[0] = { ...guided, total_cost: "323.33" };
    }],
  ]) {
    for (const late of [false, true]) {
      const cases = ["revised", "original", "otherVersion"];
      if (kind.startsWith("duplicate")) cases.push("matching revised");
      for (const source of cases) {
        test(route + " " + kind + " gap with " + source + " records, late finance " + late, async t => {
          const snapshot = structuredClone(finance.otherVersion);
          change(snapshot.economics);
          const matching = source === "matching revised";
          const guidedGroup = version => version.overview.metrics.find(row => row.id === "service_cost_per_customer")
            .groups.find(row => row.key === "guided_member");
          if (matching) Object.assign(guidedGroup(snapshot), guidedGroup(finance.revised));
          snapshot.records = finance[matching ? "revised" : source].records;
          const gate = Promise.withResolvers();
          if (late) snapshot.waitForFinance = gate.promise;
          const v = await mount(t, statement(), route, [], snapshot);
          const guided = () => [...v.window.document.querySelectorAll(".analytics li")]
            .find(li => li.textContent.includes("guided_member"))?.querySelector("button");
          const gap = () => v.find(".analytics-economics p")?.textContent.includes(reason);
          const drill = () => v.find(".analytics-drill tbody");
          await until(() => late ? guided() : gap());
          if (!matching || late) guided().click();
          if (late) await until(drill);
          gate.resolve();
          if (matching) {
            await until(gap);
            assert.ok(v.button("重新核對成本"), drill()?.textContent ?? "財務先到仍可下鑽 " + Boolean(guided()));
          } else {
            await until(() => gap() && (drill() || v.button("重新核對成本")));
          }
          assert.equal(v.cells("已認列收入")[0], "5,800");
          assert.equal(v.cells("服務貢獻")[0], "不可計算");
          if (source === "otherVersion") {
            assert.match(drill().textContent, /313\.33 \/ 2.*labor-v7/);
            return;
          }
          assert.equal(drill()?.textContent, undefined);
          assert.match(v.find(".analytics table").textContent, new RegExp("不可計算.*分攤.*" + reason));
          assert.ok(!guided());
          Object.assign(snapshot, finance.revised);
          v.button("重新核對成本").click();
          await until(() => guided() && v.find(".analytics table")?.textContent.includes("161.665 元"));
          guided().click();
          await until(drill);
          assert.match(drill().textContent, /323\.33 \/ 2.*labor-v7/);
        });
      }
    }
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  test(route + " omitted chain in service snapshot preserves reconciliation drill", async t => {
    const snapshot = structuredClone(finance.otherVersion);
    snapshot.economics.chains = snapshot.economics.chains.filter(row => row.id !== "guided_member");
    const metric = snapshot.overview.metrics.find(row => row.id === "service_cost_per_customer");
    const group = metric.groups.find(row => row.key === "guided_member");
    Object.assign(group, { numerator: "4995", value: "2497.5", observations: 2 });
    metric.observations = 2;
    snapshot.records = finance.records;
    const v = await mount(t, statement(), route, [], snapshot);
    await until(() => v.find(".analytics-economics table") && v.button("查看對帳自動匹配率來源"));
    assert.doesNotMatch(v.find(".analytics table").textContent, /2,497\.5 元/);
    assert.equal(v.cells("已認列收入")[0], "5,800");
    assert.deepEqual(v.cells("服務貢獻"), Array(3).fill("不可計算"));
    v.button("查看對帳自動匹配率來源").click();
    await until(() => v.find(".analytics-drill tbody"));
    assert.match(v.find(".analytics-drill").textContent, /automatic_reconciliation_rate-source-1/);
    assert.ok(v.button("重新核對成本"));
  });
}

// Unfiltered page from the same service, cutoff and labor version as otherVersion.
const allCosts = JSON.parse(execFileSync("python3", ["-c", `
import json
from dataclasses import replace
from datetime import datetime
from modules.analytics.mock_facts import MockFacts
from modules.analytics.service import AnalyticsService
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_analytics import QUERY

class Replay(MockFacts):
    def economy(self, tenant, period):
        data = super().economy(tenant, period)
        return replace(data, costs=tuple(
            replace(c, evidence=replace(c.evidence, version="labor-v7")) if c.category == "labor" else c
            for c in data.costs))

principal = PERSONAS_BY_KEY["finance-operator"].principal()
facts = Replay(str(principal.tenant_id))
service = AnalyticsService(facts, facts, clock=lambda: datetime.fromisoformat("2026-12-12T10:20:00.123456Z"))
print(json.dumps(service.records(principal, "service_cost_per_customer", QUERY["period_start"],
    QUERY["period_end"], QUERY["mode"], None, None, 0, 20)))
`], { env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, encoding: "utf8" }));
assert.equal(allCosts.records.length, 3);

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const shape of ["group unavailable", "group absent", "metric unavailable"]) {
    for (const late of [false, true]) {
      for (const source of ["revised", "original", "otherVersion"]) {
        test(route + " incomplete summary " + shape + ", " + source + ", late finance " + late, async t => {
          const snapshot = structuredClone(finance.otherVersion);
          const metric = snapshot.overview.metrics.find(row => row.id === "service_cost_per_customer");
          const grouped = shape === "group unavailable";
          if (grouped) {
            Object.assign(metric.groups.find(row => row.key === "guided_member"), {
              state: "unavailable", numerator: null, value: null, denominator: "0", gaps: ["該期間沒有可用分母。"],
            });
            snapshot.records = finance[source].records;
          } else {
            metric.groups = metric.groups.filter(row => row.key !== "guided_member");
            metric.observations = 2;
            if (shape === "metric unavailable") Object.assign(metric, {
              state: "unavailable", groups: [], observations: 0, gaps: ["該期間沒有可用分母。"],
            });
            snapshot.records = structuredClone(allCosts);
            snapshot.records.records = allCosts.records.map(row =>
              row.group === "guided_member" ? finance[source].records.records[0] : row);
          }
          const gate = Promise.withResolvers();
          if (late) snapshot.waitForFinance = gate.promise;
          const v = await mount(t, statement(), route, [], snapshot);
          const open = () => grouped ? [...v.window.document.querySelectorAll(".analytics li")]
            .find(li => li.textContent.includes("guided_member"))?.querySelector("button") : v.button("查看每戶服務成本來源");
          const drill = () => v.find(".analytics-drill tbody");
          const ready = () => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800";
          await until(() => open() && (late || ready()));
          open().click();
          if (late) await until(drill);
          gate.resolve();
          await until(() => ready() && (drill() || v.button("重新核對成本")));
          if (source !== "otherVersion") {
            assert.ok(v.button("重新核對成本"), drill()?.textContent);
            assert.ok(!drill());
            assert.deepEqual(v.cells("總服務成本"), Array(4).fill("—"));
            assert.deepEqual(v.cells("服務貢獻"), Array(4).fill("不可計算"));
            snapshot.records = grouped ? finance.otherVersion.records : allCosts;
            v.button("重新核對成本").click();
            await until(() => ready() && open());
            open().click();
            await until(drill);
          }
          assert.match(drill().textContent, /313\.33 \/ 2.*labor-v7/);
          assert.equal(v.cells("總服務成本")[0], "800.01");
          assert.equal(v.cells("服務貢獻")[0], "4,999.99");
        });
      }
    }
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  test(route + " complete parent bound", async t => {
    const snapshot = structuredClone(finance.otherVersion);
    const metric = snapshot.overview.metrics.find(row => row.id === "service_cost_per_customer");
    Object.assign(metric, { state: "complete", groups: [], numerator: "4995", denominator: "5", value: "999" });
    const v = await mount(t, statement(), route, [], snapshot);
    await until(() => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800");
    assert.ok(v.button("重新核對成本"), v.find(".analytics table").textContent);
    assert.doesNotMatch(v.find(".analytics table").textContent, /999 元/);
    assert.deepEqual(v.cells("總服務成本"), Array(4).fill("—"));
    assert.deepEqual(v.cells("服務貢獻"), Array(4).fill("不可計算"));
    Object.assign(metric, { numerator: "800.01", value: "160.002" });
    v.button("重新核對成本").click();
    await until(() => v.find(".analytics-economics table") && v.find(".analytics table")?.textContent.includes("160.002 元"));
    assert.equal(v.cells("服務貢獻")[0], "4,999.99");
  });

  for (const late of [false, true]) {
    for (const [group, amount] of [[null, "4995"], ["other", "4995"], [null, "323.33"], ["other", "323.33"],
      [null, "-100"], ["other", "313.331"], ["guided_member", "duplicate"], ["guided_member", "partial duplicate"],
      ["guided_member", "diagnostic"]]) {
      test(route + " page bound " + group + " " + amount + ", late finance " + late, async t => {
        const snapshot = structuredClone(finance.otherVersion);
        const page = snapshot.records = structuredClone(allCosts);
        const guided = page.records.find(row => row.group === "guided_member");
        if (group === "guided_member") {
          if (amount === "partial duplicate") page.records = [guided];
          page.records.push({ ...guided, id: "extra", state: amount === "diagnostic" ? "diagnostic" : "observed" });
          page.total++;
        } else {
          Object.assign(guided, { group, numerator: amount });
        }
        const gate = Promise.withResolvers();
        if (late) snapshot.waitForFinance = gate.promise;
        const v = await mount(t, statement(), route, [], snapshot);
        const open = () => v.button("查看每戶服務成本來源");
        const drill = () => v.find(".analytics-drill tbody");
        const ready = () => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800";
        await until(() => open() && (late || ready()));
        open().click();
        if (late) await until(drill);
        gate.resolve();
        await until(() => ready() && (drill() || v.button("重新核對成本")));
        if (amount !== "diagnostic") {
          assert.ok(v.button("重新核對成本"), drill()?.textContent);
          assert.ok(!drill());
          assert.deepEqual(v.cells("總服務成本"), Array(4).fill("—"));
          assert.deepEqual(v.cells("服務貢獻"), Array(4).fill("不可計算"));
          snapshot.records = allCosts;
          v.button("重新核對成本").click();
          await until(() => ready() && open());
          open().click();
          await until(drill);
        }
        assert.equal(drill().rows.length, amount === "diagnostic" ? 4 : 3);
        assert.match(drill().textContent, /313\.33 \/ 2.*labor-v7/);
        assert.equal(v.cells("總服務成本")[0], "800.01");
        assert.equal(v.cells("服務貢獻")[0], "4,999.99");
      });
    }
  }
}

function assertDisputed(v, recognized = "5,800") {
  assert.ok(v.button("重新核對成本"), v.find(".analytics-drill tbody")?.textContent);
  assert.ok(!v.find(".analytics-drill tbody"));
  assert.equal(v.cells("已認列收入")[0], recognized);
  assert.deepEqual(v.cells("總服務成本"), Array(4).fill("—"));
  assert.deepEqual(v.cells("服務貢獻"), Array(4).fill("不可計算"));
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const scenario of ["groups", "page", "zero", "partial", "both"]) {
    for (const late of scenario === "groups" ? [false] : [false, true]) {
      test(route + " parent subset " + scenario + ", late finance " + late, async t => {
        const snapshot = structuredClone(finance.otherVersion);
        const metric = snapshot.overview.metrics.find(row => row.id === "service_cost_per_customer");
        const valid = scenario === "both" || scenario === "partial";
        Object.assign(metric, { state: "complete", denominator: "5",
          numerator: valid ? "800.01" : scenario === "zero" ? "0" : "800",
          value: valid ? "160.002" : scenario === "zero" ? "0" : "160" });
        if (scenario !== "groups" && scenario !== "both") metric.groups = [];
        snapshot.records = structuredClone(allCosts);
        if (scenario === "partial") snapshot.records.records.pop();
        const gate = Promise.withResolvers();
        if (late) snapshot.waitForFinance = gate.promise;
        const v = await mount(t, statement(), route, [], snapshot);
        const ready = () => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800";
        const drill = () => v.find(".analytics-drill tbody");
        const open = () => v.button("查看每戶服務成本來源");
        if (scenario !== "groups") {
          await until(() => open() && (late || ready()));
          open().click();
          if (late) await until(drill);
        }
        gate.resolve();
        await until(() => ready() && (scenario === "groups" || drill() || v.button("重新核對成本")));
        if (!valid) {
          assertDisputed(v);
          assert.doesNotMatch(v.find(".analytics table").textContent, /160 元|\b0 元/);
          Object.assign(metric, { numerator: "800.01", value: "160.002" });
          v.button("重新核對成本").click();
          await until(() => ready() && open());
          open().click();
          await until(drill);
        }
        assert.equal(drill().rows.length, snapshot.records.records.length);
        assert.match(v.find(".analytics table").textContent, /160\.002 元/);
        assert.equal(v.cells("服務貢獻")[0], "4,999.99");
      });
    }
  }

  for (const gap of ["duplicate", "missing"]) {
    for (const evidence of ["both", "group", "statement", "diagnostic"]) {
      for (const late of [false, true]) {
        test(route + " gap chain " + gap + " " + evidence + ", late finance " + late, async t => {
          const snapshot = structuredClone(finance.otherVersion);
          const data = snapshot.economics;
          if (gap === "duplicate") data.allocations.push(structuredClone(data.allocations[0]));
          else data.allocations = data.allocations.filter(row => row.category !== "labor");
          if (evidence === "group") data.chains.find(row => row.id === "guided_member").total_cost = null;
          if (evidence === "statement") {
            const metric = snapshot.overview.metrics.find(row => row.id === "service_cost_per_customer");
            Object.assign(metric.groups.find(row => row.key === "guided_member"),
              { state: "unavailable", numerator: null, denominator: "0", value: null });
          }
          const page = snapshot.records;
          page.records.push({ ...structuredClone(page.records[0]), id: "extra",
            state: evidence === "diagnostic" ? "diagnostic" : "observed" });
          page.total++;
          const gate = Promise.withResolvers();
          if (late) snapshot.waitForFinance = gate.promise;
          const v = await mount(t, statement(), route, [], snapshot);
          const open = () => [...v.window.document.querySelectorAll(".analytics li")]
            .find(li => li.textContent.includes("guided_member"))?.querySelector("button");
          const ready = () => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800";
          const drill = () => v.find(".analytics-drill tbody");
          await until(() => open() && (late || ready()));
          open().click();
          if (late) await until(drill);
          gate.resolve();
          await until(() => ready() && (drill() || v.button("重新核對成本")));
          const reason = gap === "duplicate" ? /分攤來源重複/ : /成本缺類/;
          if (evidence !== "diagnostic") {
            assertDisputed(v);
            assert.match(v.find(".analytics").textContent, reason);
            snapshot.records = finance.otherVersion.records;
            v.button("重新核對成本").click();
            await until(() => ready() && open());
            open().click();
            await until(drill);
          }
          assert.equal(drill().rows.length, evidence === "diagnostic" ? 2 : 1);
          assert.match(drill().textContent, /313\.33 \/ 2.*labor-v7/);
          assert.match(v.find(".analytics-economics").textContent, reason);
        });
      }
    }
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const [value, denominator, valid, late = false] of [
    ["2497.5", "2", false], ["2497.5", "2", false, true], ["0", "2", false], ["156.66", "2", false],
    ["104.443333", "3", true], ["104.443334", "3", false],
    ["2.447891", "128", true], ["4.895781", "64", true],
    ["9.791562", "32", true], ["9.791563", "32", false],
  ]) {
    test(route + " unit cost group " + value + ", late " + late, async t => {
      const snapshot = structuredClone(finance.otherVersion);
      const metric = snapshot.overview.metrics.find(m => m.id === "service_cost_per_customer");
      const guided = metric.groups.find(g => g.key === "guided_member");
      Object.assign(guided, { value, denominator });
      const gate = Promise.withResolvers();
      if (late) snapshot.waitForFinance = gate.promise;
      const v = await mount(t, statement(), route, [], snapshot);
      const ready = () => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800";
      const group = () => [...v.window.document.querySelectorAll(".analytics-table li")]
        .find(li => li.textContent.startsWith("guided_member"));
      if (late) {
        await until(() => group()?.querySelector("button"));
        group().querySelector("button").click();
        await until(() => v.find(".analytics-drill tbody"));
      }
      gate.resolve();
      await until(ready);
      if (!valid) {
        assertDisputed(v);
        assert.match(group().textContent, /成本來源不一致/);
        Object.assign(guided, { value: "156.665", denominator: "2" });
        v.button("重新核對成本").click();
        await until(() => ready() && group()?.querySelector("button"));
        group().querySelector("button").click();
        await until(() => v.find(".analytics-drill tbody"));
        assert.match(v.find(".analytics-drill tbody").textContent, /313\.33 \/ 2/);
      }
      assert.equal(group().querySelector("strong").textContent, guided.value + " 元");
      assert.equal(v.cells("服務貢獻")[0], "4,999.99");
    });
  }

  test(route + " unit cost parent wrong quotient", async t => {
    const snapshot = structuredClone(finance.otherVersion);
    const metric = snapshot.overview.metrics.find(m => m.id === "service_cost_per_customer");
    Object.assign(metric, { state: "complete", groups: [], numerator: "800.01", denominator: "5", value: "999" });
    const v = await mount(t, statement(), route, [], snapshot);
    await until(() => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800");
    assertDisputed(v);
    assert.doesNotMatch(v.find(".analytics-table").textContent, /999 元/);
  });

  for (const field of ["numerator", "denominator", "value", "both", "zero denominator", "fractional denominator"]) {
    test(route + " unit cost missing " + field, async t => {
      const snapshot = structuredClone(finance.otherVersion);
      const metric = snapshot.overview.metrics.find(m => m.id === "service_cost_per_customer");
      const guided = metric.groups.find(g => g.key === "guided_member");
      if (field === "both") {
        guided.numerator = guided.value = null;
        const chain = snapshot.economics.chains.find(c => c.id === guided.key);
        chain.total_cost = chain.contribution = null;
      } else if (field === "zero denominator") guided.denominator = "0";
      else if (field === "fractional denominator") guided.denominator = "0.5";
      else guided[field] = null;
      const v = await mount(t, statement(), route, [], snapshot);
      await until(() => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800");
      const row = [...v.window.document.querySelectorAll(".analytics-table li")]
        .find(li => li.textContent.startsWith("guided_member"));
      assert.equal(row.querySelector("strong").textContent, "不可計算");
      row.querySelector("button").click();
      await until(() => v.find(".analytics-drill tbody") || v.button("重新核對成本"));
      assert.ok(v.find(".analytics-drill tbody"));
      assert.deepEqual(v.cells("總服務成本"), ["800.01", "248.35", "238.33", field === "both" ? "—" : "313.33"]);
      assert.equal(v.cells("服務貢獻")[0], "4,999.99");
    });
  }

  for (const shape of ["parent", "omitted", "zero", "missing with zero"]) {
    test(route + " unit cost evidence " + shape, async t => {
      const data = statement();
      const metric = costMetric(null, "2497.5");
      if (shape === "parent") {
        const { key, ...summary } = metric.groups[0];
        Object.assign(metric, summary, { groups: [] });
      } else if (shape === "omitted") {
        metric.observations = metric.groups[0].observations = 2;
        missingRevenue(data);
        data.chains.shift();
        data.cost_totals = costs(null);
        data.total_cost = null;
        for (const chain of data.chains) Object.assign(chain, { costs: costs(null), total_cost: null });
      } else {
        Object.assign(metric.groups[0], { key: chains[1], value: null });
        if (shape === "zero") Object.assign(metric.groups[0], { numerator: "0", value: "0" });
      }
      const v = await mount(t, data, route, [metric]);
      const table = v.find(".analytics-table").textContent;
      assert.doesNotMatch(table, /2,497\.5 元/);
      assert.match(table, shape === "zero" ? /0 元/ : /不可計算/);
      assert.ok(!v.button("重新核對成本"));
      if (shape !== "omitted") {
        assert.deepEqual(v.cells("總服務成本"), ["50", "50", "0", "0"]);
        assert.equal(v.cells("服務貢獻")[0], "-50");
      }
    });
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const scenario of ["summary", "record", "whole", "parent groups", "parent page",
    "equal", "thirds", "both views", "partial page", "diagnostic", "missing"]) {
    for (const late of scenario === "parent groups" ? [false] : [false, true]) {
      test(route + " customer counts " + scenario + ", late finance " + late, async t => {
        const snapshot = structuredClone(finance.otherVersion);
        const metric = snapshot.overview.metrics.find(m => m.id === "service_cost_per_customer");
        const guided = metric.groups.find(g => g.key === "guided_member");
        const parent = ["parent groups", "parent page", "both views", "partial page", "diagnostic"].includes(scenario);
        const whole = parent || scenario === "whole";
        if (whole) snapshot.records = structuredClone(allCosts);
        const page = snapshot.records;
        const record = page.records.find(r => r.group === guided.key);
        if (parent) {
          Object.assign(metric, { state: "complete", numerator: "800.01", denominator: "5", value: "160.002" });
          if (scenario.startsWith("parent")) Object.assign(metric, { denominator: "1", value: "800.01" });
          if (scenario === "parent page" || scenario === "partial page") metric.groups = [];
        }
        if (scenario === "partial page") page.records.pop();
        if (scenario === "diagnostic") {
          page.records.push({ ...record, id: "extra", state: "diagnostic", denominator: "9" });
          page.total++;
        }
        if (scenario === "summary") Object.assign(guided, { denominator: "1", value: "313.33" });
        if (scenario === "equal") guided.denominator = "2.000000";
        if (scenario === "missing") guided.denominator = null;
        if (scenario === "thirds") Object.assign(guided, { denominator: "3", value: "104.443333" });
        if (["record", "whole", "thirds"].includes(scenario)) record.denominator = "3";

        const gate = Promise.withResolvers();
        if (late) snapshot.waitForFinance = gate.promise;
        const v = await mount(t, statement(), route, [], snapshot);
        const ready = () => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800";
        const drill = () => v.find(".analytics-drill tbody");
        const open = () => whole ? v.button("查看每戶服務成本來源")
          : [...v.window.document.querySelectorAll(".analytics-table li")]
            .find(li => li.textContent.startsWith("guided_member"))?.querySelector("button");
        if (scenario !== "parent groups") {
          await until(() => open() && (late || ready()));
          open().click();
          if (late) await until(drill);
        }
        gate.resolve();
        await until(() => ready() && (scenario === "parent groups" || drill() || v.button("重新核對成本")));
        if (["summary", "record", "whole", "parent groups", "parent page"].includes(scenario)) {
          assertDisputed(v);
          assert.match(v.find(".analytics").textContent, /成本來源不一致/);
          assert.doesNotMatch(v.find(".analytics-table").textContent, /(?:313\.33|156\.665|800\.01) 元/);
          Object.assign(guided, { denominator: "2", value: "156.665" });
          record.denominator = "2";
          if (parent) Object.assign(metric, { denominator: "5", value: "160.002" });
          v.button("重新核對成本").click();
          await until(() => ready() && open());
          open().click();
          await until(drill);
        }
        assert.equal(drill().rows.length, page.records.length);
        assert.match(drill().textContent, scenario === "thirds" ? /313\.33 \/ 3/ : /313\.33 \/ 2/);
        const table = v.find(".analytics-table").textContent;
        if (scenario === "missing") assert.doesNotMatch(table, /156\.665 元/);
        else assert.match(table, parent ? /160\.002 元/ : scenario === "thirds" ? /104\.443333 元/ : /156\.665 元/);
        assert.equal(v.cells("總服務成本")[0], "800.01");
        assert.equal(v.cells("服務貢獻")[0], "4,999.99");
      });
    }
  }
}

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const observations of [1, 2, null]) {
    const cases = ["zero duplicate", "zero single", "zero diagnostic"];
    if (observations !== 1) cases.push("record", "whole", "partial");
    for (const scenario of cases) {
      for (const late of [false, true]) {
        test(`${route} group count limit ${scenario}, observations ${observations}, late finance ${late}`, async t => {
          const snapshot = structuredClone(finance.otherVersion);
          const metric = snapshot.overview.metrics.find(m => m.id === "service_cost_per_customer");
          const guided = metric.groups.find(g => g.key === "guided_member");
          const zero = scenario.startsWith("zero");
          const whole = scenario === "whole";
          if (whole) snapshot.records = structuredClone(allCosts);
          const page = snapshot.records;
          const record = page.records.find(r => r.group === guided.key);
          guided.observations = observations;
          metric.observations = zero || observations === null ? observations : observations + 2;
          if (zero) {
            const data = statement();
            for (const row of [...data.entries, ...data.allocations]) row.source.at = snapshot.economics.period.as_of;
            Object.assign(snapshot.economics, data);
            metric.groups = [guided];
            guided.numerator = guided.value = record.numerator = "0";
            record.sources = record.sources.filter(ref => ref.resource === "active_service_customer");
            assert.ok(record.sources.length);
            if (scenario !== "zero single") {
              page.records.push({ ...structuredClone(record), id: "extra",
                state: scenario === "zero diagnostic" ? "diagnostic" : "observed" });
              page.total++;
            }
          } else record.denominator = scenario === "partial" ? "1" : "3";

          const gate = Promise.withResolvers();
          if (late) snapshot.waitForFinance = gate.promise;
          const v = await mount(t, statement(), route, [], snapshot);
          const ready = () => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === (zero ? "0" : "5,800");
          const drill = () => v.find(".analytics-drill tbody");
          const open = () => whole ? v.button("查看每戶服務成本來源")
            : [...v.window.document.querySelectorAll(".analytics-table li")]
              .find(li => li.textContent.startsWith("guided_member"))?.querySelector("button");
          await until(() => open() && (late || ready()));
          open().click();
          if (late) await until(drill);
          gate.resolve();
          await until(() => ready() && (drill() || v.button("重新核對成本")));
          if (["record", "whole", "zero duplicate"].includes(scenario)) {
            assertDisputed(v, zero ? "0" : "5,800");
            assert.match(v.find(".analytics").textContent, /成本來源不一致/);
            if (zero) {
              page.records.pop();
              page.total--;
            } else record.denominator = "2";
            v.button("重新核對成本").click();
            await until(() => ready() && open());
            open().click();
            await until(drill);
          }
          assert.ok(!v.button("重新核對成本"));
          assert.equal(drill().rows.length, page.records.length);
          assert.match(drill().textContent, zero ? /0 \/ 2/ : scenario === "partial" ? /313\.33 \/ 1/ : /313\.33 \/ 2/);
          assert.match(v.find(".analytics-table").textContent, zero ? /0 元/ : /156\.665 元/);
          assert.equal(v.cells("總服務成本")[0], zero ? "50" : "800.01");
          assert.equal(v.cells("服務貢獻")[0], zero ? "-50" : "4,999.99");
        });
      }
    }
  }
}

// Split only the input samples. The service computes group counts before
// filtering detail roles, so an authorized page can be shorter than its group.
const splitCosts = JSON.parse(execFileSync("python3", ["-c", `
import json
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from modules.analytics.mock_facts import MockFacts
from modules.analytics.service import AnalyticsService
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_analytics import QUERY

class Split(MockFacts):
    def metric(self, tenant, identifier, period, principal):
        data = super().metric(tenant, identifier, period, principal)
        if identifier != "service_cost_per_customer":
            return data
        r = next(row for row in data.samples if row.group == "guided_member")
        e = r.evidence
        a = replace(r, id="guided-a", numerator=Decimal("165"), denominator=Decimal(1),
                    evidence=(e[0], e[2], e[3]))
        b = replace(r, id="guided-b", numerator=Decimal("148.33"), denominator=Decimal(1),
                    evidence=(e[1], *e[4:]))
        if scenario in ("subset", "subset gap"):
            b = replace(b, detail_roles=frozenset({"service_supervisor"}))
        return replace(data, samples=(*(row for row in data.samples if row != r), a, b),
                       gaps=("同期有效服務戶待核對。",) if scenario in ("gap", "subset gap") else ())

p = PERSONAS_BY_KEY["finance-operator"].principal()
facts = Split(str(p.tenant_id))
service = AnalyticsService(facts, facts, clock=lambda: datetime.fromisoformat("2026-12-12T10:20:00.123456Z"))
args = (QUERY["period_start"], QUERY["period_end"], QUERY["mode"], None)
results = {}
for scenario in ("full", "subset", "gap", "subset gap"):
    results[scenario] = dict(overview=service.view(p, *args), economics=service.economics(p, *args),
        **{key: service.records(p, "service_cost_per_customer", *args, group, 0, 20)
           for key, group in (("group", "guided_member"), ("whole", None))})
print(json.dumps(results))
`], { env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, encoding: "utf8" }));

for (const route of ["/crm/funnel", "/finance/revenue"]) {
  for (const scope of ["group", "whole"]) {
    for (const late of [false, true]) {
      for (const scenario of [
        "full", "subset", "gap", "over", "under", "single over", "single under",
        "subset unknown", "subset unknown over", "subset both unknown", "subset gap unknown",
        "subset absent", "subset absent over",
        "unknown under", "single unknown under", "absent under", "single absent under",
      ]) {
        const absent = scenario.includes("absent");
        if (scope === "group" && (absent || scenario.endsWith("unknown under"))) continue;
        test(`${route} split costs ${scenario}, ${scope}, late finance ${late}`, async t => {
          const single = scenario.startsWith("single");
          const subset = scenario.startsWith("subset");
          const gap = scenario.includes("gap");
          const data = subset ? splitCosts[gap ? "subset gap" : "subset"] : splitCosts[scenario] ?? splitCosts.full;
          const snapshot = single ? structuredClone(finance.otherVersion)
            : { overview: structuredClone(data.overview), economics: data.economics, records: structuredClone(data[scope]) };
          if (single && scope === "whole") snapshot.records = structuredClone(allCosts);
          const metric = snapshot.overview.metrics.find(row => row.id === "service_cost_per_customer");
          if (absent) metric.groups = metric.groups.filter(row => row.key !== "guided_member");
          if (scenario.includes("unknown")) {
            metric.groups.find(row => row.key === "guided_member").observations = null;
            if (gap || scenario.includes("both")) metric.observations = null;
          }
          const guided = snapshot.records.records.filter(row => row.group === "guided_member");
          assert.equal(guided.length, single || subset ? 1 : 2);
          const first = guided[0];
          const original = first.numerator;
          if (scenario.endsWith("over")) first.numerator = single || subset ? "313.34" : "165.01";
          if (scenario.endsWith("under")) first.numerator = single ? "313.32" : "164.99";
          const gate = Promise.withResolvers();
          if (late) snapshot.waitForFinance = gate.promise;
          const v = await mount(t, statement(), route, [], snapshot);
          const ready = () => v.find(".analytics-economics table") && v.cells("已認列收入")[0] === "5,800";
          const drill = () => v.find(".analytics-drill tbody");
          const open = () => scope === "whole" ? v.button("查看每戶服務成本來源")
            : [...v.window.document.querySelectorAll(".analytics-table li")]
              .find(li => li.textContent.startsWith("guided_member"))?.querySelector("button");
          await until(() => open() && (late || ready()));
          open().click();
          if (late) await until(drill);
          gate.resolve();
          await until(() => ready() && (drill() || v.button("重新核對成本")));
          if (first.numerator !== original) {
            assertDisputed(v);
            assert.match(v.find(".analytics").textContent, /成本來源不一致/);
            first.numerator = original;
            v.button("重新核對成本").click();
            await until(() => ready() && open());
            open().click();
            await until(() => drill() || v.button("重新核對成本"));
          }
          assert.ok(!v.button("重新核對成本"), "valid detail was rejected");
          assert.equal(drill().rows.length, snapshot.records.records.length);
          assert.match(drill().textContent, single ? /313\.33 \/ 2/ : /165 \/ 1/);
          if (subset) assert.doesNotMatch(drill().textContent, /148\.33 \/ 1/);
          else if (!single) assert.match(drill().textContent, /148\.33 \/ 1/);
          if (!absent) assert.match(v.find(".analytics-table").textContent, gap ? /同期有效服務戶待核對/ : /156\.665 元/);
          assert.equal(v.cells("總服務成本")[0], "800.01");
          assert.equal(v.cells("服務貢獻")[0], "4,999.99");
        });
      }
    }
  }
}
