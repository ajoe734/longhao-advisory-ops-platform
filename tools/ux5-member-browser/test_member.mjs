import test from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { checkAdoption, checkCommand, checkOutcome, collectObservation, fallbackTargets, privateRow } from "./member.mjs";

test("the observed command must bind the original version, a key and no inferred trade", () => {
  const headers = { "if-match": '"3"', "idempotency-key": "synthetic" };
  const body = { adoption: "adopted", executed_at: null };
  checkAdoption(headers, body, 3);
  assert.throws(() => checkAdoption(headers, body, 4));
  assert.throws(() => checkAdoption({ ...headers, "idempotency-key": "" }, body, 3));
  assert.throws(() => checkAdoption(headers, { ...body, executed_at: "2026-01-01" }, 3));
});

const fixture = {
  contract: "contract", customer: "owner", advisor: "advisor", decision: "advice", snapshot: "source",
  publication: "publication", report: "report", request: "original", source: "new",
  policy_version: "test", policy_sha256: "a".repeat(64),
};
const headers = { "if-match": '"5"', "idempotency-key": "synthetic-key" };
const root = "/api/v1/member-portfolio-workspaces/contract";
function write(name, suffix, body, actualHeaders = headers) {
  checkCommand(name, root + suffix, actualHeaders, body, 5, fixture);
}

test("only a lookup of the original mapping and an explicit matching grant are authorized", () => {
  write("reconcile", "/reference-requests/original/reconcile", {});
  assert.throws(() => write("reconcile", "/reference-requests/other/reconcile", {}));
  assert.throws(() => write("reconcile", "/reference-requests", { advisor_id: "advisor" }));
  const scopes = ["member_portfolio_analysis", "member_execution_reporting"];
  const policy = { policy_version: "test", policy_sha256: fixture.policy_sha256 };
  write("grant", "/authorization", { ...policy, scopes });
  write("withdraw", "/authorization", { ...policy, scopes: [] });
  assert.throws(() => write("grant", "/authorization", { ...policy, scopes: [...scopes, "internal_business_analysis"] }));
  assert.throws(() => write("withdraw", "/authorization", { ...policy, scopes }));
  assert.throws(() => write("withdraw", "/authorization", { ...policy, scopes: [] }, { ...headers, "if-match": '"6"' }));
  assert.throws(() => write("sign", "/signature", {}));
  assert.throws(() => write("publish", "/publications", {}));
});

test("conflicting data requires the new source and the reason, stale versions cannot bind", () => {
  const body = { advisor_id: "advisor", source_snapshot_id: "new" };
  write("bind", "/portfolio", body);
  write("resolve", "/portfolio", { ...body, conflict_resolution_reason: "已向來源核對新快照" });
  assert.throws(() => write("resolve", "/portfolio", body));
  assert.throws(() => write("bind", "/portfolio", { ...body, source_snapshot_id: "source" }));
  assert.throws(() => write("bind", "/portfolio", body, { ...headers, "if-match": '"4"' }));
  assert.throws(() => write("bind", "/portfolio", body, { ...headers, "idempotency-key": " " }));
});

test("the private decision must match the displayed owner, snapshot, report and publication", () => {
  const data = { contract_id: "contract", customer_id: "owner", portfolio: { source_snapshot_id: "source" },
    decisions: [{ decision_id: "advice", publication_id: "publication", report_version_id: "report" }] };
  assert.equal(privateRow(data, fixture), data.decisions[0]);
  for (const key of ["contract", "customer", "snapshot", "decision", "publication", "report"])
    assert.throws(() => privateRow(data, { ...fixture, [key]: "wrong" }));
  assert.throws(() => privateRow({ ...data, decisions: [] }, fixture));
});

test("without a grant self-report, execution, profit and purpose stay separate", () => {
  const denied = { decision_id: "advice", purpose: "service", unavailable: "access_denied",
    adoption_status: "adopted", execution_status: "unknown", member_return_bps: null,
    net_profit_minor: null, verified_execution: null, evidence_ref: null };
  checkOutcome("unknown", denied, fixture);
  checkOutcome("unverified", { ...denied, execution_status: "member_reported" }, fixture);
  checkOutcome("purposeDenied", { ...denied, purpose: "internal_business_analysis", adoption_status: "unknown" }, fixture);
  assert.throws(() => checkOutcome("purposeDenied", denied, fixture));
  assert.throws(() => checkOutcome("unknown", { ...denied, unavailable: "no_provider" }, fixture));
  assert.throws(() => checkOutcome("unverified", denied, fixture));
  for (const key of ["net_profit_minor", "member_return_bps", "verified_execution", "evidence_ref"])
    assert.throws(() => checkOutcome("unknown", { ...denied, [key]: 0 }, fixture));
});

test("cost gaps, new versions and a reversal are checked against actual result fields", () => {
  const base = { decision_id: "advice", purpose: "service", unavailable: null, verified_execution: true,
    source_kind: "verified_member_statement", period_start: "start", period_end: "end", observed_at: "now",
    method: "method", version: 1, currency: "TWD", net_profit_minor: 700, gaps: [],
    model_reference: { kind: "model" }, pool_reference: { kind: "pool" },
    return_method_status: "TBD", member_return_bps: null };
  checkOutcome("verified", base, fixture);
  assert.throws(() => checkOutcome("verified", { ...base, member_return_bps: 111 }, fixture));
  const partial = { ...base, net_profit_minor: null, gaps: ["cash_flow", "costs"] };
  checkOutcome("incomplete", partial, fixture);
  assert.throws(() => checkOutcome("incomplete", { ...partial, net_profit_minor: 0 }, fixture));
  checkOutcome("completed", { ...base, version: 2, previous_version: 1 }, fixture);
  const revision = { ...base, version: 2, previous_version: 1, net_profit_minor: -600,
    change_minor: -1300, original_net_profit_minor: 700, correction_reason: "valuation_adjusted" };
  checkOutcome("corrected", revision, fixture);
  for (const key of ["original_net_profit_minor", "change_minor", "net_profit_minor", "previous_version"])
    assert.throws(() => checkOutcome("corrected", { ...revision, [key]: 0 }, fixture));
});

function fakeLocator(label, { visible = true, text = "決策詳情內容", height = 400, parentText = "父層中文內容", log = [] } = {}) {
  const el = {
    innerText: text,
    parentElement: { innerText: parentText },
    getBoundingClientRect: () => ({ height }),
    scrollIntoView: opts => { log.push({ event: "scroll", label, block: opts.block }); },
  };
  const node = {
    label,
    first: () => node,
    waitFor: async () => {
      log.push({ event: "wait", label, visible });
      if (!visible) throw new Error(`not visible: ${label}`);
    },
    evaluate: async fn => {
      const prevWindow = globalThis.window;
      globalThis.window = { innerHeight: 900 };
      try {
        return fn(el);
      } finally {
        if (prevWindow === undefined) delete globalThis.window;
        else globalThis.window = prevWindow;
      }
    },
  };
  return node;
}

test("fallbackTargets prioritizes the evaluated region for every screen and F4 step", () => {
  const mk = (bySelector = {}) => ({
    page: { locator: sel => bySelector[sel] ?? fakeLocator(sel) },
    panel: fakeLocator("panel"),
    drawer: fakeLocator("drawer"),
    card: fakeLocator("card"),
  });
  const ctx = mk();
  const labels = list => list.map(item => item.label);
  assert.deepEqual(
    labels(fallbackTargets({ screen: "S10.1", name: "snapshot" }, ctx)),
    [".decision-detail .decision-facts", ".decision-detail", "main", "body"],
  );
  assert.deepEqual(
    labels(fallbackTargets({ screen: "S10.1", name: "supported" }, ctx)),
    [".decision-detail .decision-facts", ".decision-detail", "main", "body"],
  );
  assert.deepEqual(
    labels(fallbackTargets({ screen: "S10.1", name: "revision" }, ctx)),
    [".decision-detail", "main", "body"],
  );
  assert.deepEqual(
    labels(fallbackTargets({ screen: "S10.1", name: "changed" }, ctx)),
    ['.decision-detail [aria-label="來源現況與對客影響"]', ".decision-detail", "main", "body"],
  );
  for (const name of ["unread", "read", "deliveryUnknown", "stages"]) {
    assert.deepEqual(
      labels(fallbackTargets({ screen: "S10.2", name }, ctx)),
      ["card", "panel", "main", "body"],
    );
  }
  assert.deepEqual(labels(fallbackTargets({ screen: "S09.2", name: "unmapped" }, ctx)), ["drawer", "panel", "main", "body"]);
  assert.deepEqual(labels(fallbackTargets({ screen: "S09.1", name: "contract" }, ctx)), ["panel", "main", "body"]);
});

test("collectObservation scrolls, extracts visible text and screenshots on both success and failure paths", async () => {
  const folder = mkdtempSync(join(tmpdir(), "ux5-member-obs-"));
  try {
    const fakeBytes = Buffer.from("synthetic-png-bytes");
    // Success path
    const okLog = [];
    const target = fakeLocator("target", { text: "研究版本已關聯", log: okLog });
    const okCurrent = { status: "failed" };
    const okPage = { screenshot: async opts => { okLog.push({ event: "shot", path: opts.path }); return fakeBytes; } };
    const okCaptured = await collectObservation(target, [], {
      page: okPage, folder, file: "ok.png", current: okCurrent, mask: [],
    });
    assert.equal(okCaptured, true);
    assert.equal(okCurrent.visible, "研究版本已關聯");
    assert.equal(okCurrent.image, "ok.png");
    assert.match(okCurrent.sha256, /^[0-9a-f]{64}$/);
    assert.deepEqual(okLog.map(x => x.event), ["wait", "scroll", "shot"]);
    assert.equal(okLog[1].block, "center");

    // Failure path across F4 steps: skips hidden first candidate, uses tall-block start scroll,
    // preserves status="failed" and original error.
    for (const [stepName, expectedLabel] of [
      ["supported", ".decision-detail"],
      ["revision", ".decision-detail"],
      ["snapshot", ".decision-detail .decision-facts"],
      ["unread", "card"],
      ["read", "card"],
      ["deliveryUnknown", "card"],
      ["stages", "card"],
    ]) {
      const failLog = [];
      const fallbacks = stepName === "supported"
        ? [
          fakeLocator(".decision-detail .decision-facts", { visible: false, log: failLog }),
          fakeLocator(".decision-detail", { visible: true, text: "可覆核案件詳情", height: 820, log: failLog }),
          fakeLocator("main", { visible: true, log: failLog }),
        ]
        : [
          fakeLocator(expectedLabel, { visible: true, text: `可見區塊-${stepName}`, height: 320, log: failLog }),
          fakeLocator("main", { visible: true, log: failLog }),
        ];
      const failCurrent = { status: "failed", error: "original assertion failure" };
      const failPage = { screenshot: async opts => { failLog.push({ event: "shot", path: opts.path }); return fakeBytes; } };
      const captured = await collectObservation(null, fallbacks, {
        page: failPage, folder, file: `${stepName}.png`, current: failCurrent, mask: [],
      });
      assert.equal(captured, true);
      assert.equal(failCurrent.status, "failed");
      assert.equal(failCurrent.error, "original assertion failure");
      assert.equal(failCurrent.image, `${stepName}.png`);
      assert.match(failCurrent.visible, /[一-鿿]/);
      const scrollEvt = failLog.find(x => x.event === "scroll");
      assert.equal(scrollEvt.label, expectedLabel);
      assert.equal(scrollEvt.block, stepName === "supported" ? "start" : "center");
      assert.ok(failLog.findIndex(x => x.event === "scroll") < failLog.findIndex(x => x.event === "shot"));
    }
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});

// pytest supplies in-memory TestClient responses. No server, browser or receipt writer.
if (process.argv.includes("--dom")) {
  const { readFileSync } = await import("node:fs");
  const { matchingWindow, script, until, button } = await import("../../apps/admin/tests/matching-host.mjs");
  const { checkComparison, inspectEmpty, inspectResearch, inspectSupported, sourceLabel } = await import("./member.mjs");

  // The M06 component has a projection contract, but the base S10.1 route does
  // not mount it. Render it in isolation. Never insert this into the tested app.
  async function isolatedComparison(win, revision, sample) {
    const { createRequire } = await import("node:module");
    const { fileURLToPath } = await import("node:url");
    const admin = new URL("../../apps/admin/", import.meta.url);
    const load = createRequire(new URL("package.json", admin));
    const [bundle] = await load("vite").build({
      root: fileURLToPath(admin), logLevel: "error",
      define: { "process.env.NODE_ENV": JSON.stringify("production") },
      build: { write: false, sourcemap: false, lib: {
        entry: "src/features/agora_review/RevisionCompare.tsx", formats: ["iife"], name: "Comparison",
      } },
    });
    const { RevisionCompare } = win.eval(bundle.output.find(item => item.type === "chunk").code + "\nComparison");
    const markup = load("react-dom/server").renderToStaticMarkup(
      load("react").createElement(RevisionCompare, { state: { kind: "ready", value: revision } }));
    const root = win.document.createElement("div");
    root.innerHTML = markup;
    const shown = root.querySelector('[aria-labelledby="revision-compare-title"]').textContent;
    checkComparison(shown, sample);
    assert.throws(() => checkComparison(shown.replace(sample.diff_summary[1], ""), sample));
  }

  // The small subset used by the shared observations. Resolve against the live React
  // tree on every access, including after a select changes the available controls.
  function scope(root) {
    function locate(query, description) {
      const one = () => {
        const nodes = query();
        assert.equal(nodes.length, 1, String(description));
        return nodes[0];
      };
      function change(value, type) {
        const node = one();
        assert.ok(!node.matches(":disabled"));
        Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node), "value").set.call(node, value);
        node.dispatchEvent(new node.ownerDocument.defaultView.Event(type, { bubbles: true }));
        assert.equal(node.value, value);
      }
      return {
        waitFor: async () => {
          await until(() => query().length).catch(() => assert.fail("missing " + description));
          one();
        },
        filter: ({ hasText }) => locate(() => query().filter(node => node.textContent.includes(hasText)), hasText),
        innerText: () => one().textContent, count: () => query().length,
        isEnabled: () => !one().matches(":disabled"),
        selectOption: value => change(value, "change"), fill: value => change(value, "input"),
      };
    }
    const all = selector => [...root.querySelectorAll(selector)];
    return {
      innerText: () => root.textContent,
      locator: selector => locate(() => all(selector), selector),
      getByLabel: label => locate(() => all("label").filter(node => node.firstChild.textContent.trim() === label)
        .map(node => node.control), label),
      getByText: label => locate(() => all("*").filter(node => {
        const matches = el => typeof label === "string" ? el.textContent.trim() === label : label.test(el.textContent);
        return matches(node) && ![...node.children].some(matches);
      }), label),
    };
  }

  for (const { name, role, sample, responses, path, revision } of JSON.parse(readFileSync(0, "utf8"))) {
    test("compiled admin with FastAPI " + name, async t => {
      const empty = name === "noService" || name === "denied";
      const hash = empty ? "/entitlements" : "/research/candidates/decision-inbox?case=" + sample.case;
      const win = matchingWindow(t, "https://example.invalid/admin/?as=" + role + "#" + hash);
      const doc = win.document;
      const requests = [], unexpected = [];
      const actor = responses["/internal/platform/dev-identities"].result.items.find(row => row.key === role);
      win.fetch = async (url, init = {}) => {
        const key = url.replace(/\?$/, "");
        const response = responses[key];
        if (!response || (init.method ?? "GET") !== "GET" ||
          (key.startsWith("/api/") && new Headers(init.headers).get("authorization") !== actor.authorization)) {
          unexpected.push(key);
          throw new Error("unplanned API call");
        }
        requests.push(key);
        return Response.json(response.result, { status: response.status, headers: response.headers });
      };
      win.eval(script);
      const statusPath = path + "/source-status";
      const current = { request: responses[path], source: responses[statusPath] };
      await until(() => requests.includes(path) || unexpected.length);
      assert.deepEqual(unexpected, []);
      if (empty) {
        await until(() => doc.querySelector("#member-withdrawal-heading") &&
          !doc.body.textContent.includes("載入可撤回授權") && doc.body.textContent.includes("目前沒有可檢視的親帶契約。"));
      } else if (name === "researchDenied") {
        await until(() => doc.querySelector('.decision-detail [data-state="denied"]'));
      } else {
        const ready = () => doc.querySelector('.decision-detail [aria-label="來源現況與對客影響"] dd');
        await until(ready);
        if (["changed", "unsupported"].includes(name)) {
          const count = requests.filter(key => key === statusPath).length;
          button(doc, "重新查詢來源現況").click();
          await until(() => ready() && requests.filter(key => key === statusPath).length > count);
        }
      }
      const panel = doc.querySelector("#ux4-12");
      const observe = async () => {
        const target = empty ? await inspectEmpty(scope(panel), name, sample, current)
          : await inspectResearch(scope(doc), name, sample, current);
        await target.waitFor();
      };
      if (name === "revision") {
        assert.equal(revision.id, sample.revision);
        assert.equal(revision.review_case_id, sample.review);
        if (doc.querySelector('.decision-detail [aria-labelledby="revision-compare-title"]')) await observe();
        else await assert.rejects(observe(), /missing .*revision-compare-title/);
        await isolatedComparison(win, revision, sample);
      } else if (name === "supported") {
        if (!current.request.result.member_binding.source_snapshot_id) {
          await assert.rejects(observe(), { code: "ERR_ASSERTION" });
          await (await inspectSupported(scope(doc), sample, current.request.result)).waitFor();
        } else await observe();
        assert.equal(doc.querySelector(".decision-command select").value, "link_research");
        assert.equal(doc.querySelectorAll(".decision-command select")[1].value, sample.shared_report);
        await assert.rejects(inspectSupported(scope(doc), { ...sample, shared_report: "wrong" },
          current.request.result), /missing applicable shared version/);
      } else if (name === "changed") {
        const state = current.source.result.source.state;
        await sourceLabel(scope(doc), state);
        await assert.rejects(sourceLabel(scope(doc), "current"), /expected a blocked source/);
        if (current.request.result.allowed_actions.includes("supplement")) {
          // The unintegrated product still offers a handoff after a profile change.
          assert.equal(state, "changed");
          await assert.rejects(observe(), /stale decision still offers research handoff/);
        } else await observe();
      } else {
        await observe();
        if (name === "noService") {
          const revoke = button(panel, "撤回這筆授權");
          revoke.disabled = true;
          await assert.rejects(observe());
          revoke.disabled = false;
          const table = doc.createElement("div");
          table.className = "member-table";
          table.textContent = sample.contract;
          panel.append(table);
          await assert.rejects(observe());
        } else if (name === "denied" || name === "researchDenied") {
          (panel ?? doc.body).append(sample.snapshot);
          await assert.rejects(observe());
        } else if (name === "unsupported") {
          const select = doc.querySelector(".decision-command select");
          assert.equal(select.value, "supplement");
          assert.match(doc.querySelector(".decision-command textarea").value, /補足個別分析/);
          select.add(new win.Option("錯誤開放引用", "link_research"));
          await assert.rejects(observe());
        }
      }
      assert.deepEqual(unexpected, []);
    });
  }
}
