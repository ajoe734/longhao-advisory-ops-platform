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
const taipei = at => new Intl.DateTimeFormat("zh-TW", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Taipei" }).format(new Date(at)) + "（臺北）";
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
const missing = {
  ...actual, status: "unknown", total: null, gaps: ["incomplete_finance_evidence", "missing_approved_rate"],
  finance_version: null, revision: null, currency: null, items: [{ ...item, labor: null, rate: null, allocations: [] }],
};
const partial = {
  ...missing, finance_version: 6, revision: "ef".repeat(32), currency: "TWD",
  gaps: ["missing_approved_rate", "incomplete_allocation", "zero_denominator", "ambiguous_work_time"],
  items: [{ ...missing.items[0], allocations: [{
    ...item.allocations[0], amount: null, share: null, weight: 0, denominator: 0, share_labor: true,
  }] }],
};

function panel() {
  return document.querySelector('[aria-label="原案成本"]');
}

function problem(status) {
  return Response.json({
    status, code: "synthetic", detail: "private detail", correlation_id: `trace-${status}`, retryable: status === 503,
  }, { status, headers: { "Content-Type": "application/problem+json" } });
}

async function selectRevision(value) {
  const select = panel().querySelector("select");
  assert.ok([...select.options].some(option => option.value === value));
  await act(async () => {
    select.value = value;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
}

function button(label) {
  return [...document.querySelectorAll("button")].find(node => node.textContent === label);
}

async function click(label) {
  const node = button(label);
  assert.ok(node && node.matches(":enabled"), `Expected an enabled ${label}`);
  await act(async () => node.click());
}

async function mount(t, readCost, { hasWork = true, linked = true, readCase } = {}) {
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
      return readCase?.() ?? Response.json({
        id, tenant_id: "tenant-1", version: 31, customer_id: linked ? customerId : null, category: "contract",
        state: "assigned", subject: `原案 ${id}`, first_response_due_at: occurred, work_queue: "advisory",
        linked_contract_id: linked ? item.contract_id : null, contract_service_id: linked ? item.contract_service_id : null,
        allowed_actions: linked ? ["add_case_interaction", "record_service_fulfillment", "resolve_service_case"] : [],
      }, { headers: { ETag: '"31"', "X-Service-Notice-Id": "notice-1", "X-Service-Notice-State": "delivered",
        "X-Service-Notice-At": occurred } });
    }
    if (method === "GET" && ["interactions", "responses", "fulfillments"].includes(resource)) {
      const items = resource === "fulfillments" && hasWork ? [{
        id: item.fulfillment_id, contract_id: item.contract_id, contract_service_id: item.contract_service_id,
        performed_by: item.performed_by, occurred_at: occurred, minutes_spent: 30, outcome: "request_addressed",
        outcome_summary: "合成服務紀錄", publication_id: null, report_version_id: null, allowed_actions: [],
      }] : [];
      return Response.json({ items, next_cursor: null, as_of: occurred });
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
      assert.deepEqual([...new Headers(init.headers)], []);
    }
  });
  await render(caseId);
  assert.equal(host.querySelector("h2")?.textContent, `原案 ${caseId}`);
  assert.equal(!!button("記錄實際履約"), linked);
  assert.equal(costs.length, 0, "no financial prefetch");
  return { host, requests, costs, render, fetcher };
}

test("work tab reads current cost and original finance evidence on demand", async t => {
  const { host, costs, requests } = await mount(t, () => Response.json(actual));
  await click("查看成本明細");
  assert.deepEqual(costs.map(row => row.path), [`/api/v1/service-cases/${caseId}/costs`]);
  const text = panel().textContent;
  assert.ok(!text.includes(actual.method));
  for (const value of ["當前版本", "實際成本", actual.total, actual.currency, "財會版本 7", actual.revision,
    item.fulfillment_id, item.performed_by, item.contract_service_id, item.entitlement_id, "30 分鐘", item.labor,
    item.rate.source_id, item.rate.per_minute, taipei(item.rate.valid_from), taipei(item.rate.valid_until), "1 / 3",
    item.contract_id, taipei(item.occurred_at), taipei(item.recorded_at), "版本 2", "版本 3", "分攤方式 加權最大餘數法",
    "synthetic-activity", "synthetic-expense", "basis-v5", "30.030003", "10.010001", "c".repeat(64)]) {
    assert.ok(text.includes(value), `Missing ${value}`);
  }
  assert.equal(host.querySelector('[aria-label="結案與重開"]').textContent.includes(actual.total), false);
  assert.ok(requests.every(row => row.method === "GET"));
});

test("an unlinked case with no fulfillment has no selectable snapshot, total or currency", async t => {
  await mount(t, () => Response.json({ ...missing, customer_id: null, items: [], gaps: ["no_fulfillment"] }),
    { hasWork: false, linked: false });
  await click("查看成本明細");
  assert.match(panel().textContent, /成本總額未知.*尚無履約紀錄.*財會版本 未提供.*幣別 未知/);
  assert.doesNotMatch(panel().textContent, /實際成本|0|TWD/);
  assert.equal(panel().querySelector("select"), null);
});

test("a verified zero is distinct from an unknown total, even without shared expenses", async t => {
  const zero = { ...item, labor: "0", rate: { ...item.rate, per_minute: "0" }, allocations: [] };
  await mount(t, () => Response.json({ ...actual, total: "0", items: [zero] }));
  await click("查看成本明細");
  assert.match(panel().textContent, /實際成本 0 TWD.*每分鐘費率 0.*本案人工費 0/);
  assert.doesNotMatch(panel().textContent, /未知|本案分攤/);
});

test("missing finance and partial snapshots keep gaps and null amounts until an explicit current read succeeds", async t => {
  const responses = [missing, partial, actual, missing];
  const { costs } = await mount(t, () => Response.json(responses.shift()));
  await click("查看成本明細");
  assert.match(panel().textContent, /成本總額未知.*財會證據不完整.*缺少核定費率.*成本版本摘要 未提供/);
  assert.equal(panel().querySelector("select"), null);
  await click("重新查詢成本");
  const text = panel().textContent;
  for (const value of ["成本總額未知", "缺少核定費率", "分攤資料不完整", "分攤權重合計為零", "工時可能重複",
    "財會版本 6", partial.revision, "核定費率未知", "本案人工費 未知", "原費用 未知", "本案分攤 未知", "共用人工"]) {
    assert.ok(text.includes(value), `Missing ${value}`);
  }
  assert.doesNotMatch(text, /實際成本|人工費 0|原費用 0|本案分攤 0/);
  await click("重新查詢成本");
  assert.match(panel().textContent, /實際成本 77\.510031 TWD/);
  assert.doesNotMatch(panel().textContent, /待核對項目/);
  await click("重新查詢成本");
  assert.match(panel().textContent, /成本總額未知/);
  assert.doesNotMatch(panel().textContent, /實際成本|77\.510031|synthetic-rate|synthetic-expense/);
  assert.deepEqual(costs.map(row => row.path), Array(4).fill(`/api/v1/service-cases/${caseId}/costs`));
});

test("inconsistent success responses never present missing evidence as actual or break the work tab", async t => {
  const invalid = [
    { ...actual, total: null }, { ...actual, items: missing.items }, { ...actual, gaps: ["incomplete_allocation"] },
    { ...actual, items: [] }, { ...actual, revision: null }, { ...actual, items: partial.items },
    { ...actual, items: [{ ...item, allocations: null }] },
  ];
  const { costs } = await mount(t, () => Response.json(invalid[costs.length - 1] ?? actual));
  for (let index = 0; index < invalid.length; index++) {
    await click(index ? "重新載入" : "查看成本明細");
    assert.doesNotMatch(panel().textContent, /實際成本|77\.510031|synthetic-rate/);
    assert.ok(panel().querySelector('[data-state="failed"]'));
    assert.ok(button("附加於原案件").matches(":enabled"));
  }
  await click("重新載入");
  assert.match(panel().textContent, /實際成本 77\.510031 TWD/);
});

for (const [status, title] of [
  [401, "請重新登入"], [403, "目前無權"], [404, "查無可讀取"], [409, "成本來源版本衝突"],
  [503, "財會來源暫時無法連線"], [null, "無法取得原案成本"],
]) {
  test(`a ${status ?? "network"} failure drops old costs and permits explicit recovery without remounting forms`, async t => {
    const pending = Promise.withResolvers();
    const { costs, requests } = await mount(t, () => costs.length === 2 ? pending.promise : Response.json(actual));
    const minutes = document.querySelector('input[name="minutes"]');
    minutes.value = "45";
    const message = document.querySelector('textarea[aria-label="對客處置摘要"]');
    await act(async () => {
      const code = document.querySelector('select[aria-label="結案類型"]');
      code.value = "resolved";
      code.dispatchEvent(new window.Event("change", { bubbles: true }));
      Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, "value").set.call(message, "測試處置");
      message.dispatchEvent(new window.Event("input", { bubbles: true }));
    });
    const assertForms = () => {
      assert.ok(minutes.isConnected && message.isConnected);
      assert.equal(minutes.value, "45");
      assert.equal(message.value, "測試處置");
      assert.ok(button("記錄實際履約").matches(":enabled"));
      assert.ok(button("結案").matches(":enabled"));
    };
    await click("查看成本明細");
    assert.ok(panel().textContent.includes(actual.total));
    await click("重新查詢成本");
    assertForms();
    assert.ok(panel().querySelector('[data-state="loading"]'));
    assert.ok(button("重新查詢成本").disabled);
    assert.doesNotMatch(panel().textContent, /實際成本|77\.510031|synthetic-rate|synthetic-expense/);
    await act(async () => {
      if (status) pending.resolve(problem(status));
      else pending.reject(new TypeError("private detail"));
    });
    const denied = status === 401 || status === 403;
    const alert = panel().querySelector('[role="alert"]');
    assert.equal(alert.dataset.state, denied ? "denied" : "failed");
    assert.ok(alert.textContent.includes(title));
    if (status) assert.ok(alert.textContent.includes(`trace-${status}`));
    if (denied) assert.equal(panel().querySelector("select"), null);
    assert.doesNotMatch(panel().textContent, /private detail|實際成本|77\.510031|synthetic-rate|synthetic-expense|成本總額未知/);
    assertForms();
    assert.equal(costs.length, 2);
    await click(denied ? "重新查詢成本" : "重新載入");
    assertForms();
    assert.ok(panel().textContent.includes(actual.total));
    assert.equal(panel().querySelector('[role="alert"]'), null);
    assert.deepEqual(costs.map(row => row.path), Array(3).fill(`/api/v1/service-cases/${caseId}/costs`));
    assert.equal(requests.length, 4 + costs.length);
    assert.ok(requests.every(row => row.method === "GET"));
  });
}

test("denied cost access leaves an actual case interaction submit available with its original ETag", async t => {
  const { requests, costs } = await mount(t, () => problem(403));
  await click("查看成本明細");
  assert.ok(panel().querySelector('[data-state="denied"]'));
  const form = button("附加於原案件").form;
  const asset = crypto.randomUUID();
  form.elements.namedItem("asset").value = asset;
  form.elements.namedItem("occurred").value = "2026-12-01T12:00";
  form.elements.namedItem("summary").value = "合成互動";
  await click("附加於原案件");
  const writes = requests.filter(row => row.method !== "GET");
  assert.deepEqual(writes.map(row => [row.method, row.path]), [["POST", `/api/v1/service-cases/${caseId}/interactions`]]);
  const { headers, body } = writes[0].init;
  assert.equal(headers["If-Match"], '"31"');
  assert.ok(headers["Idempotency-Key"]);
  assert.deepEqual(JSON.parse(body), {
    channel: "web", direction: "inbound", occurred_at: new Date("2026-12-01T12:00").toISOString(),
    content_asset_id: asset, summary: "合成互動",
  });
  assert.match(document.body.textContent, /作業已記錄/);
  assert.equal(costs.length, 1);
  assert.ok(button("查看成本明細"));
});

test("only observed snapshots are selectable, and retries never substitute the current version for history", async t => {
  const replies = [partial, actual, problem(404), actual, partial, problem(403), partial, actual];
  const { costs } = await mount(t, () => {
    const next = replies.shift();
    return next instanceof Response ? next : Response.json(next, { headers: { ETag: '"31"' } });
  });
  await click("查看成本明細");
  await click("重新查詢成本");
  const selector = () => panel().querySelector("select");
  assert.equal(selector().value, "");
  assert.deepEqual([...selector().options].map(option => option.value), ["", partial.revision, actual.revision]);
  assert.match(panel().textContent, /當前版本實際成本 77\.510031 TWD/);
  await selectRevision(partial.revision);
  assert.match(panel().textContent, /查無可讀取/);
  assert.equal(selector().value, partial.revision);
  assert.doesNotMatch(panel().textContent, /實際成本|77\.510031/);
  await click("重新載入");
  assert.match(panel().textContent, /成本資料與原案或指定版本不符/);
  assert.doesNotMatch(panel().textContent, /實際成本|77\.510031/);
  assert.equal(selector().value, partial.revision);
  await click("重新載入");
  assert.ok(panel().textContent.includes(`指定歷史版本 ${partial.revision}成本總額未知`));
  assert.match(panel().textContent, /財會版本 6/);
  await click("重新查詢成本");
  assert.match(panel().textContent, /目前無權/);
  assert.equal(selector().value, partial.revision);
  assert.ok(!panel().textContent.includes(actual.revision));
  await click("重新查詢成本");
  assert.equal(selector().value, partial.revision);
  assert.match(panel().textContent, /成本總額未知/);
  await selectRevision("");
  assert.equal(selector().value, "");
  assert.match(panel().textContent, /當前版本實際成本 77\.510031 TWD/);
  const current = `/api/v1/service-cases/${caseId}/costs`;
  const history = `${current}?revision=${partial.revision}`;
  assert.deepEqual(costs.map(row => row.path), [current, current, history, history, history, history, history, current]);
});

test("a slow current response cannot override a newer history read, nor can late history undo revocation", async t => {
  const current = Promise.withResolvers();
  const history = Promise.withResolvers();
  const replies = [Response.json(partial), current.promise, Response.json(partial), history.promise, problem(403)];
  const { costs } = await mount(t, () => replies.shift());
  await click("查看成本明細");
  await click("重新查詢成本");
  await selectRevision(partial.revision);
  await act(async () => current.resolve(Response.json(actual)));
  assert.equal(panel().querySelector("select").value, partial.revision);
  assert.match(panel().textContent, /成本總額未知/);
  assert.ok(!panel().textContent.includes(actual.revision));
  await click("重新查詢成本");
  await selectRevision("");
  await act(async () => history.resolve(Response.json(partial)));
  assert.ok(panel().querySelector('[data-state="denied"]'));
  assert.equal(panel().querySelector("select"), null);
  assert.ok(!panel().textContent.includes(partial.revision));
  assert.equal(costs.length, 5);
});

test("a mismatched case, customer, contract, service line or digest is never rendered or remembered", async t => {
  const replies = [{ ...actual, case_id: crypto.randomUUID() }, { ...actual, customer_id: crypto.randomUUID() },
    { ...actual, items: [{ ...item, contract_id: crypto.randomUUID() }] },
    { ...actual, items: [{ ...item, contract_service_id: crypto.randomUUID() }] },
    { ...actual, revision: "unknown" }, partial];
  await mount(t, () => Response.json(replies.shift()));
  for (const [index, mismatch] of ["case", "customer", "contract", "service", "revision"].entries()) {
    await click(index ? "重新載入" : "查看成本明細");
    assert.ok(panel().querySelector('[data-state="failed"]'), mismatch);
    assert.equal(panel().querySelector("select"), null);
    assert.doesNotMatch(panel().textContent, /實際成本|77\.510031|synthetic-rate/);
    assert.ok(!panel().textContent.includes(actual.revision));
  }
  await click("重新載入");
  assert.match(panel().textContent, /成本總額未知/);
  assert.equal(panel().querySelector("select").options.length, 2);
});

test("a denied case reload removes visible cost data, and recovery needs a fresh cost request", async t => {
  let denied = false;
  const { costs } = await mount(t, () => Response.json(actual), { readCase: () => denied ? problem(403) : null });
  await click("查看成本明細");
  assert.ok(panel().textContent.includes(actual.total));
  denied = true;
  await click("重讀原案");
  assert.equal(panel(), null);
  assert.ok(!document.body.textContent.includes(actual.total));
  denied = false;
  await click("重新整理");
  assert.equal(panel().querySelector("select"), null);
  assert.equal(costs.length, 1);
  await click("查看成本明細");
  assert.equal(costs.length, 2);
  assert.ok(panel().textContent.includes(actual.total));
});

for (const transition of ["case", "fetcher", "tab"]) {
  test(`changing ${transition} unmounts prior evidence and discards late results`, async t => {
    const pending = Promise.withResolvers();
    const { costs, render, fetcher } = await mount(t, id => {
      if (costs.length === 1) return Response.json(actual);
      if (costs.length === 2) return pending.promise;
      return Response.json({ ...partial, case_id: id });
    });
    await click("查看成本明細");
    const previous = panel();
    assert.ok(previous.textContent.includes(actual.total));
    await click("重新查詢成本");
    const nextId = transition === "case" ? crypto.randomUUID() : caseId;
    if (transition === "tab") {
      await click("案件歷程");
      assert.equal(panel(), null);
      await click("處理與履約");
    } else {
      await render(nextId, transition === "fetcher" ? (...args) => fetcher(...args) : fetcher);
    }
    assert.ok(!previous.isConnected);
    assert.equal(document.querySelector("h2").textContent, `原案 ${nextId}`);
    assert.equal(panel().querySelector("select"), null);
    assert.equal(costs.length, 2);
    await click("查看成本明細");
    assert.equal(costs[2].path, `/api/v1/service-cases/${nextId}/costs`);
    await act(async () => pending.resolve(Response.json(actual)));
    assert.match(panel().textContent, /成本總額未知.*財會版本 6/);
    assert.doesNotMatch(panel().textContent, /實際成本|77\.510031|synthetic-rate/);
    assert.ok(!panel().textContent.includes(actual.revision));
    assert.equal(costs.length, 3);
  });
}
