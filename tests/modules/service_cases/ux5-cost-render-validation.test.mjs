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
const outDir = await mkdtemp(join(root, ".cost-render-"));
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

async function mount(t, replies) {
  const host = document.body.appendChild(document.createElement("main"));
  const app = createRoot(host);
  const reads = [];
  const writes = [];
  const base = `/api/v1/service-cases/${caseId}`;
  const fetcher = async (path, init = {}) => {
    if ((init.method ?? "GET") !== "GET") writes.push(path);
    if (path === base) return Response.json({
      id: caseId, tenant_id: "tenant-1", version: 31, customer_id: customerId, category: "contract",
      state: "assigned", subject: "合成原案", first_response_due_at: occurred, work_queue: "advisory",
      linked_contract_id: item.contract_id, contract_service_id: item.contract_service_id,
      allowed_actions: ["add_case_interaction", "record_service_fulfillment", "resolve_service_case"],
    }, { headers: { ETag: '"31"', "X-Service-Notice-Id": "notice-1", "X-Service-Notice-State": "delivered",
      "X-Service-Notice-At": occurred } });
    if (path.startsWith(base + "/costs")) {
      reads.push(path);
      return Response.json(replies.shift());
    }
    if (["interactions", "responses", "fulfillments"].some(name => path.startsWith(base + "/" + name))) {
      return Response.json({ items: [], next_cursor: null, as_of: occurred });
    }
    throw new Error(`Unexpected request ${path}`);
  };
  t.after(() => {
    act(() => app.unmount());
    host.remove();
    assert.deepEqual(writes, []);
  });
  await act(async () => app.render(createElement(ServiceWorkspaceCaseScreen, {
    path: "/support/" + caseId, template: "/support/:id", fetcher, identity: null,
  })));
  const panel = host.querySelector('[aria-label="原案成本"]');
  const minutes = host.querySelector('input[name="minutes"]');
  minutes.value = "45";
  const button = label => [...host.querySelectorAll("button")].find(node => node.textContent === label);
  async function read(label) {
    const count = reads.length;
    const trigger = button(label);
    assert.ok(trigger?.matches(":enabled"));
    await act(async () => trigger.click());
    assert.equal(reads.length, count + 1);
    assert.equal(reads.at(-1), base + "/costs");
    assert.equal(host.querySelector("h2").textContent, "合成原案");
    assert.ok(minutes.isConnected && panel.isConnected);
    assert.equal(minutes.value, "45");
    assert.ok(button("記錄實際履約").matches(":enabled"));
  }
  return { panel, read };
}

for (const field of ["fulfillment_id", "rate.valid_until"]) {
  test(`${field} object stays local and retry remembers only the valid response`, async t => {
    const broken = structuredClone(actual);
    if (field === "fulfillment_id") broken.items[0].fulfillment_id = { invalid: true };
    else broken.items[0].rate.valid_until = { invalid: true };
    const recovered = { ...actual, revision: "d".repeat(64) };
    const { panel, read } = await mount(t, [broken, recovered]);
    await read("查看成本明細");
    assert.match(panel.querySelector('[role="alert"]').textContent, /無法核對原案成本證據/);
    assert.equal(panel.querySelector("select"), null);
    assert.doesNotMatch(panel.textContent, /77\.510031|synthetic-rate/);
    await read("重新載入");
    assert.match(panel.textContent, /實際成本 77\.510031 TWD/);
    assert.ok(panel.textContent.includes(item.fulfillment_id));
    assert.ok(panel.textContent.includes("至 2026年12月2日 上午8:00（臺北）（不含）"));
    assert.deepEqual([...panel.querySelectorAll("option")].map(o => o.value), ["", recovered.revision]);
  });
}

test("reject malformed summary, work, rate and allocation fields before updating history", async t => {
  const unknown = { ...actual, status: "unknown", total: null, gaps: ["incomplete_allocation"] };
  const broken = [];
  function corrupt(base, target, fields) {
    for (const [key, value] of Object.entries(fields)) {
      const response = structuredClone(base);
      target(response)[key] = value;
      broken.push(response);
    }
  }
  corrupt(unknown, response => response, {
    finance_version: {}, currency: ["TWD"], gaps: [["incomplete_allocation"]], items: [null], revision: [actual.revision],
  });
  corrupt(actual, response => response.items[0], {
    version: "1", contract_service_id: [], entitlement_id: {}, performed_by: "", occurred_at: false,
    recorded_at: undefined, minutes_spent: 1.5, allocations: [null], rate: [], labor: null,
  });
  corrupt(unknown, response => response.items[0].rate, {
    source_id: {}, version: 0, valid_from: "invalid", per_minute: null,
  });
  corrupt(unknown, response => response.items[0].allocations[0], {
    activity_id: {}, source_id: [], version: -1, policy_version: {}, share_labor: "false",
    weight: -1, denominator: "3", basis_sha256: ["c".repeat(64)], amount: {}, share: 0,
  });
  const { panel, read } = await mount(t, [...broken, unknown]);
  for (const index of broken.keys()) {
    await read(index ? "重新載入" : "查看成本明細");
    assert.match(panel.textContent, /無法核對原案成本證據/, `fixture ${index}`);
    assert.equal(panel.querySelector("select"), null);
  }
  await read("重新載入");
  assert.match(panel.textContent, /成本總額未知.*分攤資料不完整/);
  assert.equal(panel.querySelector("select").options.length, 2);
});
