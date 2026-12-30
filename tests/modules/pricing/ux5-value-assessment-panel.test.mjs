import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { delimiter } from "node:path";
import { createRequire } from "node:module";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const [bundle] = await require("vite").build({
  root: fileURLToPath(admin), configFile: false, logLevel: "error",
  build: {
    write: false, lib: { entry: "src/features/pricing/ValueAssessmentPanel.tsx", formats: ["cjs"] },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const compiled = {};
Function("require", "exports", bundle.output.find(item => item.type === "chunk").code)(require, compiled);
const { ValueAssessmentPanel } = compiled;

const fixtures = JSON.parse(execFileSync("python3", ["-c", `
import json
from dataclasses import asdict, replace
from decimal import Decimal
from modules.pricing.assessment import Cost, assess
from test_ux5_value_assessment import ORIGINAL, PROPOSAL, EVIDENCE

def run(original=ORIGINAL, proposal=PROPOSAL, evidence=EVIDENCE):
    return asdict(assess(original=original, proposal=proposal, evidence=evidence, policy_version="draft-v3"))

low = replace(PROPOSAL, fixed_fee=Decimal("200.000001"), retention_probability=Decimal("0.5"))
high = replace(low, retention_probability=Decimal("0.5" + "0"*118 + "1"))
mixed = replace(PROPOSAL, costs=PROPOSAL.costs + (Cost("prior", "already_weighted", Decimal("0.000000")),))
missing = replace(PROPOSAL, fixed_fee=None, retention_probability=None, allocation_basis=None,
                  costs=(Cost("outreach", "contact", None),))
print(json.dumps(dict(normal=run(proposal=mixed), tiny=run(high, low), missing=run(proposal=missing),
    restricted=run(evidence=replace(EVIDENCE, purpose="other")),
    pool=run(evidence=replace(EVIDENCE, source="pool")), equal=run(ORIGINAL, ORIGINAL)),
    default=lambda v: format(v, "f") if isinstance(v, Decimal) else v.isoformat()))
`], {
  cwd: new URL("../../../", import.meta.url),
  env: { ...process.env, PYTHONPATH: [".", "apps/api/src", "tests/modules/pricing", process.env.PYTHONPATH]
    .filter(Boolean).join(delimiter) },
  encoding: "utf8",
}));

const authorized = (scope, result = fixtures.normal) =>
  ({ ...scope, kind: "authorized", result, sourceVersion: "source-v1" });

async function mount(t, read) {
  const node = document.querySelector("main");
  const root = createRoot(node);
  t.after(() => act(async () => root.unmount()));
  let host = { caseId: "case-a", identityScope: "org-a/user-a/session-a", revision: "v1", allowed: true, read };
  async function update(change) {
    host = { ...host, ...change };
    await act(async () => root.render(createElement(ValueAssessmentPanel, host)));
  }
  await update({});
  return { node, update, text: () => node.textContent, button: () => node.querySelector("button") };
}

test("assess → read-only scenarios, classified costs and policy boundary", async t => {
  const ui = await mount(t, async scope => authorized(scope));
  for (const [title, data] of [["原方案", fixtures.normal.original], ["提案", fixtures.normal.proposal]]) {
    const text = ui.node.querySelector('[aria-label="' + title + '"]').textContent;
    for (const value of ["2027-01-01 至 2028-01-01（不含迄日）", data.scenario.assumptions_version,
      "固定費" + data.scenario.fixed_fee + " TWD", "留存機率" + data.scenario.retention_probability,
      "續約履約成本（service）200", "接洽成本（outreach）30", "共同固定成本分攤（research）15",
      "其他無條件成本（admin）5", data.scenario.allocation_basis, "預期貢獻" + data.expected_contribution]) {
      assert.ok(text.includes(value), value);
    }
  }
  assert.match(ui.text(), /已加權履約成本（prior）0.000000 TWD/);
  assert.match(ui.text(), /draft-v3.*政策尚未核定.*僅供內部試算/);
  assert.match(ui.text(), /來源已驗證.*商業評估.*2026-12-01T00:00:00\+00:00.*source-v1/);
  assert.match(ui.text(), /-220.000000 TWD · 預期效益下降/);
  assert.equal(ui.node.querySelectorAll("button,input,a,form,select,textarea").length, 0);
});

test("a trial and the terms on file are told apart, whatever their amounts", async t => {
  const ui = await mount(t, async scope => authorized(scope));
  const { start, end, currency, fixed_fee: fee } = fixtures.normal.proposal.scenario;
  await ui.update({ offers: [{ label: "報價條件版 1", amount: "48000.00", currency, start, end },
    { label: "待送核條件版 2", amount: fee + (fee.includes(".") ? "0" : ".00"), currency, start, end }] });
  const text = ui.node.querySelector('[aria-label="試算與報價版本"]').textContent;
  assert.match(text, /只供內部比較，不會改變報價/);
  assert.match(text, /報價條件版 1 48000\.00 TWD.*與試算提案不同，這份試算不能當作此版本的評估依據/);
  assert.match(text, /待送核條件版 2.*與試算提案一致/);
});

test("last decimal digit survives cancellation and explicit zero is known", async t => {
  const ui = await mount(t, async scope => authorized(scope, fixtures[scope.caseId] ?? fixtures.tiny));
  assert.equal(fixtures.tiny.delta, "-0." + "0".repeat(125) + "1");
  for (const value of [fixtures.tiny.original.scenario.retention_probability,
    fixtures.tiny.original.expected_contribution, fixtures.tiny.proposal.expected_contribution, fixtures.tiny.delta]) {
    assert.ok(ui.text().includes(value));
  }
  assert.match(ui.text(), /預期效益下降/);
  await ui.update({ caseId: "equal" });
  assert.match(ui.text(), /提案減原方案）：0.0 TWD/);
  assert.doesNotMatch(ui.text(), /下降/);
});

test("gaps, restricted use, unverified source and absent snapshot stay distinct", async t => {
  const ui = await mount(t, async scope => {
    if (scope.caseId === "empty") return { kind: "unknown" };
    if (scope.caseId === "absent") return { ...authorized(scope, { ...fixtures.normal, evidence: null }), sourceVersion: null };
    return authorized(scope, fixtures[scope.caseId] ?? fixtures.missing);
  });
  assert.match(ui.text(), /固定費未知留存機率未知.*分攤依據未知.*接洽成本（outreach）未知預期貢獻未知.*缺少.*履約成本.*共同固定成本分攤/);
  assert.match(ui.text(), /提案減原方案）：未知/);
  await ui.update({ caseId: "restricted" });
  assert.match(ui.text(), /用途受限.*客戶實際投資結果：未知/);
  await ui.update({ caseId: "pool" });
  assert.match(ui.text(), /投資池.*實績來源未知/);
  assert.doesNotMatch(ui.text(), /用途受限/);
  await ui.update({ caseId: "absent" });
  assert.match(ui.text(), /來源時點：未知 · 來源版本：未知/);
  await ui.update({ caseId: "empty" });
  assert.match(ui.text(), /來源未知/);
  assert.doesNotMatch(ui.text(), /TWD/);
});

test("failure retries only the read, malformed projections fail closed", async t => {
  let calls = 0;
  const ui = await mount(t, async scope => {
    calls++;
    if (calls === 1) throw Error("private");
    if (calls === 2) return authorized(scope, { ...fixtures.normal, delta: -220 });
    return authorized(scope);
  });
  for (let i = 1; i <= 2; i++) {
    assert.match(ui.text(), /載入失敗/);
    assert.doesNotMatch(ui.text(), /private|TWD/);
    assert.equal(calls, i);
    await act(async () => ui.button().click());
  }
  assert.equal(calls, 3);
  assert.match(ui.text(), /TWD/);
});

test("case, session and access changes discard late replies even when the host ignores abort", async t => {
  const pending = [];
  const ui = await mount(t, (scope, signal) => new Promise(resolve =>
    pending.push({ signal, finish: reply => resolve(reply ?? authorized(scope)) })));
  assert.match(ui.text(), /載入中/);
  await act(async () => pending[0].finish());
  assert.match(ui.text(), /TWD/);
  await ui.update({ caseId: "case-b" });
  assert.doesNotMatch(ui.text(), /TWD/);
  await ui.update({ identityScope: "org-b/user-b/session-b" });
  assert.ok(pending[1].signal.aborted);
  await act(async () => pending[2].finish({ kind: "denied" }));
  await act(async () => pending[1].finish());
  await ui.update({ read: async scope => authorized(scope) });
  assert.match(ui.text(), /需要授權/);
  assert.doesNotMatch(ui.text(), /TWD/);
  assert.equal(ui.button(), null);
  await ui.update({ revision: "v2" });
  assert.match(ui.text(), /TWD/);
  await ui.update({ allowed: false });
  assert.doesNotMatch(ui.text(), /TWD/);
  await ui.update({ allowed: true, read: scope => new Promise(resolve =>
    pending.push({ finish: () => resolve(authorized(scope)) })) });
  await ui.update({ allowed: false });
  await act(async () => pending[3].finish());
  assert.match(ui.text(), /需要授權/);
  await ui.update({ allowed: true, read: async scope => authorized({ ...scope, caseId: "wrong" }) });
  assert.match(ui.text(), /需要授權/);
  assert.doesNotMatch(ui.text(), /TWD/);
});

test("identity change clears visible data and rejects mismatched identity or revision", async t => {
  let finish;
  const ui = await mount(t, async scope => {
    if (scope.identityScope === "next") return new Promise(resolve => {
      finish = () => resolve(authorized({ ...scope, identityScope: "previous" }));
    });
    return authorized(scope.revision === "v1" ? scope : { ...scope, revision: "v1" });
  });
  assert.match(ui.text(), /TWD/);
  await ui.update({ identityScope: "next" });
  assert.match(ui.text(), /載入中/);
  assert.doesNotMatch(ui.text(), /TWD/);
  await act(async () => finish());
  assert.match(ui.text(), /需要授權/);
  await ui.update({ identityScope: "other", revision: "v2" });
  assert.match(ui.text(), /需要授權/);
  assert.doesNotMatch(ui.text(), /TWD/);
});

test("incompatible terms and invalid provenance cannot render a comparison", async t => {
  const { normal } = fixtures;
  const changeTerms = patch => ({ ...normal, proposal: { ...normal.proposal,
    scenario: { ...normal.proposal.scenario, ...patch } } });
  const bad = [changeTerms({ currency: "USD" }), changeTerms({ end: "2029-01-01" }),
    changeTerms({ retention_probability: "1.001" }), changeTerms({ fixed_fee: 1200 }),
    { ...normal, evidence: { ...normal.evidence, as_of: "2027-01-01T00:00:00" } },
    { ...normal, mode: "approved" }];
  let index = 0;
  const ui = await mount(t, async scope => authorized(scope, bad[index++]));
  for (let i = 0; i < bad.length; i++) {
    if (i) await act(async () => ui.button().click());
    assert.match(ui.text(), /載入失敗/);
    assert.doesNotMatch(ui.text(), /TWD|USD/);
  }
});
