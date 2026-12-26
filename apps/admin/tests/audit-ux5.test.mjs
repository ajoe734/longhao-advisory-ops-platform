import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>", { url: "http://127.0.0.1/admin/" });
Object.defineProperty(window, "innerWidth", { value: 1440, configurable: true });
Object.defineProperty(window, "innerHeight", { value: 900, configurable: true });
const { document } = window;
Object.assign(globalThis, { window, document, FormData: window.FormData, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const React = require("react");
const { act, createElement } = React;
const { createRoot } = require("react-dom/client");

const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.audit-ux5-ui-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: {
        workbench: "src/features/audit/Workbench.tsx",
        plan: "src/features/audit/Plan.tsx",
        api: "src/features/audit/api.ts",
      },
      formats: ["cjs"], fileName: (_, name) => name + ".cjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { AuditWorkbench } = require(join(outDir, "workbench.cjs"));
const { PlanDetail } = require(join(outDir, "plan.cjs"));
const { AuditApi } = require(join(outDir, "api.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const time = "2028-03-02T01:00:00Z";
const hashA = "a".repeat(64);
const hashB = "b".repeat(64);
const hashC = "c".repeat(64);
const owners = [{ id: id(5), label: "合成財會承辦", responsible_unit: "finance" }];

const sample = {
  id: id(9),
  source: {
    id: id(10), aggregate_type: "research_report", aggregate_id: id(6),
    occurred_at: time, action: "m07.publish", outcome: "success", classification: "internal",
  },
  source_sha256: hashC, selection_reason: "合成選樣", captured_by: id(2), captured_at: time, collection_minutes: 5,
};
const planning = { legal_entity: "合成法人", sampling_method: "核定抽樣", resources: "查核組", schedule: "分期查核", exclusion_reason: "無排除" };
const makePlan = (overrides = {}) => ({
  id: id(1), tenant_id: id(4), version: 1, title: "UX5 年度稽核計畫", kind: "annual", state: "draft",
  lead_id: id(2), reviewer_id: id(3), objective: "核對跨流程控制", period_start: "2028-01-01", period_end: "2028-04-01",
  scopes: [{ aggregate_type: "research_report", aggregate_id: id(6) }], scope_sha256: hashA, created_at: time,
  ...planning, policy_status: "TBD", allowed_actions: [], approval: null,
  samples: [], workpapers: [], findings: [], evidence_pack: null, report: null, ...overrides,
});

const jsonResponse = (body, status = 200, headers = {}) => new Response(JSON.stringify(body), {
  status, headers: { "Content-Type": "application/json", ...headers },
});

async function mount(element) {
  const container = document.createElement("div");
  document.body.append(container);
  const view = createRoot(container);
  await act(async () => view.render(element));
  return {
    container,
    text: () => container.textContent ?? "",
    unmount: async () => { await act(async () => view.unmount()); container.remove(); },
  };
}

const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });
const findButton = (rootEl, text) => [...rootEl.querySelectorAll("button")].find(b => b.textContent?.trim() === text);
const click = async (el) => act(async () => { el.click(); });

test("1440x900 viewport renders S20.1, S20.2, S20.3 mode tabs and dedicated status badges", async () => {
  assert.equal(window.innerWidth, 1440);
  assert.equal(window.innerHeight, 900);
  const api = new AuditApi(async () => jsonResponse({}));

  const draft = makePlan({ state: "draft", allowed_actions: ["approve_audit_plan"] });
  const v1 = await mount(createElement(PlanDetail, { api, plan: draft, owners, onSave: () => {} }));
  try {
    assert.match(v1.text(), /S20\.1：計畫待核定/);
    assert.ok(findButton(v1.container, "S20.1 年度稽核計畫與抽樣"));
    assert.ok(findButton(v1.container, "S20.2 查核底稿與證據索引"));
    assert.ok(findButton(v1.container, "S20.3 缺失改善、獨立複查與報告"));
    assert.ok(findButton(v1.container, "退回修正計畫"));

    await click(findButton(v1.container, "S20.2 查核底稿與證據索引"));
    assert.match(v1.text(), /受限證據限目的調閱申請/);
    assert.doesNotMatch(v1.text(), /核定期間與主體/);
  } finally {
    await v1.unmount();
  }

  const gapPlan = makePlan({
    version: 3, state: "fieldwork",
    population_gaps: [{
      id: id(30), at: time, actor_id: id(2), code: "AUDIT_POPULATION_OUTCOME_GAP",
      missing_outcomes: ["failed"], outcome_counts: { success: 1 },
      source_version: "ledger-1", note: "缺失敗紀錄", sha256: hashB,
    }],
    access_requests: [{
      id: id(31), applicant_id: id(2), at: time, purpose: "internal_audit", scope: "restricted_aml",
      reason: "查核 AML", state: "pending", sha256: hashC, decision: null,
    }],
    findings: [{
      id: id(40), workpaper_id: id(11), title: "再發控制缺失", description: "說明", severity: "critical",
      due_on: "2028-02-01", responsible_unit: "finance", owner_id: id(5), state: "open",
      related_finding_id: id(39), original_overdue: true, submissions: [], reviews: [],
      created_at: time, created_by: id(2),
    }],
  });
  const v2 = await mount(createElement(PlanDetail, { api, plan: gapPlan, owners, onSave: () => {} }));
  try {
    assert.match(v2.text(), /S20\.1：母體不全/);
    assert.match(v2.text(), /S20\.2：調閱權限不足/);
    assert.match(v2.text(), /S20\.3：已結案後再發/);
    assert.match(v2.text(), /研究報告/);
  } finally {
    await v2.unmount();
  }

  const resumed = await mount(createElement(PlanDetail, { api, plan: { ...gapPlan, samples: [sample] }, owners, onSave: () => {} }));
  try {
    assert.doesNotMatch(resumed.text(), /S20\.1：母體不全/);
  } finally {
    await resumed.unmount();
  }

  const lockedPlan = makePlan({
    version: 6, state: "reported",
    samples: [sample],
    workpapers: [{
      id: id(11), title: "缺失底稿", procedure: "查核", conclusion: "原證據缺失", sample_ids: [],
      missing_evidence: [{ kind: "research_signature", status: "not_found" }],
      created_at: time, created_by: id(2),
    }],
    evidence_pack: {
      sha256: hashA, scope_sha256: hashA, sample_ids: [sample.id], ready_at: time,
      prepared_by: id(2), collection_minutes: 5, elapsed_seconds: 12, note: "封存",
    },
    report: {
      id: id(50), issued_at: time, issued_by: id(2), scope_sha256: hashA, evidence_pack_sha256: hashA,
      report_sha256: hashB, sample_ids: [sample.id], workpaper_ids: [id(11)], finding_ids: [],
      collection_minutes: 5, elapsed_seconds: 12, note: "董事會報告",
      overdue_count: 1, extended_count: 1, on_time_closed_count: 0, on_time_rate: "0.0000",
      recurrence_count: 0, recurrence_rate: "0.0000", residual_high_risk_count: 0, policy_status: "TBD",
    },
  });
  const v3 = await mount(createElement(PlanDetail, { api, plan: lockedPlan, owners, onSave: () => {} }));
  try {
    assert.match(v3.text(), /S20\.1：樣本已鎖/);
    assert.match(v3.text(), /S20\.2：原證據缺失/);
    assert.match(v3.text(), /治理指標（政策 TBD）/);
    assert.match(v3.text(), /逾期數 1/);
    assert.match(v3.text(), /展延數 1/);
  } finally {
    await v3.unmount();
  }
});

test("AuditApi handles G2a PATCH revision, G3 population gap, G4 amendment, G7 access decision, G9 recurrence, and unknown recovery", async () => {
  const calls = [];
  let failOnce = true;
  const api = new AuditApi(async (url, init) => {
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(init.body) : null });
    if (url.endsWith(`/plans/${id(1)}`) && init?.method === "PATCH") {
      if (failOnce) { failOnce = false; throw new TypeError("network lost"); }
      return jsonResponse(makePlan({ version: 2, objective: "新目的", allowed_actions: ["revise_audit_plan"] }), 200, {
        ETag: '"2"', "Idempotency-Replayed": "true",
      });
    }
    if (url.endsWith(`/plans/${id(1)}/amendments`)) {
      return jsonResponse(makePlan({
        id: id(2), version: 1, state: "draft", supersedes_plan_id: id(1), resource_impact: "加 8 小時",
      }), 201, { ETag: '"1"', "Idempotency-Replayed": "false" });
    }
    if (url.endsWith(`/plans/${id(1)}/population-gaps`)) {
      return jsonResponse(makePlan({
        version: 3, state: "fieldwork",
        population_gaps: [{
          id: id(30), at: time, actor_id: id(2), code: "AUDIT_POPULATION_OUTCOME_GAP",
          missing_outcomes: ["failed"], outcome_counts: {}, source_version: null, note: "補母體", sha256: hashA,
        }],
      }), 201, { ETag: '"3"', "Idempotency-Replayed": "false" });
    }
    if (url.endsWith(`/plans/${id(1)}/access-requests/${id(31)}/decision`)) {
      return jsonResponse({
        plan_id: id(1), version: 4,
        access_requests: [{
          id: id(31), applicant_id: id(2), at: time, purpose: "internal_audit", scope: "restricted_aml",
          reason: "查核", state: "approve", sha256: hashA,
          decision: { decision: "approve", note: "核准", actor_id: id(9), at: time, request_sha256: hashA },
        }],
      }, 200, { ETag: '"4"', "Idempotency-Replayed": "false" });
    }
    if (url.endsWith(`/plans/${id(1)}/findings/${id(40)}/recurrence`)) {
      return jsonResponse(makePlan({
        version: 5, state: "fieldwork",
        findings: [{
          id: id(41), workpaper_id: id(11), title: "再發", description: "說明", severity: "high",
          due_on: "2028-04-01", responsible_unit: "finance", owner_id: id(5), state: "open",
          related_finding_id: id(40), submissions: [], reviews: [], created_at: time, created_by: id(2),
        }],
      }), 201, { ETag: '"5"', "Idempotency-Replayed": "false" });
    }
    return jsonResponse({ code: "AUDIT_OPERATING_PROOF_REQUIRED", detail: "缺少運作證明" }, 409);
  });

  const patchData = { title: "UX5 年度稽核計畫", objective: "新目的", reviewer_id: id(3) };
  await assert.rejects(() => api.patch(`/plans/${id(1)}`, patchData, { label: "修正計畫草案", scope: "target" }, 1), /回應遺失/);
  assert.match(api.attempts.unknown(`/plans/${id(1)}`, undefined, false), /修正計畫草案/);
  const recovered = await api.patch(`/plans/${id(1)}`, patchData, { label: "修正計畫草案", scope: "target" }, 1);
  assert.equal(recovered.version, 2);
  assert.equal(api.attempts.unknown(`/plans/${id(1)}`, undefined, false), "");

  const amended = await api.post(`/plans/${id(1)}/amendments`, { resource_impact: "加 8 小時" }, { label: "建立變更／緊急版本", scope: "target" }, 2);
  assert.equal(amended.supersedes_plan_id, id(1));

  const gapped = await api.post(`/plans/${id(1)}/population-gaps`, { note: "補母體" }, { label: "要求補足母體", scope: "target" }, 2);
  assert.equal(gapped.population_gaps[0].note, "補母體");

  const decided = await api.post(`/plans/${id(1)}/access-requests/${id(31)}/decision`, { decision: "approve", note: "核准" }, { label: "核定調閱申請", scope: "target" }, 3);
  assert.equal(decided.access_requests[0].state, "approve");

  const recurred = await api.post(`/plans/${id(1)}/findings/${id(40)}/recurrence`, { title: "再發" }, { label: "建立再發關聯缺失", scope: "target" }, 4);
  assert.equal(recurred.findings[0].related_finding_id, id(40));

  await assert.rejects(
    () => api.post(`/plans/${id(1)}/findings/${id(40)}/review`, { decision: "close" }, { label: "提交獨立複查", scope: "target" }, 5),
    /新控制運作證明/,
  );
});

test("AuditWorkbench covers common loading, empty, and error states with recovery", async () => {
  const first = Promise.withResolvers();
  let call = 0;
  const api = new AuditApi(async () => {
    call += 1;
    if (call === 1) return first.promise;
    return jsonResponse({ plans: [], assignments: [], reviewers: [], owners: [], next_cursor: null });
  });
  const view = await mount(createElement(AuditWorkbench, { api }));
  try {
    assert.match(view.text(), /載入稽核工作區中/);
    await act(async () => { first.resolve(jsonResponse({ code: "AUDIT_PROVIDER_UNAVAILABLE" }, 503)); });
    await flush();
    assert.match(view.text(), /稽核服務暫時無法使用/);
    await click(findButton(view.container, "重新載入工作區"));
    await flush();
    assert.match(view.text(), /尚無指派的計畫或改善事項/);
  } finally {
    await view.unmount();
  }
});

test("PopulationBasisPanel fetches on-demand basis and shows error recovery", async () => {
  let fail = true;
  const api = new AuditApi(async (url) => {
    if (url.endsWith("/population")) {
      if (fail) { fail = false; return jsonResponse({ code: "AUDIT_PROVIDER_UNAVAILABLE" }, 503); }
      return jsonResponse({
        plan_id: id(1), version: 6, state: "evidence_ready", policy_status: "TBD",
        population: { count: 3, source_version: "ledger-8" },
        sample_lock: { lock_version: 5, population_sha256: hashA },
        population_gaps: [],
      });
    }
    return jsonResponse({});
  });
  const view = await mount(createElement(PlanDetail, { api, plan: makePlan({ version: 6, state: "evidence_ready" }), owners, onSave: () => {} }));
  try {
    await click(findButton(view.container, "查詢母體與鎖樣依據"));
    await flush();
    assert.match(view.text(), /稽核服務暫時無法使用/);
    await click(findButton(view.container, "查詢母體與鎖樣依據"));
    await flush();
    assert.match(view.text(), /筆數 3/);
    assert.match(view.text(), /鎖樣版本 5/);
  } finally {
    await view.unmount();
  }
});

test("AuditWorkbench AssignmentPanel submits control_period_start and control_period_end with structured proof", async () => {
  const submitted = [];
  const assetId = id(77);
  const finding = {
    id: id(40), plan_id: id(1), version: 3, title: "控制期間缺失", description: "說明",
    severity: "high", due_on: "2028-04-01", responsible_unit: "finance", owner_id: id(5),
    state: "open", submissions: [], reviews: [],
  };
  const api = new AuditApi(async (url, init) => {
    if (url.endsWith("/workspace")) {
      return jsonResponse({ plans: [], assignments: [finding], reviewers: [], owners: [], next_cursor: null });
    }
    if (url.endsWith(`/plans/${id(1)}/findings/${id(40)}/extensions`)) {
      return jsonResponse({
        plan_id: id(1), version: 3, finding_id: id(40), state: "open",
        due_on: "2028-04-01", effective_due_on: "2028-04-01",
        original_overdue: false, effective_overdue: false, pending_id: null,
        extensions: [], policy_status: "TBD",
      });
    }
    if (url.endsWith(`/plans/${id(1)}/findings/${id(40)}/remediation`) && init?.method === "POST") {
      const payload = JSON.parse(init.body);
      if (payload.control_period_end === "2028-04-02") {
        return jsonResponse({ code: "AUDIT_INVALID_REQUEST",
          detail: "控制運作期間須依序填寫，限缺失建立日至提交當日（UTC）。" }, 422);
      }
      submitted.push(payload);
      return jsonResponse({
        finding: {
          ...finding, version: 4, state: "submitted",
          submissions: [{ id: id(88), actor_id: id(5), at: "2028-04-01T00:00:00Z", sha256: hashA, ...payload }],
        },
      }, 200, { ETag: '"4"', "Idempotency-Replayed": "false" });
    }
    return jsonResponse({}, 404);
  });

  const view = await mount(createElement(AuditWorkbench, { api }));
  try {
    await flush();
    const details = view.container.querySelector("details");
    assert.ok(details);
    details.open = true;
    const form = view.container.querySelector("form");
    assert.ok(form);
    assert.match(view.text(), /缺失建立日至提交當日/);
    const setVal = (name, value) => {
      const el = form.querySelector(`[name="${name}"]`);
      assert.ok(el, `missing field ${name}`);
      el.value = value;
    };
    setVal("summary", "已導入前置檢核");
    setVal("evidence", "附運作紀錄");
    setVal("root_cause", "缺少前置檢核");
    setVal("corrective_actions", "導入前置檢核\n每日複核例外");
    setVal("evidence_asset_ids", assetId);
    setVal("control_period_start", "2028-03-01");
    setVal("control_period_end", "2028-04-02");
    await act(async () => {
      form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    });
    await flush();
    assert.match(view.text(), /控制運作期間須依序填寫/);
    assert.equal(submitted.length, 0);
    setVal("control_period_end", "2028-03-31");
    await act(async () => {
      form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    });
    await flush();
    assert.equal(submitted.length, 1);
    assert.deepEqual(submitted[0], {
      summary: "已導入前置檢核",
      evidence_text: "附運作紀錄",
      root_cause: "缺少前置檢核",
      corrective_actions: ["導入前置檢核", "每日複核例外"],
      evidence_asset_ids: [assetId],
      control_period_start: "2028-03-01",
      control_period_end: "2028-03-31",
    });
  } finally {
    await view.unmount();
  }
});

test("AuditWorkbench selects the newly created amendment plan and hides amendment form from independent reviewer", async () => {
  const prior = makePlan({
    id: id(1), version: 4, state: "evidence_ready", title: "原核定計畫",
    allowed_actions: ["create_audit_workpaper"],
    evidence_pack: {
      sha256: hashA, scope_sha256: hashA, sample_ids: [sample.id], ready_at: time,
      prepared_by: id(2), collection_minutes: 5, elapsed_seconds: 10, note: "封存",
    },
    samples: [sample],
  });
  const amended = makePlan({
    id: id(2), version: 1, state: "draft", title: "緊急變更版本",
    supersedes_plan_id: id(1), resource_impact: "增加 8 小時",
    allowed_actions: ["revise_audit_plan"],
  });
  const plans = new Map([[prior.id, prior], [amended.id, amended]]);
  const api = new AuditApi(async (url, init) => {
    if (url.endsWith("/workspace")) {
      return jsonResponse({
        plans: [...plans.values()].map(({ id: pid, version, title, kind, state, lead_id, reviewer_id }) => ({
          id: pid, version, title, kind, state, lead_id, reviewer_id,
        })),
        assignments: [], reviewers: [], owners, next_cursor: null,
      });
    }
    if (url.endsWith(`/plans/${prior.id}/amendments`) && init?.method === "POST") {
      return jsonResponse(amended, 201, { ETag: '"1"', "Idempotency-Replayed": "false" });
    }
    const match = url.match(/\/plans\/([^/?]+)$/);
    if (match && plans.has(match[1])) return jsonResponse(plans.get(match[1]));
    return jsonResponse({}, 404);
  });

  // Independent reviewer does not see the lead-only amendment action.
  const reviewerPlan = makePlan({
    id: id(3), version: 4, state: "evidence_ready", title: "覆核中計畫",
    workpapers: [{ id: id(11), title: "底稿", procedure: "查核", conclusion: "結論", sample_ids: [sample.id], created_at: time, created_by: id(2) }],
    allowed_actions: [],
  });
  const rv = await mount(createElement(PlanDetail, { api, plan: reviewerPlan, owners, onSave: () => {} }));
  try {
    assert.equal(findButton(rv.container, "建立變更／緊急版本"), undefined);
  } finally {
    await rv.unmount();
  }

  // Lead creating an amendment switches active selection to the new draft without reverting.
  const view = await mount(createElement(AuditWorkbench, { api }));
  try {
    await flush();
    await click(findButton(view.container, "原核定計畫 · 年度 · 證據已封存"));
    await flush();
    assert.match(view.text(), /原核定計畫/);
    const submitBtn = findButton(view.container, "建立變更／緊急版本");
    assert.ok(submitBtn);
    const form = submitBtn.closest("form");
    form.querySelector('[name="title"]').value = "緊急變更版本";
    form.querySelector('[name="resource_impact"]').value = "增加 8 小時";
    await act(async () => {
      form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
    });
    await flush();
    assert.match(view.text(), /變更／緊急關聯原計畫：00000000-0000-4000-8000-000000000001/);
    assert.match(view.text(), /資源影響：增加 8 小時/);
    assert.match(view.text(), /S20\.1：計畫待核定/);
  } finally {
    await view.unmount();
  }
});

test("rejected access cannot advertise complete evidence or offer applicant approval", async () => {
  for (const state of ["reject", "pending"]) {
    const plan = makePlan({ state: "evidence_ready", samples: [sample], allowed_actions: ["create_audit_workpaper"],
      access_requests: [{ id: id(31), state, reason: "調閱" }] });
    const view = await mount(createElement(PlanDetail, { api: new AuditApi(async () => jsonResponse({})), plan, owners, onSave() {} }));
    try {
      assert.match(view.text(), /S20\.2：調閱權限不足/);
      await click(findButton(view.container, "S20.2 查核底稿與證據索引"));
      assert.equal(findButton(view.container, "核定調閱申請"), undefined);
      if (state === "reject") assert.ok(findButton(view.container, "申請限目的調閱權限"));
    } finally { await view.unmount(); }
  }
});

for (const supervisor of [true, false]) {
  test(supervisor ? "supervisor decides from limited inbox" : "owner replies to requested original", async () => {
    const workspace = { plans: [], owners: [], reviewers: [], next_cursor: null,
      access_inbox: supervisor ? [{ plan_id: id(1), version: 6, access_requests: [
        { id: id(31), state: "pending", purpose: "internal_audit", scope: "restricted_aml", reason: "查核" },
      ] }] : [],
      assignments: supervisor ? [] : [{ plan_id: id(1), version: 6, id: id(40), title: "原件缺失",
        response_workpaper_id: id(11), requested_evidence: ["簽署紀錄"], state: "open", submissions: [], reviews: [] }],
    };
    const calls = [];
    const api = new AuditApi(async (url, init) => {
      if (init?.method === "POST") {
        calls.push([url, JSON.parse(init.body)]);
        return jsonResponse({ code: "STALE_AGGREGATE_VERSION" }, 412);
      }
      return jsonResponse(workspace);
    });
    const view = await mount(createElement(AuditWorkbench, { api }));
    try {
      await flush();
      const button = findButton(view.container, supervisor ? "核定調閱申請" : "回覆底稿");
      assert.ok(button);
      button.form.querySelector("textarea").value = "已查證";
      await click(button);
      assert.equal(calls.length, 1);
      assert.ok(calls[0][0].endsWith('/plans/' + id(1) + (supervisor ? '/access-requests/' + id(31) + '/decision' : '/workpapers/' + id(11) + '/responses')));
      assert.deepEqual(calls[0][1], supervisor ? { decision: "approve", note: "已查證" }
        : { explanation: "已查證", evidence_status: "supplemental_explanation" });
    } finally { await view.unmount(); }
  });
}

test("returned draft can replace its subject and reviewer", async () => {
  const plan = makePlan({ allowed_actions: ["revise_audit_plan"] });
  const calls = [];
  const api = new AuditApi(async (url, init) => {
    if (init.method === "PATCH") calls.push(JSON.parse(init.body));
    return jsonResponse({ code: "STALE_AGGREGATE_VERSION" }, 412);
  });
  const view = await mount(createElement(PlanDetail, { api, plan, owners, reviewers: [{ id: id(55), label: "新複查員" }], onSave() {} }));
  try {
    const button = findButton(view.container, "修正計畫草案");
    const fields = button.form.elements;
    fields.namedItem("id-1").value = id(56);
    fields.namedItem("reviewer").value = id(55);
    await click(button);
    assert.deepEqual(calls[0].scopes, [{ aggregate_type: "research_report", aggregate_id: id(56) }]);
    assert.equal(calls[0].reviewer_id, id(55));
  } finally { await view.unmount(); }
});

test("S20.3 separates board dispatch from receipt and binds the report digest", async () => {
  const report = { id: id(12), report_sha256: hashA, issued_at: time, note: "期中風險",
    finding_ids: [], interim: true, residual_high_risk_count: 1, on_time_rate: null };
  const plan = makePlan({ state: "evidence_ready", allowed_actions: ["record_audit_report_delivery"],
    report_history: [report], report_deliveries: [{ id: id(13), report_id: report.id, channel: "board",
      stage: "sent", at: time, reference: "送件單", actor_id: id(2), asset_id: id(15) }] });
  const calls = [];
  const api = new AuditApi(async (url, init) => {
    if (init.method === "POST") calls.push([url, JSON.parse(init.body)]);
    return jsonResponse({ code: "STALE_AGGREGATE_VERSION" }, 412);
  });
  const view = await mount(createElement(PlanDetail, { api, plan, owners, onSave() {} }));
  try {
    assert.match(view.text(), /殘餘高風險 1/);
    assert.equal(findButton(view.container, "董事會登錄送件"), undefined);
    assert.equal(findButton(view.container, "申報登錄收件"), undefined);
    const button = findButton(view.container, "董事會登錄收件");
    button.form.elements.reference.value = "收件單";
    button.form.elements.asset_id.value = id(16);
    await click(button);
    assert.ok(calls[0][0].endsWith('/plans/' + plan.id + '/report-deliveries'));
    assert.deepEqual(calls[0][1], { report_id: report.id, report_sha256: hashA, stage: "received",
      channel: "board", reference: "收件單", asset_id: id(16) });
  } finally { await view.unmount(); }
});

test("S20.1 selects an authorized subject without copying a UUID and excludes masked event targets", async () => {
  const { NewPlan } = require(join(outDir, "plan.cjs"));
  const calls = [];
  let submitted;
  const api = new AuditApi(async (path, init) => {
    if (init.method === "POST") {
      submitted = JSON.parse(init.body);
      return jsonResponse(makePlan(), 201);
    }
    calls.push(path);
    if (calls.length === 1) return jsonResponse({ code: "FORBIDDEN" }, 403);
    if (calls.length === 2) return jsonResponse({
      items: [{ ...sample.source, action: "restricted", aggregate_id: id(10), classification: "aml_restricted" },
        { ...sample.source, aggregate_type: "audit_event" }],
      next_cursor: id(10), as_of: time,
    });
    return jsonResponse({ items: [sample.source], next_cursor: null, as_of: time });
  });
  const view = await mount(createElement(NewPlan, { api, reviewers: [{ id: id(3), label: "複查員" }], onSave() {} }));
  try {
    const load = () => click(findButton(view.container, "查詢授權來源"));
    assert.ok(findButton(view.container, "查詢授權來源"));
    await load();
    assert.ok(view.container.querySelector('[role="alert"]'));
    await load();
    assert.doesNotMatch(view.text(), /restricted|audit_event/);
    assert.ok(!view.text().includes(id(10)));
    await click(findButton(view.container, "下一頁來源"));
    assert.equal(calls[2], "/api/v1/audit/events?limit=50&cursor=" + id(10) + "&as_of=" + encodeURIComponent(time));
    const choice = view.container.querySelector('select[aria-label="選取授權來源"]');
    assert.equal(choice.options.length, 2);
    choice.selectedIndex = 1;
    await act(async () => choice.dispatchEvent(new window.Event("change", { bubbles: true })));
    const form = view.container.querySelector("form");
    for (const [key, value] of Object.entries({ ...planning, title: "合成", objective: "查核",
      period_start: "2028-01-01", period_end: "2028-04-01" })) form.elements.namedItem(key).value = value;
    await click(findButton(view.container, "建立計畫並送核定"));
    assert.deepEqual(submitted.scopes, makePlan().scopes);
  } finally { await view.unmount(); }
});

for (const mode of ["read", "write", "gap", "restricted"]) test(`S20.3 selects fresh ${mode} and sends the M14 ID`, async () => {
  const read = mode === "read";
  const source = read ? { ...sample.source, aggregate_type: "evidence_export", action: "m14.get_evidence_export" } : sample.source;
  const latest = { id: id(81), actor_id: id(5), at: "2028-03-11T00:00:00.000001Z", sha256: hashB, summary: "完成改善", evidence_text: "新控制",
    control_period_start: "2028-03-04", control_period_end: "2028-03-10" };
  const finding = { id: id(82), workpaper_id: id(11), title: "缺失", description: "說明", severity: "high",
    due_on: "2028-04-01", responsible_unit: "finance", owner_id: id(5), state: "submitted", submissions: [latest],
    reviews: [], created_at: time, created_by: id(2) };
  const plan = makePlan({ state: "evidence_ready", version: 7, samples: [{ ...sample, source }], findings: [finding],
    workpapers: [{ id: id(11), title: "底稿", sample_ids: [sample.id], procedure: "核對", conclusion: "失效" }],
    allowed_actions: ["review_audit_finding"] });
  if (mode === "gap") Object.assign(plan.workpapers[0], { sample_ids: [], missing_evidence: [{ kind: "signature", status: "not_found" }] });
  if (mode === "restricted") plan.access_requests = [{ purpose: "internal_audit", scope: "restricted_aml", state: "approve" }];
  const fresh = { ...source, actor_id: id(2), id: id(90), aggregate_id: id(92), occurred_at: "2028-03-11T12:00:00Z" };
  const hint = "請選取最新改善提交後至複查時點的事件，排除複查員本人產生的事件。無樣本缺件底稿只接受核定主體的非讀取事件。有樣本時限原主體或同類型、同動作的內部新案件。讀取樣本只接受可識別的他人同動作讀取，寫入樣本只接受非讀取事件。";
  let submitted;
  const api = new AuditApi(async (path, init) => {
    if (init.method === "POST") {
      const payload = JSON.parse(init.body);
      if (payload.recheck_sample_ids.includes(id(102))) {
        return jsonResponse({ code: "AUDIT_INVALID_REQUEST", detail: hint }, 422);
      }
      submitted = payload;
      return jsonResponse({ ...plan, version: 8, findings: [{ ...finding, state: "closed", reviews: [submitted] }] });
    }
    const same = { ...fresh, aggregate_id: sample.source.aggregate_id };
    if (mode === "restricted") {
      assert.equal(path, `/api/v1/audit/plans/${plan.id}/source-events?limit=50&recheck_finding_id=${finding.id}`);
      const eligible = { ...source, classification: "aml_restricted", occurred_at: fresh.occurred_at, id: fresh.id };
      return jsonResponse({ items: [eligible, { ...eligible, aggregate_id: id(92), id: id(107) }], next_cursor: null });
    }
    return jsonResponse({ items: [source, { ...same, id: id(106), actor_id: plan.reviewer_id },
      ...(read ? [{ ...fresh, id: id(101), actor_id: plan.reviewer_id },
        { ...same, id: id(102), actor_id: plan.reviewer_id }, { ...same, id: id(103), actor_id: null },
        { ...same, id: id(104), action: "m14.create_evidence_export" }, { ...same, id: id(105), occurred_at: time }] : []),
      { ...fresh, id: id(91), action: "m07.edit" },
      { ...fresh, id: id(93), occurred_at: latest.at },
      { ...same, id: id(94), action: "m14.get_accounting_export" },
      { ...same, id: id(95), action: "m14.get_revenue_run" },
      { ...same, id: id(96), action: "m14.list_revenue_runs" },
      { ...fresh, id: id(97), occurred_at: "2028-03-12T00:00:00.000001Z" },
      { ...fresh, id: id(98), classification: "aml_restricted" },
      { ...fresh, id: id(99), aggregate_type: "payment" },
      fresh, { ...same, id: id(100), occurred_at: "2028-03-11T00:00:00.000002Z" }],
      next_cursor: null, as_of: "2028-03-12T00:00:00Z" });
  });
  if (mode === "restricted") {
    const incomplete = { ...plan, findings: [{ ...finding, submissions: [{ ...latest, control_period_end: undefined }] }] };
    const missing = await mount(createElement(PlanDetail, { api, plan: incomplete, owners, onSave() {} }));
    try {
      assert.match(missing.text(), /缺少控制運作期間，請退回補正/);
      assert.equal(findButton(missing.container, "查詢受限複查新事件"), undefined);
    } finally { await missing.unmount(); }
  }
  const view = await mount(createElement(PlanDetail, { api, plan, owners, onSave() {} }));
  try {
    if (mode !== "restricted") assert.equal(findButton(view.container, "查詢受限複查新事件"), undefined);
    await click(findButton(view.container, mode === "restricted" ? "查詢受限複查新事件" : "查詢複查新事件"));
    const choice = view.container.querySelector('select[aria-label="選取授權來源"]');
    assert.deepEqual([...choice.options].map(option => option.value), mode === "gap" ? ["", id(100)] : mode === "restricted" ? ["", fresh.id] : ["", fresh.id, id(100)]);
    assert.ok(view.text().includes(hint));
    choice.selectedIndex = 1;
    await act(async () => choice.dispatchEvent(new window.Event("change", { bubbles: true })));
    const submit = findButton(view.container, "提交獨立複查");
    submit.form.elements.namedItem("decision").value = "close";
    submit.form.elements.namedItem("note").value = "已驗證";
    if (read || mode === "gap") {
      const input = submit.form.elements.namedItem("recheck_sample_ids");
      input.value = id(102);
      await click(submit);
      assert.ok([...view.container.querySelectorAll('[role="alert"]')].some(node => node.textContent.includes(hint)));
      input.value = mode === "gap" ? id(100) : fresh.id;
    }
    await click(submit);
    assert.deepEqual(submitted, { decision: "close", note: "已驗證", submission_sha256: hashB, recheck_sample_ids: [mode === "gap" ? id(100) : fresh.id] });
  } finally { await view.unmount(); }
});
