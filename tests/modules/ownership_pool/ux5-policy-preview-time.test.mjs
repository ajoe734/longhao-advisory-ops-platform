import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const { window } = new JSDOM("<main></main>");
const { document } = window;
Object.assign(globalThis, { window, document, IS_REACT_ACT_ENVIRONMENT: true });
after(() => window.close());
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");

// Bundle the actual UI-22 entry and its M11 dependencies without a dev server.
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, "node_modules/.preview-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir,
    lib: {
      entry: { ownership: "src/features/ownership_pool/index.ts", operations: "src/screens/operations.tsx" },
      formats: ["es"], fileName: (_, name) => name + ".mjs",
    },
    rolldownOptions: { external: ["react", "react/jsx-runtime"], output: { chunkFileNames: "[name]-[hash].mjs" } },
  },
});
import { execFileSync } from "node:child_process";
const { PolicyPreview } = await import(pathToFileURL(join(outDir, "ownership.mjs")));
const { CompanyPoolScreen } = await import(pathToFileURL(join(outDir, "operations.mjs")));
const main = document.querySelector("main");
const policy = { policy_version: "company_pool_lapse:1", approval_status: "approved", lapse_days: 7, departure_immediate: true };
const field = () => main.querySelector('input[type="datetime-local"]');
const submit = () => main.querySelector('button[type="submit"]');

function mount(t) {
  const app = createRoot(main);
  t.after(() => act(() => app.unmount()));
  return app;
}

function enter(value) {
  act(() => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field(), value);
    field().dispatchEvent(new window.Event("input", { bubbles: true }));
  });
}

test("Taipei wall time reaches the callback with seconds and an explicit offset", t => {
  const app = mount(t);
  const calls = [];
  act(() => app.render(createElement(PolicyPreview, {
    policyState: { kind: "ready", value: policy }, state: { kind: "empty" },
    onPreview: (...args) => calls.push(args),
  })));
  enter("2026-12-20T00:30");
  act(() => submit().click());
  assert.deepEqual(calls, [[policy.policy_version, "2026-12-20T00:30:00+08:00"]]);
  assert.match(field().labels[0].textContent, /台北時間.*UTC\+08:00/);
  assert.equal(field().step, "1");
});

test("invalid input and unavailable policies cannot submit even via form events", t => {
  const app = mount(t);
  const calls = [];
  const render = policyState => act(() => app.render(createElement(PolicyPreview, {
    policyState, state: { kind: "empty" }, onPreview: (...args) => calls.push(args),
  })));
  const blocked = () => {
    assert.equal(submit().disabled, true);
    act(() => field().form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true })));
    assert.deepEqual(calls, []);
  };
  render({ kind: "ready", value: policy });
  blocked();
  for (const value of ["", " ", "2026-02-29T00:30", "2026-04-31T00:30", "2026-12-20T24:00", "2026-12-20T00:30:01.123"]) {
    enter("2028-02-29T00:30");
    assert.equal(submit().disabled, false);
    enter(value);
    blocked();
  }
  enter("2026-12-20T00:30");
  for (const kind of ["loading", "denied", "processing", "empty", "error"]) {
    render({ kind, problem: { code: "unavailable" } });
    blocked();
  }
});

// Replay the exact wire request under separate synthetic principals. The staff
// screen has no service credentials and must still receive the real denial.
function replay(request) {
  return JSON.parse(execFileSync("python3", ["-c", `
import json, sys
from datetime import timedelta
from fastapi import FastAPI
from fastapi.testclient import TestClient
from conftest import (m11, supervisor, sales_a, TENANT, NOW, SALES_A, seed_policy,
                      seed_customer_with_contract, current_version, wire_time)
from modules.ownership_pool.http import create_fastapi_router

ctx = m11.__wrapped__()
staff = supervisor.__wrapped__()
service = ctx["service"]
seed_policy(service, staff)
customer = "d0000000-0000-0000-0000-000000000001"
seed_customer_with_contract(ctx["consumer"], customer, "e0000000-0000-0000-0000-000000000001",
                            starts_at=NOW - timedelta(days=30), ends_at=NOW)
ctx["clock"].advance(seconds=1)
service.assign_maintenance_owner(staff, customer, {
    "salesperson_id": SALES_A, "effective_from": wire_time(ctx["clock"]()), "reason_code": "assignment"
}, expected_version=current_version(ctx, customer), idempotency_key="preview-setup")
snapshot = ctx["repository"].snapshot
before = snapshot()
req = json.load(sys.stdin)
app = FastAPI()
app.include_router(create_fastapi_router(service, lambda request: actor), prefix="/api/v1")
with TestClient(app) as client:
    def post():
        return client.post(req["url"], headers=req["headers"], content=req["body"])
    actor = sales_a.__wrapped__()
    denied = post()
    assert denied.status_code == 403, denied.text
    actor = staff
    result = post()
after = snapshot()
assert after.assignments == before.assignments and after.current_assignment == before.current_assignment
assert after.pool_entries == before.pool_entries and after.outbox == before.outbox
owner = after.assignments[TENANT, after.current_assignment[TENANT, customer]]
assert owner.to_api([])["commission_entitlement_granted"] is False
print(json.dumps(dict(denied=denied.json(), status=result.status_code, body=result.json(),
                      times=[e.as_of.isoformat() for e in after.evaluations.values()])))
`], { cwd: fileURLToPath(new URL(".", import.meta.url)), input: JSON.stringify(request), encoding: "utf8" }));
}

for (const [value, utc] of [
  ["2026-12-20T00:30", "2026-12-19T16:30:00+00:00"],
  ["2026-12-20T00:30:47", "2026-12-19T16:30:47+00:00"],
]) {
  test("CompanyPoolScreen → FetchM11Api → M11 dry_run " + value, async t => {
    const app = mount(t);
    const posts = [];
    const fetcher = async (url, init) => {
      if (url === "/api/v1/ownership/company-pool?limit=50") return Response.json({ items: [], next_cursor: null });
      if (url === "/api/v1/ownership/company-pool-policies/current") return Response.json(policy);
      const result = replay({ url, ...init });
      posts.push({ url, init, result });
      return Response.json(result.body, { status: result.status });
    };
    const render = role => act(async () => app.render(createElement(CompanyPoolScreen, {
      fetcher, identity: { roles: [role] }, search: "",
    })));
    await render("sales");
    assert.equal(field(), null);
    await render("sales_supervisor");
    enter(value);
    await act(async () => field().form.requestSubmit());
    assert.equal(posts.length, 1);
    const [{ url, init, result }] = posts;
    assert.equal(url, "/api/v1/ownership/pool-evaluations");
    assert.equal(init.method, "POST");
    assert.match(init.headers["Idempotency-Key"], /^evaluate_company_pool:/);
    assert.equal(result.status, 202, JSON.stringify({ request: init.body, response: result.body }));
    assert.deepEqual(result.times, [utc]);
    assert.equal(result.body.dry_run, true);
    assert.equal(result.body.eligible_count, 1);
    assert.deepEqual(JSON.parse(init.body), {
      policy_version: policy.policy_version, dry_run: true, as_of: value + (value.length === 16 ? ":00" : "") + "+08:00",
    });
    assert.match(main.textContent, /模擬候選（符合條件）.*全部付費服務已結束且滿評估期間/);
  });
}
