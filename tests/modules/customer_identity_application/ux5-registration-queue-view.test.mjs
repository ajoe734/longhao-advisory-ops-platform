import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const entry = fileURLToPath(new URL("src/queue-fixture.js", admin));
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  plugins: [{
    name: "queue-fixture",
    resolveId(id) { if (id === entry) return id; },
    load(id) {
      if (id === entry) return `
        import { createElement as h, useState } from "react";
        import { createRoot } from "react-dom/client";
        import { authorizedFetch } from "./shell/runtime";
        import { FetchM01Api, RegistrationQueue, ReceiptContext, LegendFlowRegistrationReceipt }
          from "./features/customer_identity_application";
        const root = createRoot(document.getElementById("root"));
        const noop = () => {};
        function Screen(props) {
          const [detail, setDetail] = useState(null);
          async function open(row) {
            window.selected = row;
            const { customer } = (await props.api.getCustomer360(row.customer_id)).value;
            const { value } = await props.api.getLegendFlowRegistration(row.id);
            setDetail({ customer, value });
          }
          if (!detail) return h(RegistrationQueue, { ...props, onOpen: open });
          return h(ReceiptContext.Provider, { value: {
            tenantId: detail.customer.tenant_id, customerId: detail.customer.id, select: noop, receipt: null
          } }, h(LegendFlowRegistrationReceipt, {
            state: { kind: "ready", value: detail.value }, onReload: () => open(window.selected),
            onRequestCorrection: noop, onOpenMerge: noop
          }), h("button", { onClick: () => setDetail(null) }, "返回清單"));
        }
        window.login = (identityKey, customerId) => {
          const api = new FetchM01Api("/api/v1", authorizedFetch({ authorization: "synthetic-" + identityKey }));
          root.render(h(Screen, { api, identityKey, customerId }));
        };
      `;
    },
  }],
  build: { write: false, lib: { entry, formats: ["iife"], name: "QueueFixture" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const path = "/api/v1/legendflow/registrations";
const id = n => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
const at = "2026-12-12T02:00:00Z";
const customer = { id: id(1), tenant_id: id(2), version: 1, allowed_actions: [], created_at: at, updated_at: at };
const row = n => ({
  id: id(n), customer_id: customer.id, event_id: id(n + 100), version: 1, event_version: 1,
  answers_version: "Q-" + n, state: "validated", submission_state: "submitted", occurred_at: at, created_at: at,
});
const page = (items, next_cursor = null) => Response.json({ items, next_cursor, as_of: at });
const problem = status => Response.json({ correlation_id: "ref-" + status, detail: "private-error",
  code: status === 409 ? "registration_list_changed" : "http_error", retryable: status === 503 }, { status });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for " + check);
}

function mount(t, responses, customerId) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/", runScripts: "outside-only", pretendToBeVisual: true,
  });
  const reads = [], writes = [];
  const { document } = window;
  const find = selector => document.querySelector(selector);
  const text = () => document.body.textContent;
  const button = label => [...document.querySelectorAll("button")].find(b => b.textContent === label);
  const state = kind => until(() => find('[data-state="' + kind + '"]'));
  const shown = n => until(() => find("tbody")?.textContent.includes(id(n)));
  function select(name, value) {
    const control = find("select[name=" + name + "]");
    control.value = value;
    control.dispatchEvent(new window.Event("change", { bubbles: true }));
  }
  window.fetch = async (url, init) => {
    if ((init.method ?? "GET") !== "GET" || init.body || init.headers.has("Idempotency-Key")) writes.push(url);
    const { pathname, searchParams } = new URL(url, window.location.href);
    reads.push({ pathname, query: Object.fromEntries(searchParams), actor: init.headers.get("Authorization") });
    return responses[reads.length - 1] ?? problem(500);
  };
  t.after(() => {
    window.close();
    assert.deepEqual(writes, []);
    assert.equal(reads.length, responses.length);
    assert.ok(reads.every(r => r.pathname === path || r.pathname === path + "/" + id(4)
      || r.pathname === "/api/v1/customers/" + customer.id + "/360"));
  });
  window.eval(script);
  window.login("a", customerId);
  return { window, reads, find, button, select, text, state, shown };
}

test("feature export → selected second receipt via customer 360 → back reads fresh queue", async t => {
  const detail = { ...customer, ...row(4), answer_sha256: "a".repeat(64), attachments: [], consents: [],
    inconsistency_codes: [], duplicate_review_case_ids: [], open_corrections: [] };
  const json = value => Response.json(value, { headers: { ETag: '"1"' } });
  const ui = mount(t, [page([row(3), { ...row(4), has_open_correction: false }]),
    json({ customer, sources: [] }), json(detail), page([row(5)])], customer.id);
  await ui.shown(4);
  assert.equal(ui.find("tbody tr td:nth-child(6)").textContent, "未提供");
  assert.equal(ui.find("tbody tr:last-child td:nth-child(6)").textContent, "無");
  assert.match(ui.text(), /已自動檢核/);
  assert.match(ui.text(), /台北/);
  assert.equal(ui.reads.length, 1);
  ui.find("tbody tr:last-child button").click();
  await until(() => ui.text().includes(detail.answer_sha256));
  assert.equal(ui.window.selected.version, detail.version);
  assert.equal(ui.window.selected.customer_id, customer.id);
  assert.ok(ui.text().includes(detail.event_id));
  ui.button("返回清單").click();
  await ui.shown(5);
  assert.ok(!ui.text().includes(detail.answer_sha256));
  assert.deepEqual(ui.reads.map(r => r.pathname), [path, "/api/v1/customers/" + customer.id + "/360", path + "/" + id(4), path]);
  assert.deepEqual(ui.reads[3].query, { customer_id: customer.id });
});

test("false survives both page directions and filter changes discard cursor", async t => {
  const first = () => page([row(3)], "opaque+token");
  const ui = mount(t, [first(), first(), page([row(4)]), first(), page([row(4)]), page([]), first()], customer.id);
  await ui.shown(3);
  ui.select("has_open_correction", "false");
  await until(() => ui.reads.length === 2 && ui.button("下一頁"));
  ui.button("下一頁").click();
  await ui.shown(4);
  assert.ok(!ui.button("下一頁"));
  ui.button("上一頁").click();
  await ui.shown(3);
  ui.button("下一頁").click();
  await ui.shown(4);
  ui.select("state", "sync_failed");
  await ui.state("empty");
  ui.button("清除篩選").click();
  await ui.shown(3);
  const scope = { customer_id: customer.id };
  const filters = { ...scope, has_open_correction: "false" };
  const next = { ...filters, cursor: "opaque+token" };
  assert.deepEqual(ui.reads.map(r => r.query), [scope, filters, next, filters, next, { ...filters, state: "sync_failed" }, scope]);
});

test("409 drops expired page, retries first once, 503 stays failed until explicit reload", async t => {
  const held = Promise.withResolvers();
  const ui = mount(t, [page([]), page([row(3)], "stale"), problem(409), held.promise, page([row(5)])]);
  await ui.state("empty");
  ui.select("has_open_correction", "true");
  await ui.shown(3);
  ui.button("下一頁").click();
  await until(() => ui.reads.length === 4);
  await ui.state("loading");
  assert.ok(!ui.text().includes(id(3)));
  assert.match(ui.text(), /捨棄舊分頁/);
  held.resolve(problem(503));
  await ui.state("failed");
  assert.match(ui.text(), /ref-503/);
  assert.doesNotMatch(ui.text(), /private-error|目前沒有/);
  ui.button("重新載入").click();
  await ui.shown(5);
  assert.ok(!ui.button("上一頁"));
  const filters = { has_open_correction: "true" };
  assert.deepEqual(ui.reads.map(r => r.query), [{}, filters, { ...filters, cursor: "stale" }, filters, filters]);
});

test("persistent 409 stops automatic restart", async t => {
  const ui = mount(t, [problem(409), problem(409)]);
  await ui.state("failed");
  assert.match(ui.text(), /ref-409/);
});

test("initial denial and revocation on next page remove all rows and actions", async t => {
  const ui = mount(t, [problem(403), page([row(3)], "next"), problem(403)]);
  await ui.state("denied");
  ui.button("更新清單").click();
  await ui.shown(3);
  ui.button("下一頁").click();
  await ui.state("denied");
  assert.ok(!ui.text().includes(id(3)));
  assert.ok(!ui.button("開啟收件") && !ui.button("下一頁"));
  assert.match(ui.text(), /ref-403/);
});

test("older query cannot restore records after a newer query loses access", async t => {
  const held = Promise.withResolvers();
  const ui = mount(t, [held.promise, problem(403)]);
  await ui.state("loading");
  ui.select("state", "validated");
  await ui.state("denied");
  held.resolve(page([row(3)]));
  await delay(30);
  assert.ok(ui.find('[data-state="denied"]'));
  assert.ok(!ui.text().includes(id(3)));
});

test("switch during pagination resets filters, cursor and rows, ignores late prior login", async t => {
  const old = Promise.withResolvers(), fresh = Promise.withResolvers();
  const ui = mount(t, [page([]), page([row(3)], "opaque"), old.promise, fresh.promise, page([])]);
  await ui.state("empty");
  ui.select("state", "validated");
  await ui.shown(3);
  ui.button("下一頁").click();
  await until(() => ui.reads.length === 3);
  ui.window.login("b");
  await until(() => ui.reads.length === 4);
  assert.deepEqual(ui.reads[3], { pathname: path, query: {}, actor: "synthetic-b" });
  assert.equal(ui.find("select[name=state]").value, "");
  fresh.resolve(page([row(5)]));
  await ui.shown(5);
  old.resolve(page([row(4)]));
  await delay(30);
  assert.ok(!ui.text().includes(id(4)) && ui.text().includes(id(5)));
  ui.window.login("a");
  await ui.state("empty");
  assert.ok(!ui.text().includes(id(5)));
});

test("same-session refresh failure shows only dated count, never after denial", async t => {
  const ui = mount(t, [page([row(3)]), problem(503), problem(403)]);
  await ui.shown(3);
  ui.button("更新清單").click();
  await ui.state("failed");
  assert.match(ui.text(), /舊資料.*台北.*本頁 1 筆/);
  assert.ok(!ui.text().includes(id(3)) && !ui.button("開啟收件"));
  ui.button("重新載入").click();
  await ui.state("denied");
  assert.doesNotMatch(ui.text(), /舊資料|本頁|台北/);
});
