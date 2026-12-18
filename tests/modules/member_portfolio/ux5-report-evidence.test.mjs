// Real App, /entitlements, member workspace and M07 client. Only HTTP is synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { act, createElement } = require("react");
let out;
test.before(async () => {
  out = await mkdtemp(fileURLToPath(new URL(".ux5-report-evidence-", admin)));
  await build({
    root: fileURLToPath(admin), configFile: false, logLevel: "error",
    build: {
      outDir: out,
      lib: { entry: "src/App.tsx", formats: ["es"], fileName: () => "app.js" },
      rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
    },
  });
});
test.after(async () => { if (out) await rm(out, { recursive: true, force: true }); });

const base = "/api/v1/member-portfolio-workspaces";
const versions = "/api/v1/report-versions/";
const id = n => "10000000-0000-4000-8000-" + String(n).padStart(12, "0");
const contract = id(1);
const other = id(2);
const shared = id(11);
const supplement = id(12);
const history = id(13);
const when = "2026-12-01T00:00:00Z";
const open = "查閱報告證據";

function workspace(contract_id, member) {
  const decision = (n, research_kind, report_version_id) => ({
    decision_id: id(n), research_kind, report_version_id, decided_at: when,
    publication_id: report_version_id ? id(n + 10) : null, adoption_status: "unknown", execution_status: "unknown",
  });
  const portfolio = {
    member_portfolio_ref: contract_id === contract ? id(4) : id(5), advisor_id: id(60), profile_version: 1,
    agent_ref: "synthetic-agent", source_snapshot_id: id(61), source_ref: "synthetic-holdings",
    source_kind: "authorized_member_snapshot", source_as_of: when, source_received_at: when,
    source_valid_until: "2027-01-01T00:00:00Z", source_sha256: "2".repeat(64),
    investment_condition_ref: "synthetic-conditions", bound_at: when,
  };
  return {
    contract_id, customer_id: id(3), member_portfolio_ref: portfolio.member_portfolio_ref,
    version: 8, status: "active", policy_status: "TBD", policy_version: "synthetic-v1",
    policy_sha256: "a".repeat(64), policy_text: "合成政策",
    authorization: { id: id(6), version: 1, scopes: ["member_portfolio_analysis", "member_execution_reporting"],
      policy_version: "synthetic-v1", profile_version: 1, recorded_at: when },
    authorization_history: [], portfolio, source_history: [portfolio],
    entitlement_id: id(7), entitlement_valid_until: "2027-01-01T00:00:00Z",
    decisions: [decision(21, "shared", shared), decision(22, "supplemental", supplement),
      ...(member ? [] : [decision(23, null, null)])],
    adoption_reports: [{ id: id(8), decision_id: id(20), publication_id: id(30), adoption: "adopted",
      report_version_id: history, research_kind: "shared", recorded_at: when, authorization_version: 1,
      execution_evidence: { id: id(9), source: "member_self_report", executed_at: when } }],
    allowed_actions: member ? ["set_member_portfolio_authorization", "report_member_portfolio_adoption"]
      : ["bind_member_portfolio_source"],
  };
}

function report(version, extra = {}) {
  return {
    id: version, tenant_id: id(40), report_id: id(41), version_number: 3, version: 9,
    created_at: when, updated_at: when, allowed_actions: ["record_report_review", "freeze_report_version"],
    source_candidate_id: id(42), source_artifact_ref: {
      system: "pantheon", external_id: "source-" + version, kind: "research", version: "v2", checksum_sha256: "e".repeat(64),
    },
    decision_scope: null, report_asset_id: id(43), report_content_sha256: "a".repeat(64),
    bundle_manifest_asset_id: id(44), bundle_manifest_sha256: "b".repeat(64),
    state: "signed", signed_file_sha256: "c".repeat(64), signature_id: id(45), signed_at: when, frozen_at: when,
    channel_texts: [{ channel: "legendflow", locale: "zh-TW", body: "private-channel-text", body_sha256: "d".repeat(64),
      template_version: "1", recommendation_version_ids: [id(46)] }],
    audience_policy: { policy_id: id(47), policy_version: "1", service_codes: ["synthetic"],
      required_entitlement_state: "active", restriction_policy_version: "1", audience_policy_sha256: "f".repeat(64) },
    valid_from: when, valid_until: "2027-01-01T00:00:00Z", required_review_ids: [id(48)], ...extra,
  };
}

const screen = () => document.querySelector("#ux4-12");
const card = index => screen().querySelectorAll(".member-decision")[index];
const button = (label, within = screen()) => [...within.querySelectorAll("button")].find(el => el.textContent === label);
async function flush() {
  for (let i = 0; i < 2; i++) await act(async () => { await new Promise(resolve => setImmediate(resolve)); });
}
async function click(label, within = screen()) {
  const target = button(label, within);
  assert.ok(target && !target.disabled, "Missing enabled " + label + " in " + within.textContent);
  await act(async () => target.click());
  await flush();
}

async function mount(t, respond, key = "reader") {
  const { window } = new JSDOM("<main></main>", { url: "https://example.invalid/admin/?as=" + key + "#/entitlements" });
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  const { createRoot } = require("react-dom/client");
  const root = createRoot(document.querySelector("main"));
  const originalFetch = globalThis.fetch;
  const reads = [];
  const unexpected = [];
  const identities = [
    { key: "reader", roles: ["member_portfolio_supervisor", "analyst"] },
    { key: "supervisor", roles: ["member_portfolio_supervisor"] },
    { key: "member", roles: ["member"] },
  ].map(person => ({ ...person, label: person.key, authorization: "synthetic-" + person.key }));
  t.after(() => {
    act(() => root.unmount());
    window.close();
    globalThis.fetch = originalFetch;
    assert.deepEqual(unexpected, [], "No commands, alternate lookups or unexpected requests");
  });
  globalThis.fetch = async (url, init = {}) => {
    if ((init.method ?? "GET") === "GET") {
      if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M02", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
      if (url === "/api/v1/work-items") return Response.json({ items: [] });
      if (url === base + "/withdrawable-authorizations") return Response.json({ items: [], next_cursor: null });
      if (url === base) {
        const items = [contract, other].map(id => workspace(id, key === "member"))
          .map(({ contract_id, customer_id, member_portfolio_ref, version, status }) =>
            ({ contract_id, customer_id, member_portfolio_ref, version, status }));
        return Response.json({ items, next_cursor: null });
      }
      for (const id of [contract, other]) {
        if (url === base + "/" + id) return Response.json(workspace(id, key === "member"));
      }
      if (url.startsWith(versions)) {
        reads.push(url);
        const actor = identities.find(person => person.authorization === new Headers(init.headers).get("Authorization"));
        if (actor?.key !== document.querySelector(".identity select").value || init.cache !== "no-store" || init.body) {
          unexpected.push("Incorrect identity or request options");
        }
        return respond(url);
      }
    }
    unexpected.push([init.method, url]);
    return new Response(null, { status: 500 });
  };
  const { App } = await import(pathToFileURL(join(out, "app.js")).href);
  await act(async () => root.render(createElement(App)));
  await flush();
  assert.ok(screen());
  await click(contract);
  assert.ok(card(0));
  return reads;
}

test("explicit read uses the decision's exact shared version and keeps historical evidence", async t => {
  const reads = await mount(t, () => Response.json(report(shared)));
  assert.deepEqual(reads, []);
  assert.match(card(0).textContent, /共用研究/);
  const original = screen().querySelector("details").textContent;
  assert.ok(original.includes(history) && original.includes(id(9)));
  await click(open, card(0));
  assert.deepEqual(reads, [versions + shared]);
  const text = card(0).textContent;
  for (const field of [shared, "第 3 版", id(41), id(42), "source-" + shared, "v2", "已簽署", id(45),
    "a".repeat(64), "b".repeat(64), "c".repeat(64)]) assert.ok(text.includes(field), "Missing " + field);
  assert.doesNotMatch(text, /private-channel-text/);
  assert.equal(screen().querySelector("details").textContent, original);
  assert.equal(window.location.hash, "#/entitlements");
});

const close = "收合報告證據";
const back = "返回契約清單";
const reload = "重新載入";
const scope = {
  portfolio_kind: "member", portfolio_ref: id(4), decision_case_id: id(22), event_id: id(55),
  event_sha256: "1".repeat(64), data_at: when, decided_at: when, instrument: { market: "TWSE", instrument_code: "TEST" },
};
const privateReport = () => Response.json(report(supplement, {
  decision_scope: scope, state: "signature_pending", signed_at: null, signature_id: null, signed_file_sha256: null,
}));
const sharedReport = () => Response.json(report(shared));
const noEvidence = () => {
  assert.doesNotMatch(screen().textContent, /source-|private-channel-text|已簽署|報告內容 SHA-256|private-detail/);
  assert.equal(screen().querySelector('a[href*="/sign"]'), null);
};
const refused = status => Response.json({ status, code: "DENIED", detail: "private-detail",
  correlation_id: id(56), retryable: false }, { status });
async function resolve(pending, response) {
  await act(async () => pending.resolve(response));
  await flush();
}

test("private supplement is distinct, unsigned and collapsible; no link for an unbound decision", async t => {
  const reads = await mount(t, url => url === versions + shared ? sharedReport() : privateReport());
  assert.match(card(1).textContent, /私人補充分析/);
  assert.match(card(2).textContent, /待研究關聯/);
  assert.equal(button(open, card(2)), undefined);
  await click(open, card(0));
  assert.ok(card(0).textContent.includes("source-" + shared));
  await click(open, card(1));
  assert.equal(button(open, card(0)).getAttribute("aria-expanded"), "false");
  const toggle = button(close, card(1));
  assert.equal(toggle.getAttribute("aria-expanded"), "true");
  const panel = document.getElementById(toggle.getAttribute("aria-controls"));
  assert.ok(card(1).contains(panel));
  assert.match(panel.textContent, /等待簽署回執/);
  assert.ok(panel.textContent.includes("source-" + supplement));
  assert.doesNotMatch(screen().textContent, /已簽署|private-channel-text|凍結此版本|簽章並自動發布/);
  assert.ok(!screen().textContent.includes("source-" + shared));
  assert.equal(panel.querySelector("a,button,form"), null);
  await click(close, card(1));
  noEvidence();
  assert.deepEqual(reads, [versions + shared, versions + supplement]);
});

for (const [name, bad] of [
  ["different version of same report", () => Response.json(report(id(99), { version_number: 10 }))],
  ["shared label on a private scope", () => Response.json(report(shared, { decision_scope: scope }))],
  ["incomplete evidence", () => Response.json({ id: shared, state: "signed" })],
  ["non-JSON", () => new Response("private-detail")],
  ["server failure", () => refused(503)],
  ["transport failure", () => { throw new TypeError("private-detail"); }],
]) {
  test(name + " never displays a previous version and retries only the exact GET", async t => {
    const responses = [privateReport, bad, sharedReport];
    const reads = await mount(t, () => responses.shift()());
    await click(open, card(1));
    assert.ok(card(1).textContent.includes("source-" + supplement));
    await click(open, card(0));
    noEvidence();
    assert.ok(card(0).querySelector('[data-state="failed"][role="alert"]'));
    assert.deepEqual(reads, [versions + supplement, versions + shared]);
    await click(reload, card(0));
    assert.ok(card(0).textContent.includes("source-" + shared));
    assert.deepEqual(reads, [versions + supplement, versions + shared, versions + shared]);
  });
}

test("a private decision scope from another portfolio stays hidden", async t => {
  const reads = await mount(t, privateReport);
  await click(back);
  await click(other);
  await click(open, card(1));
  noEvidence();
  assert.match(card(1).textContent, /版本與建議不符/);
  assert.deepEqual(reads, [versions + supplement]);
});

for (const status of [403, 404]) {
  test(status + " after success clears evidence, keeps authorized history and offers no fallback", async t => {
    const responses = [sharedReport, () => status === 403 ? new Response(null, { status }) : refused(status)];
    const reads = await mount(t, () => responses.shift()());
    await click(open, card(0));
    assert.ok(card(0).textContent.includes("source-" + shared));
    await click(close, card(0));
    await click(open, card(0));
    noEvidence();
    assert.ok(card(0).querySelector('[data-state="denied"][role="alert"]'));
    assert.equal(button(reload), undefined);
    assert.ok(screen().querySelector("details").textContent.includes(history));
    await click(close, card(0));
    await click(back);
    assert.ok(button(contract));
    assert.deepEqual(reads, [versions + shared, versions + shared]);
  });
}

test("a supervisor without an M07 role stays denied under their own identity", async t => {
  const reads = await mount(t, () => refused(403), "supervisor");
  await click(open, card(1));
  noEvidence();
  assert.match(card(1).textContent, /無法查閱此報告版本/);
  assert.ok(card(1).textContent.includes(id(56)));
  assert.deepEqual(reads, [versions + supplement]);
});

test("a member's denied evidence read preserves their unsubmitted adoption choice", async t => {
  const reads = await mount(t, () => refused(403), "member");
  const choice = card(0).querySelector("form select");
  await act(async () => {
    choice.value = "not_adopted";
    choice.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
  assert.ok(!button("送出本人回報", card(0)).disabled);
  assert.equal(button(open, card(0)).type, "button");
  await click(open, card(0));
  noEvidence();
  assert.ok(card(0).querySelector('[data-state="denied"]'));
  await click(close, card(0));
  assert.equal(card(0).querySelector("form select").value, "not_adopted");
  assert.deepEqual(reads, [versions + shared]);
});

test("switching away from success clears evidence before the next response arrives", async t => {
  const pending = Promise.withResolvers();
  const reads = await mount(t, url => url === versions + shared ? sharedReport() : pending.promise);
  await click(open, card(0));
  assert.ok(card(0).textContent.includes("source-" + shared));
  await click(open, card(1));
  assert.ok(card(1).querySelector('[aria-busy="true"]'));
  noEvidence();
  await resolve(pending, refused(404));
  noEvidence();
  assert.ok(card(1).querySelector('[data-state="denied"]'));
  assert.deepEqual(reads, [versions + shared, versions + supplement]);
});

for (const [name, failure] of [
  ["empty", () => new Response(null, { status: 401 })],
  ["JSON", () => refused(401)],
]) {
  test(name + " 401 clears workspace, history and unsent draft until a fresh workspace read", async t => {
    const responses = [sharedReport, failure];
    const reads = await mount(t, () => responses.shift()());
    const source = () => screen().querySelector("form.lookup input");
    const field = source();
    await act(async () => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, id(51));
      field.dispatchEvent(new window.Event("input", { bubbles: true }));
    });
    assert.ok(button("捨棄來源草稿"));
    await click(open, card(0));
    assert.ok(card(0).textContent.includes("source-" + shared));
    await click(open, card(1));
    noEvidence();
    assert.equal(card(0), undefined);
    assert.equal(source(), null);
    assert.ok(!screen().textContent.includes(history));
    assert.match(screen().textContent, /重新登入/);
    await click("重試");
    assert.equal(source().value, "");
    assert.equal(button("捨棄來源草稿"), undefined);
    noEvidence();
    assert.deepEqual(reads, [versions + shared, versions + supplement]);
  });
}

for (const [name, reply] of [["success", sharedReport], ["401", () => refused(401)], ["404", () => refused(404)]]) {
  test("late " + name + " after a decision switch cannot replace or revoke the active panel", async t => {
    const pending = Promise.withResolvers();
    const reads = await mount(t, url => url === versions + shared ? pending.promise : privateReport());
    await click(open, card(0));
    assert.ok(card(0).querySelector('[aria-busy="true"]'));
    await click(open, card(1));
    assert.ok(card(1).textContent.includes("source-" + supplement));
    const current = screen().textContent;
    await resolve(pending, reply());
    assert.equal(screen().textContent, current);
    assert.deepEqual(reads, [versions + shared, versions + supplement]);
  });
}

for (const action of ["close and reopen", "switch contract", "switch identity"]) {
  test("late response for identical decision and version after " + action, async t => {
    // This transport intentionally delivers after abort. Matching only the ID would leak the first response.
    const pending = Promise.withResolvers();
    const responses = [() => pending.promise, () => refused(403)];
    const reads = await mount(t, () => responses.shift()());
    await click(open, card(0));
    if (action === "close and reopen") await click(close, card(0));
    if (action === "switch contract") {
      await click(back);
      await click(other);
    }
    if (action === "switch identity") {
      const select = document.querySelector(".identity select");
      await act(async () => {
        select.value = "supervisor";
        select.dispatchEvent(new window.Event("change", { bubbles: true }));
      });
      await flush();
      await click(contract);
    }
    noEvidence();
    await click(open, card(0));
    assert.match(card(0).textContent, /無法查閱此報告版本/);
    await resolve(pending, sharedReport());
    noEvidence();
    assert.match(card(0).textContent, /無法查閱此報告版本/);
    assert.deepEqual(reads, [versions + shared, versions + shared]);
  });
}
