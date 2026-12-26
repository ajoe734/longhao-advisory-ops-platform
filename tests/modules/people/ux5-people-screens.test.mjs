// Build apps/admin first. Tests S19.1, S19.2, S19.3, S21.1 modes, G5 UI guard,
// negative authorization and unsent-draft protection against the shipped bundle.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");

const id = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const isoOffset = (days) => new Date(Date.now() + days * 86400 * 1000).toISOString();

const hrMaker = {
  key: "hr-maker", actor_id: id(1), actor_type: "human", group: "合成", label: "人資承辦",
  roles: ["hr_operator"], authorization: "synthetic-hr-maker",
};
const complianceSupervisor = {
  key: "comp-sup", actor_id: id(2), actor_type: "human", group: "合成", label: "法遵主管",
  roles: ["compliance_supervisor"], authorization: "synthetic-comp-sup",
};
const complianceReviewer = {
  key: "comp-rev", actor_id: id(3), actor_type: "human", group: "合成", label: "法遵審查",
  roles: ["compliance_reviewer"], authorization: "synthetic-comp-rev",
};
const memberDenied = {
  key: "member-a", actor_id: id(99), actor_type: "customer", group: "合成", label: "會員（無權限）",
  roles: ["member"], authorization: "synthetic-member-a",
};
const signerStaff = {
  staff_id: id(10), name: "合成簽署分析師", employment: "active", roles: ["analyst_signer"],
  revision: 4, qualification_required: true, review_due_at: isoOffset(30),
};
const roster = [hrMaker, complianceSupervisor, complianceReviewer, memberDenied];
const basePolicy = {
  status: "TBD", mode: "synthetic", version: "ux4-people-synthetic-v1",
  pending_company_decisions: ["職務資格對照、訓練時數與有效期", "職責互斥表"],
  access_rules: [{
    role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
    resource: "report_version", max_seconds: 30 * 86400, delegable: true,
  }],
};

async function until(predicate) {
  for (let i = 0; i < 150; i++) {
    if (predicate()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for: " + String(predicate));
}

function makeChange(overrides) {
  return {
    id: id(100), staff_id: signerStaff.staff_id, kind: "qualification", revision: 1,
    state: "approved", maker_id: hrMaker.actor_id, checker_id: complianceSupervisor.actor_id,
    effective_at: isoOffset(-5), proposed_at: isoOffset(-6), decided_at: isoOffset(-5),
    details: { credential_id: id(200), valid_until: isoOffset(30) },
    reason: "合成紀錄", evidence_id: id(300), decision_reason: "合成核准",
    policy_version: basePolicy.version, ...overrides,
  };
}

async function mount(t, {
  identity = hrMaker,
  mode = "",
  staff = signerStaff,
  history = [],
  allowed_changes = ["qualification", "training", "delegate", "grant", "departure", "revoke"],
  can_review = false,
  effective_access = [],
  disclosures_redacted = undefined,
  active_conflict_count = undefined,
  workItems = [],
  listStatus = 200,
  listError = null,
  staffStatus = 200,
  staffError = null,
  expectDenied = false,
  confirmResult = true,
  identities = roster,
} = {}) {
  const requests = [];
  const posts = [];
  const confirms = [];
  const hash = mode ? `#/admin/access?mode=${mode}` : "#/admin/access";
  const window = new JSDOM(html, {
    url: `https://example.invalid/admin/?as=${identity.key}${hash}`,
    runScripts: "outside-only",
    pretendToBeVisual: true,
  }).window;
  t.after(() => window.close());
  window.confirm = (message) => {
    confirms.push(message);
    return confirmResult;
  };
  window.fetch = async (url, init = {}) => {
    requests.push({ url, method: init.method ?? "GET" });
    if (url === "/health/ready") return Response.json({ modules: [] });
    if (url === "/internal/platform/dev-identities") {
      return Response.json({ tenant_id: id(999), items: identities });
    }
    if (init.method === "POST") {
      posts.push({ url, body: JSON.parse(init.body), headers: new Headers(init.headers) });
      const decision = JSON.parse(init.body).decision;
      const match = url.match(/\/changes\/([^/]+)\/decision$/);
      const target = history.find((item) => item.id === match?.[1]) ?? history[0];
      return Response.json({
        ...target,
        revision: target.revision + 1,
        state: decision === "approve" ? "approved" : "returned",
        checker_id: identity.actor_id,
        decided_at: new Date().toISOString(),
        decision_reason: JSON.parse(init.body).reason,
      }, { status: 200, headers: { "Idempotency-Replayed": "false" } });
    }
    if (url === "/api/v1/people/staff") {
      if (listStatus !== 200) {
        return Response.json(
          listError ?? { code: "PEOPLE_STAFF_REQUIRED", detail: "人員存取權限不足", correlation_id: "corr-denied" },
          { status: listStatus, headers: { "X-Correlation-Id": "corr-denied" } },
        );
      }
      return Response.json({ items: [staff], policy: basePolicy });
    }
    if (url === `/api/v1/people/staff/${staff.staff_id}`) {
      if (staffStatus !== 200) {
        return Response.json(
          staffError ?? { code: "PEOPLE_SIGNING_UNAVAILABLE", detail: "簽署資格暫時無法確認" },
          { status: staffStatus, ...(staffStatus === 403 ? { headers: { "X-Correlation-Id": "corr-revoked" } } : {}) },
        );
      }
      return Response.json({
        staff, policy: basePolicy, history, allowed_changes, can_review, effective_access,
        ...(disclosures_redacted !== undefined ? { disclosures_redacted } : {}),
        ...(active_conflict_count !== undefined ? { active_conflict_count } : {}),
      });
    }
    if (url === "/api/v1/people/work-items") {
      return Response.json({ items: workItems, policy: basePolicy });
    }
    throw new Error("Unexpected URL: " + url);
  };
  window.eval(script);
  const doc = window.document;
  if (expectDenied) {
    await until(() => doc.querySelector('[aria-label="人員資格與權限"] [data-state="denied"]'));
  } else {
    await until(() => doc.querySelector(".people-tabs") && (
      doc.querySelector("[data-ux5-screen]") || doc.querySelector("[data-ux5-summary]")
    ));
  }
  return { window, doc, requests, posts, confirms };
}

test("S19.1 renders valid, pending/future, expired and 503 source-outage states without leaking trades", async (t) => {
  // 1. 有效
  const valid = await mount(t, {
    mode: "S19.1",
    history: [
      makeChange({ id: id(101) }),
      makeChange({
        id: id(102), kind: "trade_declaration", state: "requested", checker_id: null, decided_at: null,
        details: { period: "2026-11", instruments: ["TWSE:2330"] },
      }),
    ],
  });
  const validPanel = valid.doc.querySelector('[data-ux5-screen="S19.1"]');
  assert.equal(validPanel.getAttribute("data-specific-state"), "有效");
  assert.match(validPanel.textContent, /有 1 筆未解除限制/);
  assert.equal(validPanel.textContent.includes("TWSE:2330"), false);
  assert.equal(valid.doc.body.textContent.includes("TWSE:2330"), false);
  assert.equal(valid.doc.body.textContent.includes("2026-11"), false);

  // Action bar opens proposal form pre-selected to delegate
  const delegateBtn = [...validPanel.querySelectorAll("button")].find((b) => b.textContent === "指定合格代理");
  assert.equal(delegateBtn.disabled, false);
  delegateBtn.click();
  await until(() => valid.doc.querySelector(".panel.people-stack details[open] form select")?.value === "delegate");

  // 2. 待核驗／未生效 (approved but future effective_at)
  const pending = await mount(t, {
    mode: "S19.1",
    history: [makeChange({ id: id(103), effective_at: isoOffset(5), details: { credential_id: id(201), valid_until: isoOffset(30) } })],
  });
  assert.equal(pending.doc.querySelector('[data-ux5-screen="S19.1"]').getAttribute("data-specific-state"), "待核驗／未生效");
  assert.match(pending.doc.querySelector('[data-ux5-screen="S19.1"]').textContent, /專業操作目前停用/);

  // 3. 資格過期
  const expired = await mount(t, {
    mode: "S19.1",
    history: [makeChange({ id: id(104), effective_at: isoOffset(-30), details: { credential_id: id(202), valid_until: isoOffset(-1) } })],
  });
  assert.equal(expired.doc.querySelector('[data-ux5-screen="S19.1"]').getAttribute("data-specific-state"), "資格過期");
  assert.match(expired.doc.querySelector('[data-ux5-screen="S19.1"]').textContent, /補足核驗後重新授權/);

  // 4. 核驗來源故障 (503)
  const outage = await mount(t, { mode: "S19.1", staffStatus: 503 });
  const outageEl = outage.doc.querySelector('[data-ux5-screen="S19.1"][data-specific-state="核驗來源故障"]');
  assert.ok(outageEl);
  assert.match(outageEl.textContent, /保留原證明並查核，不默認合格/);
});

test("S19.2 renders pending, insufficient proof, expired and valid training states with TBD notice", async (t) => {
  const pending = await mount(t, { mode: "S19.2", history: [] });
  assert.equal(pending.doc.querySelector('[data-ux5-screen="S19.2"]').getAttribute("data-specific-state"), "待完成");
  assert.match(pending.doc.querySelector('[data-ux5-screen="S19.2"]').textContent, /TBD/);

  const returned = await mount(t, {
    mode: "S19.2",
    history: [makeChange({
      id: id(110), kind: "training", state: "returned", decision_reason: "缺少核實來源",
      details: { course_code: "analyst_report", valid_until: isoOffset(30) },
    })],
  });
  assert.equal(returned.doc.querySelector('[data-ux5-screen="S19.2"]').getAttribute("data-specific-state"), "證明不足");
  assert.match(returned.doc.querySelector('[data-ux5-screen="S19.2"]').textContent, /原提交與退回理由均保留/);

  const expired = await mount(t, {
    mode: "S19.2",
    history: [makeChange({
      id: id(111), kind: "training", effective_at: isoOffset(-30),
      details: { course_code: "analyst_report", valid_until: isoOffset(-1) },
    })],
  });
  assert.equal(expired.doc.querySelector('[data-ux5-screen="S19.2"]').getAttribute("data-specific-state"), "到期未完成");

  const valid = await mount(t, {
    mode: "S19.2",
    history: [makeChange({
      id: id(112), kind: "training", effective_at: isoOffset(-5),
      details: { course_code: "analyst_report", valid_until: isoOffset(30) },
    })],
  });
  assert.equal(valid.doc.querySelector('[data-ux5-screen="S19.2"]').getAttribute("data-specific-state"), "已完成（有效）");
});

test("S19.3 masks personal trades for non-compliance HR and renders specific conflict states", async (t) => {
  const tradeRow = makeChange({
    id: id(120), kind: "trade_declaration", state: "requested", checker_id: null, decided_at: null,
    details: { period: "2026-11", instruments: ["TWSE:2330"] },
  });

  // Non-compliance HR gets 無權限 and no trade details in S19.3
  const deniedView = await mount(t, { mode: "S19.3", identity: hrMaker, history: [tradeRow] });
  const deniedPanel = deniedView.doc.querySelector('[data-ux5-screen="S19.3"]');
  assert.equal(deniedPanel.getAttribute("data-specific-state"), "無權限");
  assert.ok(deniedPanel.querySelector('[data-state="denied"]'));
  assert.equal(deniedView.doc.body.textContent.includes("TWSE:2330"), false);
  assert.equal(deniedView.doc.body.textContent.includes("2026-11"), false);
  assert.match(deniedView.doc.body.textContent, /已依權限隱藏個人交易明細/);

  // Compliance sees 需迴避 when active conflict exists
  const conflicted = await mount(t, { mode: "S19.3", identity: complianceSupervisor, history: [tradeRow], can_review: true });
  assert.equal(conflicted.doc.querySelector('[data-ux5-screen="S19.3"]').getAttribute("data-specific-state"), "需迴避");
  assert.match(conflicted.doc.body.textContent, /TWSE:2330/);

  // Empty instruments requested trade declaration -> 待審
  const waiting = await mount(t, {
    mode: "S19.3", identity: complianceSupervisor, can_review: true,
    history: [makeChange({
      id: id(121), kind: "trade_declaration", state: "requested", checker_id: null, decided_at: null,
      details: { period: "2026-11", instruments: [] },
    })],
  });
  assert.equal(waiting.doc.querySelector('[data-ux5-screen="S19.3"]').getAttribute("data-specific-state"), "待審");

  // Returned declaration without correction -> 資料矛盾／逾期
  const returned = await mount(t, {
    mode: "S19.3", identity: complianceSupervisor, can_review: true,
    history: [makeChange({
      id: id(122), kind: "trade_declaration", state: "returned",
      details: { period: "2026-11", instruments: ["TWSE:2330"] },
    })],
  });
  assert.equal(returned.doc.querySelector('[data-ux5-screen="S19.3"]').getAttribute("data-specific-state"), "資料矛盾／逾期");
});

test("G5 UI guard disables clear_conflict approval until disclosure is approved or corrected and approved", async (t) => {
  const fillReason = (doc, form, text) => {
    const input = form.elements.namedItem("reason");
    const setter = Object.getOwnPropertyDescriptor(doc.defaultView.HTMLInputElement.prototype, "value").set;
    setter.call(input, text);
    input.dispatchEvent(new doc.defaultView.Event("input", { bubbles: true }));
  };

  // Case 1: Original disclosure still requested -> approve disabled, return enabled
  const reqOrig = makeChange({
    id: id(130), kind: "conflict_disclosure", state: "requested", maker_id: signerStaff.staff_id,
    checker_id: null, decided_at: null, details: { instruments: ["TWSE:2330"] },
  });
  const reqClear = makeChange({
    id: id(131), kind: "clear_conflict", state: "requested", maker_id: complianceReviewer.actor_id,
    checker_id: null, decided_at: null, details: { disclosure_id: reqOrig.id },
  });
  const c1 = await mount(t, {
    mode: "S19.3", identity: complianceSupervisor, can_review: true, allowed_changes: [],
    history: [reqOrig, reqClear],
  });
  const reqClearDetails = c1.doc.querySelector(`[data-change-id="${reqClear.id}"]`);
  assert.match(reqClearDetails.textContent, /原申報尚未核定/);
  assert.equal(reqClearDetails.querySelector('button[value="approve"]').disabled, true);
  assert.equal(reqClearDetails.querySelector('button[value="return"]').disabled, false);
  reqClearDetails.open = true;
  fillReason(c1.doc, reqClearDetails.querySelector("form"), "退回過早解除");
  reqClearDetails.querySelector("form").requestSubmit(reqClearDetails.querySelector('button[value="return"]'));
  await until(() => c1.posts.length === 1);
  assert.equal(c1.posts[0].body.decision, "return");

  // Case 2: Original disclosure returned with NO subsequent correction -> approve disabled
  const retOrig = makeChange({
    id: id(132), kind: "trade_declaration", state: "returned", maker_id: signerStaff.staff_id,
    proposed_at: "2026-12-20T01:00:00Z", decided_at: "2026-12-20T01:00:00Z",
    details: { period: "2026-11", instruments: ["TWSE:2330"] },
  });
  const retClear = makeChange({
    id: id(133), kind: "clear_conflict", state: "requested", maker_id: complianceReviewer.actor_id,
    checker_id: null, decided_at: null, details: { disclosure_id: retOrig.id },
  });
  const c2 = await mount(t, {
    mode: "S19.3", identity: complianceSupervisor, can_review: true, allowed_changes: [],
    history: [retOrig, retClear],
  });
  const retClearDetails = c2.doc.querySelector(`[data-change-id="${retClear.id}"]`);
  assert.match(retClearDetails.textContent, /尚未完成後續補正核定/);
  assert.equal(retClearDetails.querySelector('button[value="approve"]').disabled, true);
  assert.equal(retClearDetails.querySelector('button[value="return"]').disabled, false);

  // Case 3: Original disclosure returned, then same-tick same-period correction approved -> approve enabled
  const sameTickCorrection = makeChange({
    id: id(134), kind: "trade_declaration", state: "approved", maker_id: signerStaff.staff_id,
    proposed_at: "2026-12-20T01:00:00Z", decided_at: "2026-12-20T01:00:00Z",
    details: { period: "2026-11", instruments: [] },
  });
  const c3 = await mount(t, {
    mode: "S19.3", identity: complianceSupervisor, can_review: true, allowed_changes: [],
    history: [retOrig, sameTickCorrection, retClear],
  });
  const resolvedDetails = c3.doc.querySelector(`[data-change-id="${retClear.id}"]`);
  assert.match(resolvedDetails.textContent, /可審查解除/);
  assert.equal(resolvedDetails.querySelector('button[value="approve"]').disabled, false);
  resolvedDetails.open = true;
  fillReason(c3.doc, resolvedDetails.querySelector("form"), "核准解除限制");
  resolvedDetails.querySelector("form").requestSubmit(resolvedDetails.querySelector('button[value="approve"]'));
  await until(() => c3.posts.length === 1);
  assert.equal(c3.posts[0].body.decision, "approve");
});

test("S21.1 separates requested/approved/effective access, shows conflict/expiry and departed external unknown", async (t) => {
  // 1. 待核／待生效 (approved grant NOT in effective_access; qual + training + review valid)
  const validTraining = makeChange({
    id: id(145), kind: "training",
    details: { course_code: "analyst_report", valid_until: isoOffset(30) },
  });
  const grant = makeChange({
    id: id(140), kind: "grant", state: "approved", effective_at: isoOffset(3),
    details: {
      role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
      resource_id: id(500), valid_until: isoOffset(20),
    },
  });
  const pending = await mount(t, {
    mode: "S21.1",
    history: [makeChange({ id: id(141) }), validTraining, grant],
    effective_access: [],
  });
  const pendingPanel = pending.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(pendingPanel.getAttribute("data-specific-state"), "待核／待生效");
  assert.match(pendingPanel.textContent, /已核准未生效 1 筆／目前生效 0 筆/);

  // 核對實際權限 triggers a fresh GET /staff/{id}
  const beforeCount = pending.requests.filter((r) => r.url === `/api/v1/people/staff/${signerStaff.staff_id}`).length;
  const checkBtn = [...pendingPanel.querySelectorAll("button")].find((b) => b.textContent === "核對實際權限");
  checkBtn.click();
  await until(() => pending.requests.filter((r) => r.url === `/api/v1/people/staff/${signerStaff.staff_id}`).length === beforeCount + 1);

  // 2. 職責衝突／資格不足 (review expired)
  const overdue = await mount(t, {
    mode: "S21.1",
    staff: { ...signerStaff, review_due_at: isoOffset(-1) },
    history: [makeChange({ id: id(142) }), makeChange({
      id: id(146), kind: "training",
      details: { course_code: "analyst_report", valid_until: isoOffset(30) },
    })],
  });
  const overduePanel = overdue.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(overduePanel.getAttribute("data-specific-state"), "職責衝突／資格不足");
  assert.match(overduePanel.textContent, /定期複核期限已到/);
  assert.match(overduePanel.textContent, /職責互斥表待公司核定（TBD）/);

  // 3. 離職已生效／交接未完 + 外部撤權未知
  const departed = await mount(t, {
    mode: "S21.1",
    staff: { ...signerStaff, employment: "departed", roles: [] },
    history: [],
  });
  const depPanel = departed.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(depPanel.getAttribute("data-specific-state"), "離職已生效／交接未完");
  assert.match(depPanel.textContent, /外部撤權未知/);
  assert.match(depPanel.textContent, /NOT_CONNECTED/);
});

test("switching S19/S21 mode tabs protects unsent proposal drafts", async (t) => {
  const { doc, confirms } = await mount(t, { mode: "", confirmResult: false });
  const form = doc.querySelector(".panel.people-stack form:has(select)");
  form.closest("details").open = true;
  const reason = form.elements.namedItem("reason");
  const setter = Object.getOwnPropertyDescriptor(doc.defaultView.HTMLInputElement.prototype, "value").set;
  setter.call(reason, "尚未送出的草稿");
  reason.dispatchEvent(new doc.defaultView.Event("input", { bubbles: true }));

  const tab191 = [...doc.querySelectorAll('nav.people-tabs button[role="tab"]')]
    .find((b) => b.textContent.includes("S19.1"));
  tab191.click();
  await delay(10);
  assert.equal(confirms.length, 1);
  assert.equal(tab191.getAttribute("aria-selected"), "false");
  assert.equal(reason.value, "尚未送出的草稿");
});

test("denied and revoked sessions hide mode tabs and leave zero interactive workbench controls", async (t) => {
  // 1. Denied customer receives 403 PEOPLE_STAFF_REQUIRED on /api/v1/people/staff
  const deniedList = await mount(t, {
    identity: memberDenied,
    listStatus: 403,
    expectDenied: true,
  });
  const deniedRoot = deniedList.doc.querySelector('.screen [aria-label="人員資格與權限"]');
  assert.ok(deniedRoot.querySelector('[data-state="denied"][role="alert"]'));
  assert.equal(deniedRoot.querySelector(".people-tabs"), null);
  assert.equal(deniedRoot.querySelector("form, button, details, select, .people-stack"), null);
  assert.equal(deniedRoot.textContent.includes(signerStaff.name), false);
  assert.equal(deniedRoot.textContent.includes(signerStaff.staff_id), false);

  // 2. Authorized HR user whose /api/v1/people/staff/{id} returns 403 (mid-session revocation)
  const revoked = await mount(t, {
    identity: hrMaker,
    staffStatus: 403,
    staffError: { code: "PEOPLE_STAFF_REQUIRED", detail: "人員存取權限不足", correlation_id: "corr-revoked" },
    expectDenied: true,
  });
  const revokedRoot = revoked.doc.querySelector('.screen [aria-label="人員資格與權限"]');
  assert.ok(revokedRoot.querySelector('[data-state="denied"][role="alert"]'));
  assert.equal(revokedRoot.querySelector(".people-tabs"), null);
  assert.equal(revokedRoot.querySelector("form, button, details, select, .people-stack"), null);
  assert.equal(revokedRoot.textContent.includes(signerStaff.name), false);
  assert.equal(revokedRoot.textContent.includes(signerStaff.staff_id), false);
});

test("F1 masks trade_declaration and conflict_disclosure across all modes for non-compliance, non-self viewers", async (t) => {
  const history = [
    makeChange({ id: id(150) }),
    makeChange({
      id: id(151), kind: "trade_declaration", state: "requested", checker_id: null, decided_at: null,
      details: { period: "2026-11", instruments: ["TWSE:2330"] },
    }),
    makeChange({
      id: id(152), kind: "conflict_disclosure", state: "requested", checker_id: null, decided_at: null,
      details: { instruments: ["TWSE:2317"] },
    }),
  ];

  // Negative: HR viewer sees no symbols/period in full doc.body across all 5 modes
  for (const mode of ["", "S19.1", "S19.2", "S19.3", "S21.1"]) {
    const view = await mount(t, { mode, identity: hrMaker, history });
    const bodyText = view.doc.body.textContent;
    assert.equal(bodyText.includes("TWSE:2330"), false, `mode=${mode || "overview"} leaked TWSE:2330`);
    assert.equal(bodyText.includes("2026-11"), false, `mode=${mode || "overview"} leaked 2026-11`);
    assert.equal(bodyText.includes("TWSE:2317"), false, `mode=${mode || "overview"} leaked TWSE:2317`);
    assert.match(bodyText, /已依權限隱藏個人交易明細/);
    if (mode === "S19.1") {
      assert.match(view.doc.querySelector('[data-ux5-screen="S19.1"]').textContent, /有 2 筆未解除限制/);
    }
    if (mode === "S19.3") {
      const s193 = view.doc.querySelector('[data-ux5-screen="S19.3"]');
      assert.equal(s193.getAttribute("data-specific-state"), "無權限");
      assert.match(s193.textContent, /明細已遮罩/);
    }
  }

  // Tab switching from S19.3 to overview and S19.1 keeps full body masked
  const tabbed = await mount(t, { mode: "S19.3", identity: hrMaker, history });
  const getTab = (label) => [...tabbed.doc.querySelectorAll('nav.people-tabs button[role="tab"]')]
    .find((b) => b.textContent.includes(label));
  getTab("全部總覽").click();
  await until(() => tabbed.doc.querySelector("[data-ux5-summary]"));
  assert.equal(tabbed.doc.body.textContent.includes("TWSE:2330"), false);
  assert.equal(tabbed.doc.body.textContent.includes("2026-11"), false);
  assert.equal(tabbed.doc.body.textContent.includes("TWSE:2317"), false);
  getTab("S19.1").click();
  await until(() => tabbed.doc.querySelector('[data-ux5-screen="S19.1"]'));
  assert.equal(tabbed.doc.body.textContent.includes("TWSE:2330"), false);
  assert.equal(tabbed.doc.body.textContent.includes("2026-11"), false);
  assert.equal(tabbed.doc.body.textContent.includes("TWSE:2317"), false);

  // Positive: compliance_supervisor, compliance_reviewer, and self still see disclosures
  const selfIdentity = {
    key: "self-signer", actor_id: signerStaff.staff_id, actor_type: "human", group: "合成",
    label: "簽署人本人", roles: ["analyst_signer"], authorization: "synthetic-self-signer",
  };
  for (const viewer of [complianceSupervisor, complianceReviewer, selfIdentity]) {
    for (const mode of ["", "S19.3"]) {
      const ok = await mount(t, { mode, identity: viewer, history, identities: [...roster, selfIdentity] });
      assert.match(ok.doc.body.textContent, /TWSE:2330/, `viewer=${viewer.key} mode=${mode}`);
      assert.match(ok.doc.body.textContent, /2026-11/, `viewer=${viewer.key} mode=${mode}`);
      assert.match(ok.doc.body.textContent, /TWSE:2317/, `viewer=${viewer.key} mode=${mode}`);
    }
  }
});

test("F2 expired, revoked, and transfer-superseded grants do not stay stuck in 待核／待生效", async (t) => {
  const baseQual = makeChange({ id: id(160), effective_at: isoOffset(-30), proposed_at: isoOffset(-31), decided_at: isoOffset(-30) });
  const baseTraining = makeChange({
    id: id(161), kind: "training", effective_at: isoOffset(-30), proposed_at: isoOffset(-31), decided_at: isoOffset(-30),
    details: { course_code: "analyst_report", valid_until: isoOffset(30) },
  });

  // 1. Expired approved grant
  const expiredGrant = makeChange({
    id: id(162), kind: "grant", state: "approved",
    effective_at: isoOffset(-10), proposed_at: isoOffset(-11), decided_at: isoOffset(-10),
    details: {
      role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
      resource_id: id(501), valid_until: isoOffset(-1),
    },
  });
  const expiredView = await mount(t, {
    mode: "S21.1",
    history: [baseQual, baseTraining, expiredGrant],
    effective_access: [],
  });
  const expiredPanel = expiredView.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(expiredPanel.getAttribute("data-specific-state"), "權限有效");
  assert.match(expiredPanel.textContent, /已核准未生效 0 筆／目前生效 0 筆/);
  assert.match(expiredPanel.textContent, /已到期或失效 1 筆/);

  // 2. Unexpired approved grant revoked by effective revoke
  const liveGrant = makeChange({
    id: id(163), kind: "grant", state: "approved",
    effective_at: isoOffset(-10), proposed_at: isoOffset(-11), decided_at: isoOffset(-10),
    details: {
      role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
      resource_id: id(502), valid_until: isoOffset(20),
    },
  });
  const revoke = makeChange({
    id: id(164), kind: "revoke", state: "approved",
    effective_at: isoOffset(-2), proposed_at: isoOffset(-3), decided_at: isoOffset(-2),
    details: { role: "analyst_signer" },
  });
  const revokedView = await mount(t, {
    mode: "S21.1",
    history: [baseQual, baseTraining, liveGrant, revoke],
    effective_access: [],
  });
  const revokedPanel = revokedView.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(revokedPanel.getAttribute("data-specific-state"), "權限有效");
  assert.match(revokedPanel.textContent, /已核准未生效 0 筆／目前生效 0 筆/);
  assert.match(revokedPanel.textContent, /已到期或失效 1 筆/);

  // 3. Unexpired approved grant cleared by transfer to non-signing role
  const transfer = makeChange({
    id: id(165), kind: "transfer", state: "approved",
    effective_at: isoOffset(-2), proposed_at: isoOffset(-3), decided_at: isoOffset(-2),
    details: { roles: ["analyst"] },
  });
  const transferredView = await mount(t, {
    mode: "S21.1",
    staff: { ...signerStaff, roles: ["analyst"], qualification_required: false, review_due_at: null },
    history: [baseQual, baseTraining, liveGrant, transfer],
    effective_access: [],
  });
  const transferredPanel = transferredView.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(transferredPanel.getAttribute("data-specific-state"), "權限有效");
  assert.match(transferredPanel.textContent, /已核准未生效 0 筆／目前生效 0 筆/);
  assert.match(transferredPanel.textContent, /已到期或失效 1 筆/);
});

test("F3 slices employment and access periods on effective hire, departure, and transfer", async (t) => {
  const preQual = makeChange({
    id: id(170), effective_at: isoOffset(-30), proposed_at: isoOffset(-31), decided_at: isoOffset(-30),
    details: { credential_id: id(400), valid_until: isoOffset(30) },
  });
  const preReturnedQual = makeChange({
    id: id(171), kind: "qualification", state: "returned",
    effective_at: isoOffset(-25), proposed_at: isoOffset(-26), decided_at: isoOffset(-25),
    details: { credential_id: id(401), valid_until: isoOffset(30) },
  });
  const preTraining = makeChange({
    id: id(172), kind: "training", effective_at: isoOffset(-30), proposed_at: isoOffset(-31), decided_at: isoOffset(-30),
    details: { course_code: "analyst_report", valid_until: isoOffset(30) },
  });
  const preReturnedTraining = makeChange({
    id: id(173), kind: "training", state: "returned",
    effective_at: isoOffset(-20), proposed_at: isoOffset(-21), decided_at: isoOffset(-20),
    details: { course_code: "ethics_extra", valid_until: isoOffset(30) },
  });
  const preReview = makeChange({
    id: id(174), kind: "review", effective_at: isoOffset(-28), proposed_at: isoOffset(-29), decided_at: isoOffset(-28),
    details: { review_due_at: isoOffset(30) },
  });
  const departure = makeChange({
    id: id(175), kind: "departure", effective_at: isoOffset(-10), proposed_at: isoOffset(-11), decided_at: isoOffset(-10),
    details: {},
  });
  const rehire = makeChange({
    id: id(176), kind: "hire", effective_at: isoOffset(-5), proposed_at: isoOffset(-6), decided_at: isoOffset(-5),
    details: { roles: ["analyst_signer"] },
  });
  const rehireHistory = [preQual, preReturnedQual, preTraining, preReturnedTraining, preReview, departure, rehire];
  const rehireStaff = { ...signerStaff, employment: "active", qualification_required: true, review_due_at: null };

  const s191 = await mount(t, { mode: "S19.1", staff: rehireStaff, history: rehireHistory });
  const s191Panel = s191.doc.querySelector('[data-ux5-screen="S19.1"]');
  assert.equal(s191Panel.getAttribute("data-specific-state"), "待核驗／未生效");
  assert.match(s191Panel.textContent, /尚未登錄有效期限/);
  const fixQualBtn = [...s191Panel.querySelectorAll("button")].find((b) => b.textContent === "補正資格證明");
  assert.equal(fixQualBtn.disabled, true);

  const s192 = await mount(t, { mode: "S19.2", staff: rehireStaff, history: rehireHistory });
  const s192Panel = s192.doc.querySelector('[data-ux5-screen="S19.2"]');
  assert.equal(s192Panel.getAttribute("data-specific-state"), "待完成");
  assert.match(s192Panel.textContent, /尚未提交完成證明/);

  const s211 = await mount(t, { mode: "S21.1", staff: rehireStaff, history: rehireHistory });
  const s211Panel = s211.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(s211Panel.getAttribute("data-specific-state"), "職責衝突／資格不足");
  assert.match(s211Panel.textContent, /尚未完成職權定期複核/);
  assert.match(s211Panel.textContent, /簽署資格未生效或已過期/);
  assert.match(s211Panel.textContent, /未完成有效必要訓練/);

  // Transfer preserves qualification & training while clearing grant & review
  const preGrant = makeChange({
    id: id(177), kind: "grant", state: "approved",
    effective_at: isoOffset(-20), proposed_at: isoOffset(-21), decided_at: isoOffset(-20),
    details: {
      role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
      resource_id: id(503), valid_until: isoOffset(20),
    },
  });
  const transfer = makeChange({
    id: id(178), kind: "transfer", state: "approved",
    effective_at: isoOffset(-3), proposed_at: isoOffset(-4), decided_at: isoOffset(-3),
    details: { roles: ["analyst_signer"] },
  });
  const transferHistory = [preQual, preTraining, preReview, preGrant, transfer];
  const t191 = await mount(t, { mode: "S19.1", staff: rehireStaff, history: transferHistory });
  assert.equal(t191.doc.querySelector('[data-ux5-screen="S19.1"]').getAttribute("data-specific-state"), "有效");
  const t192 = await mount(t, { mode: "S19.2", staff: rehireStaff, history: transferHistory });
  assert.equal(t192.doc.querySelector('[data-ux5-screen="S19.2"]').getAttribute("data-specific-state"), "已完成（有效）");
  const t211 = await mount(t, { mode: "S21.1", staff: rehireStaff, history: transferHistory, effective_access: [] });
  const t211Panel = t211.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(t211Panel.getAttribute("data-specific-state"), "職責衝突／資格不足");
  assert.match(t211Panel.textContent, /尚未完成職權定期複核/);
  assert.equal(t211Panel.textContent.includes("簽署資格未生效或已過期"), false);
  assert.equal(t211Panel.textContent.includes("未完成有效必要訓練"), false);
  assert.match(t211Panel.textContent, /已核准未生效 0 筆/);
  assert.match(t211Panel.textContent, /已到期或失效 1 筆/);
});

test("F4 S21.1 mirrors _qualification_denial for missing review_due_at and missing/expired required training", async (t) => {
  const validQual = makeChange({ id: id(180) });
  const validTraining = makeChange({
    id: id(181), kind: "training",
    details: { course_code: "analyst_report", valid_until: isoOffset(30) },
  });
  const expiredTraining = makeChange({
    id: id(182), kind: "training", effective_at: isoOffset(-30), proposed_at: isoOffset(-31), decided_at: isoOffset(-30),
    details: { course_code: "analyst_report", valid_until: isoOffset(-1) },
  });

  // 1. Missing review + missing training
  const bothMissing = await mount(t, {
    mode: "S21.1",
    staff: { ...signerStaff, qualification_required: true, review_due_at: null },
    history: [validQual],
  });
  const p1 = bothMissing.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(p1.getAttribute("data-specific-state"), "職責衝突／資格不足");
  assert.match(p1.textContent, /尚未完成職權定期複核/);
  assert.match(p1.textContent, /未完成有效必要訓練/);
  assert.equal(p1.textContent.includes("目前無阻擋"), false);

  // 2. Missing review only
  const noReview = await mount(t, {
    mode: "S21.1",
    staff: { ...signerStaff, qualification_required: true, review_due_at: null },
    history: [validQual, validTraining],
  });
  const p2 = noReview.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(p2.getAttribute("data-specific-state"), "職責衝突／資格不足");
  assert.match(p2.textContent, /尚未完成職權定期複核/);
  assert.equal(p2.textContent.includes("未完成有效必要訓練"), false);

  // 3. Expired training only
  const badTraining = await mount(t, {
    mode: "S21.1",
    staff: { ...signerStaff, qualification_required: true, review_due_at: isoOffset(30) },
    history: [validQual, expiredTraining],
  });
  const p3 = badTraining.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(p3.getAttribute("data-specific-state"), "職責衝突／資格不足");
  assert.match(p3.textContent, /未完成有效必要訓練/);
  assert.equal(p3.textContent.includes("尚未完成職權定期複核"), false);

  // 4. Positive control: all three satisfied -> 權限有效 / 目前無阻擋
  const ok = await mount(t, {
    mode: "S21.1",
    staff: { ...signerStaff, qualification_required: true, review_due_at: isoOffset(30) },
    history: [validQual, validTraining],
  });
  const p4 = ok.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(p4.getAttribute("data-specific-state"), "權限有效");
  assert.match(p4.textContent, /目前無阻擋/);

  // 5. Non-signing control: qualification_required=false -> 權限有效
  const nonSigning = await mount(t, {
    mode: "S21.1",
    staff: { ...signerStaff, roles: ["analyst"], qualification_required: false, review_due_at: null },
    history: [],
  });
  assert.equal(nonSigning.doc.querySelector('[data-ux5-screen="S21.1"]').getAttribute("data-specific-state"), "權限有效");
});

test("F1 server-redacted payload renders restricted conflict count without raw history rows", async (t) => {
  const s191 = await mount(t, {
    mode: "S19.1",
    identity: hrMaker,
    history: [makeChange({ id: id(190) })],
    disclosures_redacted: true,
    active_conflict_count: 2,
  });
  const s191Panel = s191.doc.querySelector('[data-ux5-screen="S19.1"]');
  assert.equal(s191Panel.getAttribute("data-specific-state"), "有效");
  assert.match(s191Panel.textContent, /有 2 筆未解除限制/);
  assert.match(s191.doc.body.textContent, /已依權限隱藏個人交易明細/);

  const s193 = await mount(t, {
    mode: "S19.3",
    identity: hrMaker,
    history: [makeChange({ id: id(191) })],
    disclosures_redacted: true,
    active_conflict_count: 2,
  });
  const s193Panel = s193.doc.querySelector('[data-ux5-screen="S19.3"]');
  assert.equal(s193Panel.getAttribute("data-specific-state"), "無權限");
  assert.match(s193Panel.textContent, /此人員目前有 2 筆受限標的限制（明細已遮罩）/);
  assert.match(s193.doc.body.textContent, /已依權限隱藏個人交易明細/);
});

test("G6 WorkRow shows assignee_signing_block to research supervisor without signing link or trade leaks", async (t) => {
  const supervisor = {
    key: "res-sup", actor_id: id(4), actor_type: "human", group: "合成", label: "研究主管",
    roles: ["research_supervisor"], authorization: "synthetic-res-sup",
  };
  const baseWork = {
    tenant_id: id(999),
    title: "合成研究報告",
    instruments: ["TWSE:2330"],
    revision: 2,
    assignee_id: signerStaff.staff_id,
    state: "ready_to_sign",
    expires_at: isoOffset(5),
    signing_block: "PEOPLE_ROLE_OUT_OF_SCOPE",
    allowed_actions: ["assign"],
    eligible_assignees: [],
    history: [],
  };
  const items = [
    { ...baseWork, report_version_id: id(601), title: "衝突待辦", assignee_signing_block: "PEOPLE_INSTRUMENT_CONFLICT" },
    { ...baseWork, report_version_id: id(602), title: "離職待辦", assignee_signing_block: "PEOPLE_EMPLOYMENT_INACTIVE" },
    { ...baseWork, report_version_id: id(603), title: "過期待辦", assignee_signing_block: "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING" },
    { ...baseWork, report_version_id: id(604), title: "正常待辦", assignee_signing_block: null },
  ];
  const view = await mount(t, {
    mode: "S19.1",
    identity: supervisor,
    identities: [...roster, supervisor],
    allowed_changes: [],
    workItems: items,
  });
  await until(() => view.doc.querySelector("#people-research-work .people-work"));
  const rows = [...view.doc.querySelectorAll("#people-research-work .people-work")];
  assert.equal(rows.length, 4);
  assert.match(rows[0].textContent, /本人簽署狀態：職務或核准資源範圍不符/);
  assert.match(rows[0].textContent, /承辦人受阻：有未解除的標的利益衝突/);
  assert.match(rows[1].textContent, /承辦人受阻：任職未生效或已離職/);
  assert.match(rows[2].textContent, /承辦人受阻：資格缺少或已到期/);
  assert.equal(rows[3].textContent.includes("承辦人受阻"), false);
  assert.equal(view.doc.querySelector('#people-research-work a[href*="/sign"]'), null);
});

test("G8 S21.1 single-resource revoke leaves sibling grant active and tracks ended count", async (t) => {
  const validQual = makeChange({ id: id(192), effective_at: isoOffset(-30), proposed_at: isoOffset(-31), decided_at: isoOffset(-30) });
  const validTraining = makeChange({
    id: id(193), kind: "training", effective_at: isoOffset(-30), proposed_at: isoOffset(-31), decided_at: isoOffset(-30),
    details: { course_code: "analyst_report", valid_until: isoOffset(30) },
  });
  const grantA = makeChange({
    id: id(194), kind: "grant", state: "approved",
    effective_at: isoOffset(-10), proposed_at: isoOffset(-11), decided_at: isoOffset(-10),
    details: {
      role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
      resource_id: id(701), valid_until: isoOffset(20),
    },
  });
  const grantB = makeChange({
    id: id(195), kind: "grant", state: "approved",
    effective_at: isoOffset(-10), proposed_at: isoOffset(-11), decided_at: isoOffset(-10),
    details: {
      role: "analyst_signer", purpose: "analyst_report", classification: "research_confidential",
      resource_id: id(702), valid_until: isoOffset(20),
    },
  });
  const revokeA = makeChange({
    id: id(196), kind: "revoke", state: "approved",
    effective_at: isoOffset(-2), proposed_at: isoOffset(-3), decided_at: isoOffset(-2),
    details: { role: "analyst_signer", resource_id: id(701) },
  });
  const view = await mount(t, {
    mode: "S21.1",
    history: [validQual, validTraining, grantA, grantB, revokeA],
    effective_access: [grantB.id],
  });
  const panel = view.doc.querySelector('[data-ux5-screen="S21.1"]');
  assert.equal(panel.getAttribute("data-specific-state"), "權限有效");
  assert.match(panel.textContent, /已核准未生效 0 筆／目前生效 1 筆／已到期或失效 1 筆/);
});
