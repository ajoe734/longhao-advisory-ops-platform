// Run with node from the repository root. Only the HTTP boundary is synthetic.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = new URL("../../", import.meta.url);
const admin = new URL("apps/admin/", root);
const require = createRequire(new URL("package.json", admin));
const uuid = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const [A, B] = [uuid(1), uuid(2)];
const priorContract = new Map([[A, uuid(101)], [B, uuid(102)]]);
const path = id => "/api/v1/subscriptions/applications/" + id;
const route = id => "#/applications/" + id;
const actors = [
  { key: "contract-operator", actor_type: "human", roles: ["contract_operator"], label: "合成契約作業員" },
  { key: "member-a", actor_type: "customer", roles: ["member"], label: "合成會員" },
].map((actor, i) => ({ ...actor, actor_id: uuid(10 + i), group: "合成", authorization: "synthetic-" + actor.key }));

// UI-04 renders the preceding contract link, not application_id. Give each
// response a distinct marker that cannot be obtained from the hash route.
function progress(id, actor) {
  return {
    application_id: id, application_version: 1, state: "draft",
    plan_id: "standard_member", policy_status: "TBD", package_version_id: uuid(20), package_sha256: "a".repeat(64),
    fixed_total: { amount: "36000.00", currency: "TWD" }, portfolios: [], shared_model_ref: "synthetic-shared-model",
    preceding_contract_id: priorContract.get(id), handoff_id: null, evaluation_version: null,
    customer_signature: { state: "pending", at: null, id: null },
    checks: { kyc: "pending", suitability: "pending", business_clearance: "pending" },
    company_acceptance: "pending", contract_id: null, contract_state: null, effective_at: null,
    payment: { state: "pending", id: null }, entitlement: { state: "locked", active_ids: [] },
    legendflow: { state: "pending", receipt: null }, can_withdraw: actor.actor_type === "customer",
  };
}

const unavailable = {
  type: "about:blank", title: "Service unavailable", status: 503, code: "subscription_unavailable",
  detail: "合成訂閱進度暫時無法讀取", correlation_id: uuid(503), retryable: true,
};
const denied = {
  type: "about:blank", title: "Forbidden", status: 403, code: "access_denied",
  correlation_id: uuid(403), retryable: false,
};

function validateFixtures() {
  const fixtures = {
    SubscriptionProgress: actors.flatMap(actor => [progress(A, actor), progress(B, actor)]),
    Problem: [unavailable, denied],
  };
  execFileSync("python3", ["-B", "-c", `
import json, sys, yaml
from jsonschema import Draft202012Validator, FormatChecker
with open("api/openapi.yaml", encoding="utf-8") as source:
    components = yaml.safe_load(source)["components"]
for name, rows in json.load(sys.stdin).items():
    schema = {"components": components, "$ref": "#/components/schemas/" + name}
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    for row in rows:
        validator.validate(row)
`], { cwd: root, input: JSON.stringify(fixtures) });
}

// Same in-memory Vite/JSDOM entry as the existing matching and delivery probes.
async function bundleApp() {
  const { build } = require("vite");
  const [bundle] = await build({
    root: fileURLToPath(admin), logLevel: "error",
    define: { "process.env.NODE_ENV": JSON.stringify("production") },
    build: { write: false, sourcemap: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
  });
  return bundle.output.find(item => item.type === "chunk").code;
}

class BehaviorFailure extends Error {}
function check(condition, message) {
  if (!condition) throw new BehaviorFailure(message);
}

function operable(element) {
  if (element.closest(':disabled, [aria-disabled="true"], [hidden], [inert], [aria-hidden="true"]')) return false;
  for (let node = element; node; node = node.parentElement) {
    const style = node.ownerDocument.defaultView.getComputedStyle(node);
    if (style.display === "none" || style.visibility === "hidden" || style.pointerEvents === "none") return false;
  }
  return true;
}

async function run(script, scenario, actor) {
  const { JSDOM, VirtualConsole } = require("jsdom");
  const requests = [], snapshots = [], completed = [], clicks = [];
  const pendingA = Promise.withResolvers();
  const ready = Promise.withResolvers();
  let fault;
  const consoleEvents = new VirtualConsole();
  consoleEvents.on("jsdomError", error => { fault = error; });
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://synthetic.invalid/admin/?as=" + actor.key + route(A),
    runScripts: "outside-only", pretendToBeVisual: true, virtualConsole: consoleEvents,
  });
  const { document } = window;
  const reads = () => requests.filter(r => r.method === "GET" && r.path.startsWith("/api/v1/subscriptions/"));
  const posts = () => requests.filter(r => r.method === "POST").length;
  window.fetch = async (url, init = {}) => {
    const request = { method: init.method ?? "GET", path: url };
    requests.push(request);
    try {
      if (request.method !== "GET") throw new BehaviorFailure("Unexpected write: " + request.method + " " + url);
      let body;
      if (url === "/internal/platform/dev-identities") body = { items: [actor] };
      else if (url === "/health/ready") {
        await ready.promise;
        body = { status: "degraded", loaded_modules: 1, modules: [{ module_id: "M02", status: "loaded" }] };
      } else {
        if (new Headers(init.headers).get("Authorization") !== actor.authorization) throw new Error("Wrong fixture identity");
        const id = [A, B].find(id => url === path(id));
        if (id) {
          if (scenario === "switch" && id === A) await pendingA.promise;
          body = scenario === "recovery" && reads().length === 1 ? unavailable : progress(id, actor);
          completed.push({ id, status: body.status ?? 200 });
        } else if (actor.actor_type === "human" && [A, B].some(id =>
          url === "/api/v1/applications/" + id || url === "/api/v1/applications/" + id + "/suitability-assessments")) {
          // AcceptanceScreen's M01/M03 reads are outside contract_operator's permissions.
          body = denied;
        } else throw new Error("No GET fixture for " + url);
      }
      request.status = typeof body.status === "number" ? body.status : 200;
      return Response.json(body, { status: request.status, headers: body.correlation_id
        ? { "Content-Type": "application/problem+json", "X-Correlation-Id": body.correlation_id } : {} });
    } catch (error) {
      // The real client catches fetch errors. Never count a broken fixture as a reproduced defect.
      fault ??= error;
      throw error;
    }
  };

  const screen = () => document.querySelector("#main .screen");
  const controls = () => [...screen().querySelectorAll('button, a[href], [role="button"]')].filter(operable);
  const label = node => node.getAttribute("aria-label") || node.textContent.trim();
  const displayed = () => [A, B].filter(id => {
    const ref = priorContract.get(id);
    const link = screen().querySelector('a[href="#/contracts/' + ref + '"]');
    return link && link.textContent.trim() === ref && operable(link);
  });
  const errorAlert = () => [...screen().querySelectorAll('[role="alert"]')].find(node =>
    node.textContent.includes(unavailable.code) || node.textContent.includes(unavailable.correlation_id)
    || node.matches('[data-state="failed"], .action-error'));
  function snapshot(phase) {
    if (fault) throw fault;
    const state = { phase, route: window.location.hash, displayed: displayed(), controls: controls().map(label),
      error: errorAlert()?.textContent ?? null, subscriptionGets: reads().length, posts: posts() };
    snapshots.push(state);
    return state;
  }
  async function until(predicate, message, Failure = BehaviorFailure) {
    for (let i = 0; i < 200; i++) {
      if (fault) throw fault;
      if (predicate()) return;
      await delay(10);
    }
    throw new Failure(message);
  }
  const frame = () => new Promise(resolve => window.requestAnimationFrame(resolve));
  async function expectCase(id, phase) {
    await until(() => displayed().includes(id), "Missing expected application " + id);
    await frame();
    const state = snapshot(phase);
    check(state.route === route(id) && state.displayed.length === 1 && state.displayed[0] === id && !state.error,
      "Wrong application, stale data or uncleared subscription error");
  }

  try {
    window.eval(script);
    await until(() => document.querySelector(".identity select")?.value === actor.key, "Identity did not mount", Error);
    ready.resolve();
    await until(() => screen() && reads().length, "UI-04 did not issue its initial subscription GET", Error);
    check(reads().length === 1 && reads()[0].path === path(A), "Expected one initial GET for A");

    if (scenario === "switch") {
      snapshot("A pending");
      check(!completed.length && !displayed().length, "A was not pending");
      window.location.hash = route(B);
      await expectCase(B, "B before A response");
      check(completed.length === 1 && completed[0].id === B, "B did not finish first");
      pendingA.resolve();
      await until(() => completed.some(row => row.id === A), "Delayed response was not delivered", Error);
      await frame();
      await expectCase(B, "B after A response");
      check(reads().length === 2 && reads()[1].path === path(B) && completed[1].id === A, "Unexpected A/B reads");
    } else {
      if (scenario === "recovery") {
        await until(errorAlert, "No initial error after 503");
        const state = snapshot("first failure");
        check(state.route === route(A) && reads().length === 1 && reads()[0].status === 503 && !state.displayed.length,
          "Unexpected initial 503 state");
        check(!state.controls.some(name => /客簽|放棄/.test(name)), "Unsafe command offered after 503");
      } else {
        await expectCase(A, "first success");
        check(reads().length === 1 && reads()[0].status === 200, "Expected one successful GET for A");
      }
      // Exercise this exact click path on the working control, too.
      const retry = controls().find(node => /^(重新查詢|重新載入|重試)$/.test(label(node)));
      check(retry, "No operable retry after first GET " + reads()[0].status);
      clicks.push(label(retry));
      retry.click();
      await until(() => completed.length >= 2, "Retry did not complete a second GET");
      await expectCase(A, "after retry");
      check(reads().length === 2 && reads()[1].path === path(A) && reads()[1].status === 200, "Retry must read A once");
    }
    check(posts() === 0, "Unexpected POST");
  } finally {
    pendingA.resolve();
    ready.resolve();
    window.close();
    console.log(JSON.stringify({ scenario, actor: actor.key, requests, completed, snapshots, clicks,
      subscriptionGets: reads().length, posts: posts() }));
  }
}

async function main() {
  const scenarios = ["control", "recovery", "switch"];
  const mode = process.argv[2] ?? "all";
  if (process.argv.length > 3 || ![...scenarios, "all"].includes(mode)) throw new Error("Use control, recovery, switch or all");
  console.log(JSON.stringify({
    head: execFileSync("git", ["rev-parse", "HEAD"], { cwd: root, encoding: "utf8" }).trim(),
    sha256: createHash("sha256").update(readFileSync(new URL(import.meta.url))).digest("hex"),
  }));
  validateFixtures();
  const script = await bundleApp();
  for (const scenario of mode === "all" ? scenarios : [mode]) {
    for (const actor of actors) {
      try {
        await run(script, scenario, actor);
        console.log("PASS", scenario, actor.key);
      } catch (error) {
        if (!(error instanceof BehaviorFailure)) throw error;
        console.error("FAIL", scenario, actor.key, error.message);
        process.exitCode = 1;
      }
    }
  }
}

main().catch(error => {
  console.error("SETUP / FIXTURE ERROR", error.message);
  process.exitCode = 2;
});
