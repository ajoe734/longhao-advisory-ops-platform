import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const root = fileURLToPath(admin);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const outDir = await mkdtemp(join(root, "node_modules/.audit-deadline-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: { entry: "src/screens/audit.tsx", formats: ["cjs"], fileName: () => "audit.cjs" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { AuditEvidenceWorkspace } = require(join(outDir, "audit.cjs"));

const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const plan = {
  id: id(1), title: "合成年度計畫", kind: "annual", state: "fieldwork", version: 10,
  lead_id: id(2), reviewer_id: id(3),
};
const due = "2028-02-29";
const open = {
  id: id(4), title: "合成缺失", description: "請補齊佐證", owner_id: id(5), responsible_unit: "finance",
  severity: "medium", due_on: due, state: "open", submissions: [], reviews: [],
};
const first = {
  id: id(6), actor_id: open.owner_id, at: "2028-02-28T12:00:00Z",
  summary: "第一次改善", evidence_text: "合成證據甲", sha256: "a".repeat(64),
};
const rejected = {
  actor_id: plan.reviewer_id, at: "2028-03-01T01:00:00Z", decision: "return",
  submission_sha256: first.sha256, note: "請補異人核對紀錄",
};
const second = {
  ...first, id: id(7), at: "2028-03-01T03:00:00Z",
  summary: "第二次改善", evidence_text: "合成證據乙", sha256: "b".repeat(64),
};
const accepted = {
  ...rejected, at: "2028-03-01T05:00:00Z", decision: "close",
  submission_sha256: second.sha256, note: "已查核改善有效",
};
const submitted = { ...open, state: "submitted", submissions: [first] };
const returned = { ...submitted, state: "returned", reviews: [rejected] };
const resubmitted = { ...returned, state: "submitted", submissions: [first, second] };
const closed = { ...resubmitted, state: "closed", reviews: [rejected, accepted] };

async function mount(t, owner, finding, now = "2028-03-02T00:00:00Z") {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: Date.parse(now) });
  const path = "/api/v1/audit";
  const responses = {
    [path + "/workspace"]: {
      plans: owner ? [] : [plan], reviewers: [], owners: [], next_cursor: null,
      assignments: owner ? [{ ...finding, plan_id: plan.id, version: plan.version }] : [],
    },
  };
  if (!owner) {
    responses[path + "/events?limit=50"] = { items: [], next_cursor: null };
    responses[path + "/plans/" + plan.id] = {
      ...plan, objective: "合成查核", policy_status: "TBD", period_start: "2028-01-01", period_end: "2028-02-01",
      scopes: [{ aggregate_type: "invoice", aggregate_id: id(8) }], scope_sha256: "c".repeat(64),
      samples: [], workpapers: [{ id: id(9), title: "合成底稿", sample_ids: [] }],
      findings: [{ ...finding, workpaper_id: id(9), created_by: plan.lead_id, created_at: "2028-02-02T00:00:00Z" }],
      allowed_actions: finding.state === "submitted" ? ["review_audit_finding"] : [],
    };
  }
  // Return the actual objects to AuditApi.unpack so mutations are observable.
  const original = structuredClone(responses);
  const calls = [];
  const fetcher = async (url, init) => {
    calls.push([init.method ?? "GET", url]);
    return { ok: true, json: async () => responses[url] };
  };
  const app = createRoot(document.querySelector("main"));
  t.after(async () => {
    await act(async () => app.unmount());
    const gets = owner ? ["/workspace"] : ["/events?limit=50", "/workspace", "/plans/" + plan.id];
    assert.deepEqual(calls, gets.map(route => ["GET", path + route]));
    assert.deepEqual(responses, original);
  });
  const identity = { roles: [owner ? "control_remediation_owner" : "internal_auditor"] };
  await act(async () => app.render(createElement(AuditEvidenceWorkspace, { identity, fetcher })));
  if (!owner) {
    for (const label of ["稽核計畫與改善", plan.title]) {
      const button = [...document.querySelectorAll("button")].find(node => node.textContent.startsWith(label));
      assert.ok(button && !button.disabled, label);
      await act(async () => button.click());
    }
  }
  const details = document.querySelector(owner ? '[aria-label="我的缺失改善"] details' : "#audit-finding-" + finding.id);
  assert.ok(details);
  await act(async () => details.querySelector("summary").click());
  assert.ok(details.open);
  return details;
}

function checkDeadline(details, status) {
  const text = details.textContent;
  assert.deepEqual(text.match(/未到期|今日到期|已逾期/g) ?? [], status ? [status] : [], text);
  assert.match(text, /原改善期限（UTC）\s*2028-02-29/);
  assert.equal(text.split(due).length, 2);
  assert.equal(details.querySelector("time")?.dateTime, due);
}

for (const owner of [false, true]) {
  const entry = owner ? "我的缺失改善" : "稽核計畫";
  test(entry + " already overdue on first read", async t => {
    const details = await mount(t, owner, open);
    checkDeadline(details, "已逾期");
    assert.match(details.textContent, /待改善/);
    assert.doesNotMatch(details.textContent, /待獨立複查|退回補正|已結案/);
    const deadlineLine = [...details.querySelectorAll("p")].find(node => node.textContent.includes("原改善期限（UTC）"));
    assert.ok(deadlineLine);
    assert.doesNotMatch(deadlineLine.textContent, /展延|有效期限/);
  });
  for (const zone of ["Asia/Taipei", "America/Los_Angeles"]) {
    test(entry + " uses UTC through midnight in " + zone, async t => {
      const previous = process.env.TZ;
      process.env.TZ = zone;
      t.after(() => {
        if (previous === undefined) delete process.env.TZ;
        else process.env.TZ = previous;
      });
      const details = await mount(t, owner, open, "2028-02-28T23:59:59.999Z");
      assert.equal(new Date().getDate(), zone === "Asia/Taipei" ? 29 : 28);
      if (owner) details.querySelector('[name="summary"]').value = "改善草稿";
      checkDeadline(details, "未到期");
      await act(async () => t.mock.timers.tick(1));
      checkDeadline(details, "今日到期");
      await act(async () => t.mock.timers.tick(86_399_999));
      checkDeadline(details, "今日到期");
      await act(async () => t.mock.timers.tick(1));
      checkDeadline(details, "已逾期");
      assert.match(details.textContent, /待改善/);
      assert.equal(details.querySelector("button[type=submit]")?.textContent, owner ? "提交改善證據" : undefined);
      if (owner) assert.equal(details.querySelector('[name="summary"]').value, "改善草稿");
    });
  }
  for (const finding of [submitted, returned, resubmitted]) {
    test(entry + " overdue " + finding.state + " after " + finding.submissions.length + " submission(s)", async t => {
      const details = await mount(t, owner, finding);
      checkDeadline(details, "已逾期");
      const text = details.textContent;
      assert.doesNotMatch(text, /已結案|複查結案|複查通過/);
      const pending = finding.state === "submitted";
      assert.match(text, pending ? /已提交改善證據，待獨立複查/ : /退回補正，待責任人重新提交/);
      const action = owner ? (pending ? undefined : "重新提送補正") : (pending ? "提交獨立複查" : undefined);
      assert.equal(details.querySelector("button[type=submit]")?.textContent, action);
      if (finding.reviews.length) assert.ok(text.includes(rejected.note));
      for (const row of finding.submissions) assert.ok(text.includes(row.summary) && text.includes(row.sha256));
    });
  }
  test(entry + " closed retains the original date and both review references", async t => {
    const details = await mount(t, owner, closed);
    checkDeadline(details, null);
    assert.match(details.textContent, /已結案/);
    assert.doesNotMatch(details.textContent, /逾期|待改善|待獨立複查|待責任人|未知/);
    assert.equal(details.querySelector("form"), null);
    for (const row of [rejected, accepted]) {
      const paragraph = [...details.querySelectorAll("p")].find(node => node.textContent.includes(row.note));
      for (const part of [row.at, row.actor_id, row.submission_sha256, row.decision === "close" ? "複查結案" : "退回補正"]) {
        assert.ok(paragraph.textContent.includes(part), part);
      }
    }
  });
  test(entry + " a previous return cannot confirm the latest submission", async t => {
    const details = await mount(t, owner, { ...returned, submissions: [first, second] });
    checkDeadline(details, "已逾期");
    assert.match(details.textContent, /退回補正，對應複查紀錄未知/);
    assert.ok(details.textContent.includes(rejected.note));
    assert.doesNotMatch(details.textContent, /已結案|複查結案/);
  });
  test(entry + " missing evidence never implies a successful review", async t => {
    const details = await mount(t, owner, { ...submitted, submissions: [] });
    assert.match(details.textContent, /提交紀錄未知，待獨立複查/);
    assert.doesNotMatch(details.textContent, /已提交改善證據|已結案|複查結案/);
  });
  test(entry + " closed without date or review details", async t => {
    const details = await mount(t, owner, { ...closed, due_on: null, reviews: [] });
    assert.match(details.textContent, /原改善期限（UTC）\s*未知/);
    assert.match(details.textContent, /已結案，對應複查紀錄未知/);
    assert.doesNotMatch(details.textContent, /逾期|待改善|複查結案/);
  });
  test(entry + " unrecognized state and decision cannot imply return or closure", async t => {
    const details = await mount(t, owner, { ...submitted, state: "other", reviews: [{ ...rejected, decision: "other" }] });
    checkDeadline(details, null);
    assert.match(details.textContent, /缺失狀態未知/);
    assert.match(details.textContent, /複查結果未知/);
    assert.doesNotMatch(details.textContent, /退回補正|待改善|已結案|複查結案/);
    assert.equal(details.querySelector("form"), null);
  });
  for (const due_on of [undefined, null, "", "2027-02-29", "2028-04-31", "2028-13-01", "2028-2-9", "2028-02-29T00:00:00Z"]) {
    test(entry + " unknown date " + JSON.stringify(due_on), async t => {
      const details = await mount(t, owner, { ...open, due_on });
      assert.match(details.textContent, /原改善期限（UTC）\s*未知/);
      assert.doesNotMatch(details.textContent, /逾期|未到期|今日到期|Invalid Date/);
      assert.equal(details.querySelector("time"), null);
    });
  }
}
