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

function workspace(contract_id) {
  const decision = (n, research_kind, report_version_id) => ({
    decision_id: id(n), research_kind, report_version_id, decided_at: when,
    publication_id: report_version_id ? id(n + 10) : null, adoption_status: "unknown", execution_status: "unknown",
  });
  return {
    contract_id, customer_id: id(3), member_portfolio_ref: contract_id === contract ? id(4) : id(5),
    version: 8, status: "active", policy_status: "TBD", policy_version: "synthetic-v1",
    policy_sha256: "a".repeat(64), policy_text: "合成政策",
    authorization: { id: id(6), version: 1, scopes: ["member_portfolio_analysis"],
      policy_version: "synthetic-v1", profile_version: 1, recorded_at: when },
    authorization_history: [], portfolio: null, source_history: [],
    entitlement_id: id(7), entitlement_valid_until: "2027-01-01T00:00:00Z",
    decisions: [decision(21, "shared", shared), decision(22, "supplemental", supplement), decision(23, null, null)],
    adoption_reports: [{ id: id(8), decision_id: id(20), publication_id: id(30), adoption: "adopted",
      report_version_id: history, research_kind: "shared", recorded_at: when, authorization_version: 1,
      execution_evidence: { id: id(9), source: "member_self_report", executed_at: when } }],
    allowed_actions: ["bind_member_portfolio_source"],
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
      if (url === base) return Response.json({ items: [contract, other].map(workspace), next_cursor: null });
      if (url === base + "/" + contract) return Response.json(workspace(contract));
      if (url === base + "/" + other) return Response.json(workspace(other));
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
