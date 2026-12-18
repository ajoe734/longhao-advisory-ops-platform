// Compile the real case screen and its clients. Only the HTTP boundary is synthetic.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { window } = new JSDOM("<body></body>");
const { document, FormData } = window;
Object.assign(globalThis, { window, document, FormData, IS_REACT_ACT_ENVIRONMENT: true });
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = require("vite");
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".cost-workbench-"));
after(async () => {
  window.close();
  await rm(outDir, { recursive: true, force: true });
});
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/screens/serviceWorkspace.tsx", formats: ["es"], fileName: () => "workspace.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
  },
});
const { ServiceWorkspaceCaseScreen } = await import(pathToFileURL(join(outDir, "workspace.js")));

const caseId = crypto.randomUUID();
const customerId = crypto.randomUUID();
const occurred = "2026-12-01T01:00:00Z";
const item = {
  fulfillment_id: crypto.randomUUID(), version: 1, contract_id: crypto.randomUUID(),
  contract_service_id: crypto.randomUUID(), entitlement_id: crypto.randomUUID(), performed_by: crypto.randomUUID(),
  occurred_at: occurred, recorded_at: "2026-12-01T02:00:00Z", minutes_spent: 30,
  rate: {
    source_id: "synthetic-rate", version: 2, per_minute: "2.250001",
    valid_from: "2026-12-01T00:00:00Z", valid_until: "2026-12-02T00:00:00Z",
  },
  labor: "67.50003",
  allocations: [{
    activity_id: "synthetic-activity", source_id: "synthetic-expense", version: 3, policy_version: "basis-v5",
    share_labor: false, amount: "30.030003", weight: 1, denominator: 3, share: "10.010001", basis_sha256: "c".repeat(64),
  }],
};
const actual = {
  case_id: caseId, customer_id: customerId, method: "weighted_largest_remainder_v1", items: [item],
  status: "actual", gaps: [], total: "77.510031", currency: "TWD", finance_version: 7, revision: "ab".repeat(32),
};

function button(label) {
  return [...document.querySelectorAll("button")].find(node => node.textContent === label);
}

async function click(label) {
  const node = button(label);
  assert.ok(node && !node.disabled, `Expected an enabled ${label}`);
  await act(async () => node.click());
}

async function mount(t, readCost) {
  const host = document.body.appendChild(document.createElement("main"));
  const app = createRoot(host);
  const requests = [];
  const costs = [];
  const fetcher = async (path, init = {}) => {
    const method = init.method ?? "GET";
    const request = { method, path, init };
    requests.push(request);
    const url = new URL(path, "https://example.invalid");
    const [, id, resource] = url.pathname.match(/^\/api\/v1\/service-cases\/([^/]+)(?:\/([^/]+))?$/) ?? [];
    if (resource === "costs") {
      costs.push(request);
      return readCost(id, url.searchParams.get("revision"));
    }
    if (method === "GET" && id && !resource) {
      return Response.json({
        id, tenant_id: "tenant-1", version: 31, customer_id: customerId, category: "contract",
        state: "assigned", subject: `原案 ${id}`, first_response_due_at: occurred, linked_contract_id: item.contract_id,
        allowed_actions: ["add_case_interaction", "record_service_fulfillment", "resolve_service_case"],
      }, { headers: { ETag: '"31"', "X-Service-Notice-Id": "notice-1", "X-Service-Notice-State": "delivered",
        "X-Service-Notice-At": occurred } });
    }
    if (method === "GET" && ["interactions", "responses", "fulfillments"].includes(resource)) {
      return Response.json({ items: [], next_cursor: null, as_of: occurred });
    }
    if (method === "POST" && resource === "interactions") return Response.json({ id: crypto.randomUUID() });
    throw new Error(`Unexpected ${method} ${path}`);
  };
  const render = async (id, source = fetcher) => act(async () => app.render(createElement(ServiceWorkspaceCaseScreen, {
    path: "/support/" + id, template: "/support/:id", fetcher: source, identity: null,
  })));
  t.after(() => {
    act(() => app.unmount());
    host.remove();
    for (const { method, init } of costs) {
      assert.equal(method, "GET");
      assert.equal(init.cache, "no-store");
      assert.equal(init.credentials, "same-origin");
      assert.equal(init.body, undefined);
    }
  });
  await render(caseId);
  assert.equal(host.querySelector("h2")?.textContent, `原案 ${caseId}`);
  assert.ok(button("記錄實際履約"));
  assert.equal(costs.length, 0, "no financial prefetch");
  return { host, requests, costs, render, fetcher };
}

test("work tab reads current cost and original finance evidence on demand", async t => {
  const { host, costs, requests } = await mount(t, () => Response.json(actual));
  await click("查看成本明細");
  assert.deepEqual(costs.map(row => row.path), [`/api/v1/service-cases/${caseId}/costs`]);
  const text = host.querySelector('[aria-label="原案成本"]').textContent;
  for (const value of ["當前版本", "實際成本", actual.total, actual.currency, "財會版本 7", actual.revision,
    item.fulfillment_id, item.performed_by, item.contract_service_id, item.entitlement_id, "30 分鐘", item.labor,
    item.rate.source_id, item.rate.per_minute, item.rate.valid_from, item.rate.valid_until, "1 / 3",
    "synthetic-activity", "synthetic-expense", "basis-v5", "30.030003", "10.010001", "c".repeat(64)]) {
    assert.ok(text.includes(value), `Missing ${value}`);
  }
  assert.ok(requests.every(row => row.method === "GET"));
});
