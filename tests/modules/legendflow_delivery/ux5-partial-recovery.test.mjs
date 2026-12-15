// node --test tests/modules/legendflow_delivery/ux5-partial-recovery.test.mjs
// Bundle the real App -> UI-18 -> DeliveriesScreen with only HTTP and confirm replaced.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const now = "2026-12-12T02:00:00Z";
const actor = { key: "operator", actor_id: crypto.randomUUID(), actor_type: "human", group: "合成", label: "合成交付主管",
  roles: ["delivery_operator", "delivery_supervisor", "service_agent"], authorization: "synthetic-operator" };
const publication = { id: crypto.randomUUID(), tenant_id: crypto.randomUUID(), report_version_id: crypto.randomUUID() };
const letter = { id: crypto.randomUUID(), event_id: crypto.randomUUID(), version: 9 };
const delivered = {
  id: crypto.randomUUID(), tenant_id: publication.tenant_id, publication_id: publication.id,
  customer_id: crypto.randomUUID(), channel: "legendflow", version: 4, content_sha256: "a".repeat(64),
  state: "delivered", updated_at: now, created_at: now, attempt_count: 1, read_capability: "unknown",
  accepted_at: now, sent_at: now, delivered_at: now, read_at: null, last_error_code: null, allowed_actions: [],
  provider_message_ref: "delivered-ref", entitlement_version: 1, entitlement_id: crypto.randomUUID(),
  receipts: [{ id: "receipt-of-success", event_id: "delivered-event", applied: true, state: "delivered",
    occurred_at: now, received_at: now, asset_id: "success-evidence", sha256: "b".repeat(64) }],
};
const unknown = {
  ...delivered, id: crypto.randomUUID(), customer_id: crypto.randomUUID(), entitlement_id: crypto.randomUUID(),
  state: "unknown", provider_message_ref: "unknown-original", accepted_at: null, sent_at: null, delivered_at: null,
  last_error_code: "provider_result_unknown", allowed_actions: ["reconcile_delivery"], receipts: [],
};
const failed = {
  ...unknown, id: crypto.randomUUID(), customer_id: crypto.randomUUID(), entitlement_id: crypto.randomUUID(),
  state: "failed", provider_message_ref: null, last_error_code: "provider_rejected", attempt_count: 5,
  allowed_actions: ["reconcile_delivery", "redrive_delivery_event"], dead_letter: letter,
};
const lookup = "/api/v1/deliveries/" + unknown.id + "/reconciliation";
const retry = "/api/v1/dead-letters/" + letter.id + "/redrive";
const problem = (status, code, current_version) => Response.json({
  status, code, current_version, detail: "synthetic", correlation_id: "ref-" + code,
}, { status });
const answer = value => Response.json(value, { status: 202 });
const receipt = { receipt_id: "original-job-receipt", event_id: letter.event_id, status: "accepted",
  received_at: now, correlation_id: "job-correlation" };

async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

async function mount(t, post, items = [delivered, unknown, failed]) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=operator#/deliveries?publication=" + publication.id,
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const requests = [], confirmations = [];
  const data = { items, read: null, confirm: true };
  window.confirm = message => { confirmations.push(message); return data.confirm; };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M09", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [
      actor, { ...actor, key: "viewer", actor_id: crypto.randomUUID(), roles: ["service_agent"], authorization: "viewer" },
    ] });
    const request = { url, method: init.method ?? "GET", headers: init.headers, body: init.body };
    requests.push(request);
    if (request.method === "POST") return post(request, data);
    if (url === "/api/v1/publications/" + publication.id) return Response.json(publication);
    if (!url.startsWith("/api/v1/deliveries?")) throw new Error(url);
    return data.read?.(request) ?? Response.json({ items: data.items, as_of: now });
  };
  window.eval(script);
  const find = selector => window.document.querySelector(".screen " + selector);
  const text = () => window.document.querySelector(".screen")?.textContent ?? "";
  const button = name => [...window.document.querySelectorAll(".screen button")].find(b => b.textContent.trim() === name);
  const detail = () => [...window.document.querySelectorAll(".screen .m09-stack")].find(n => n.querySelector("h2")?.textContent === "原始回執");
  const select = async row => {
    const entry = [...window.document.querySelectorAll(".screen tbody tr")].find(tr => tr.textContent.includes(row.id));
    assert.ok(entry, "missing delivery " + row.id);
    entry.querySelector("button").click();
    await until(() => detail()?.textContent.includes(row.customer_id));
  };
  const input = (field, value) => {
    Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  const reason = async () => {
    input(find("#m09-reason"), "query original");
    await delay(10);
  };
  const posts = () => requests.filter(r => r.method === "POST");
  const change = (select, value) => {
    select.value = value;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  await until(() => find("tbody tr"));
  return { window, data, confirmations, find, text, button, detail, select, reason, posts, change };
}

const query = "查詢供應商並對帳";
const redrive = "重試已確認失敗項";
const enabled = button => !!button && !button.disabled;

test("a failed original lookup keeps its cause, key, body and version on the same member", async t => {
  const ui = await mount(t, () => problem(503, "lookup_unavailable"));
  await ui.select(unknown);
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.text().includes("lookup_unavailable"));
  const [first] = ui.posts();
  assert.equal(first.url, lookup);
  assert.equal(first.headers.get("If-Match"), '"4"');
  assert.equal(first.headers.get("Authorization"), actor.authorization);
  assert.deepEqual(JSON.parse(first.body), { reason_code: "query original" });
  assert.ok(first.headers.get("Idempotency-Key"));
  assert.ok(!enabled(ui.button(redrive)));
  ui.button(query).click();
  await until(() => ui.posts().length === 2);
  assert.equal(ui.posts()[1].headers.get("Idempotency-Key"), first.headers.get("Idempotency-Key"));
  assert.equal(ui.posts()[1].body, first.body);
  assert.equal(ui.posts()[1].url, lookup);
  assert.equal(ui.posts()[1].headers.get("If-Match"), '"4"');
  await ui.select(delivered);
  assert.doesNotMatch(ui.text(), /lookup_unavailable/);
  assert.match(ui.detail().textContent, /receipt-of-success/);
  await ui.select(unknown);
  assert.match(ui.detail().textContent, /ref-lookup_unavailable/);
  assert.ok(ui.detail().textContent.includes(first.headers.get("Idempotency-Key")));
  assert.doesNotMatch(ui.detail().textContent, /receipt-of-success/);
});

test("double click is locked immediately and late lookup failure belongs only to the original member", async t => {
  const pending = Promise.withResolvers();
  const ui = await mount(t, () => pending.promise);
  await ui.select(unknown);
  await ui.reason();
  const check = ui.button(query);
  check.click();
  check.click();
  await ui.select(failed);
  pending.resolve(problem(503, "late_failure"));
  await delay(30);
  assert.doesNotMatch(ui.text(), /late_failure/);
  assert.equal(ui.posts().length, 1);
  await ui.select(unknown);
  assert.match(ui.detail().textContent, /late_failure/);
});

test("lost response after enqueue blocks further sends even on a stale read or failed refresh", async t => {
  const ui = await mount(t, () => { throw new TypeError("lost after commit"); });
  await ui.select(failed);
  await ui.reason();
  assert.equal(ui.find("#m09-approved-by"), null);
  const send = ui.button(redrive);
  assert.ok(enabled(send));
  send.click();
  await until(() => ui.posts().length);
  await delay(20);
  send.click();
  await delay(20);
  assert.equal(ui.posts().length, 1);
  const [command] = ui.posts();
  assert.equal(command.url, retry);
  assert.equal(command.headers.get("If-Match"), '"9"');
  assert.deepEqual(JSON.parse(command.body), { reason_code: "query original", approved_by: actor.actor_id,
    expected_event_id: letter.event_id, revalidate_entitlement: true, revalidate_content_expiry: true });
  const key = command.headers.get("Idempotency-Key");
  assert.ok(key && ui.detail().textContent.includes(key));
  await ui.select(delivered);
  await ui.select(failed);
  ui.data.read = () => problem(503, "list_unavailable");
  ui.button("查詢原筆").click();
  await until(() => ui.text().includes("list_unavailable"));
  assert.ok(ui.text().includes(key));
  ui.data.read = null;
  ui.button("重新載入").click();
  await until(() => ui.button("查詢原筆"));
  assert.ok(!enabled(ui.button(redrive)));
  assert.ok(ui.detail().textContent.includes(key));
  assert.equal(ui.posts().length, 1);
});

test("412 requires version comparison, never repeats a stale reconciliation", async t => {
  const ui = await mount(t, (_, data) => {
    data.items = [delivered, { ...unknown, version: 5 }, failed];
    return problem(412, "version_conflict", 5);
  });
  await ui.select(unknown);
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.posts().length);
  await delay(30);
  assert.ok(!enabled(ui.button(query)));
  await until(() => ui.button("比較差異"));
  assert.match(ui.detail().textContent, /v4.*v5/);
  ui.button("比較差異").click();
  await until(() => ui.button("重新套入仍有效內容"));
  ui.button("重新套入仍有效內容").click();
  await until(() => enabled(ui.button(query)));
  assert.equal(ui.posts().length, 1);
  ui.button(query).click();
  await until(() => ui.posts().length === 2);
  assert.equal(ui.posts()[1].headers.get("If-Match"), '"5"');
  assert.notEqual(ui.posts()[1].headers.get("Idempotency-Key"), ui.posts()[0].headers.get("Idempotency-Key"));
});

test("one publication: query only the unknown, enqueue only the confirmed failure and follow its own receipt", async t => {
  const found = { ...unknown, version: 5, state: "accepted", accepted_at: now, provider_message_ref: "found-ref" };
  const queued = { ...failed, allowed_actions: ["reconcile_delivery"], dead_letter: undefined };
  const ui = await mount(t, ({ url }, data) => {
    if (url === lookup) {
      data.items = [delivered, found, failed];
      return answer(found);
    }
    data.items = [delivered, found, queued];
    return answer(receipt);
  });
  await ui.select(delivered);
  assert.match(ui.text(), /已送達 1.*已讀回執 0/);
  assert.ok(!enabled(ui.button(query)) && !ui.button(redrive));
  const filter = ui.find("select");
  ui.change(filter, "unknown");
  await until(() => ui.find("tbody")?.rows.length === 1);
  await ui.select(unknown);
  assert.ok(!ui.button(redrive));
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.detail()?.textContent.includes("found-ref"));
  assert.equal(filter.value, "unknown");
  assert.ok(!ui.find("tbody tr"));
  assert.match(ui.detail().textContent, /供應商已受理/);
  assert.doesNotMatch(ui.detail().textContent, /receipt-of-success|已送達/);
  ui.change(filter, "failed");
  await until(() => ui.find("tbody tr"));
  await ui.select(failed);
  await until(() => ui.detail().textContent.includes(publication.report_version_id));
  await ui.reason();
  ui.data.confirm = false;
  ui.button(redrive).click();
  assert.equal(ui.posts().length, 1);
  ui.data.confirm = true;
  ui.button(redrive).click();
  await until(() => ui.detail()?.textContent.includes(receipt.receipt_id) && ui.button("查詢原筆"));
  for (const id of [failed.id, failed.customer_id, publication.report_version_id, "v4", "v9"]) {
    assert.ok(ui.confirmations.at(-1).includes(id));
  }
  assert.equal(filter.value, "failed");
  assert.ok(!ui.button(redrive));
  assert.doesNotMatch(ui.detail().textContent, /receipt-of-success|已送達/);
  ui.data.items = [delivered, found, { ...queued, version: 5, state: "delivered", delivered_at: now,
    allowed_actions: [], receipts: [{ ...delivered.receipts[0], id: "restored-receipt", asset_id: "restored-asset" }] }];
  ui.button("查詢原筆").click();
  await until(() => ui.detail()?.textContent.includes("restored-receipt"));
  assert.equal(filter.value, "failed");
  assert.match(ui.detail().textContent, /provider_rejected/);
  assert.ok(ui.detail().textContent.includes(receipt.receipt_id));
  assert.deepEqual(ui.posts().map(r => r.url), [lookup, retry]);
});

for (const [code, message] of [
  ["content_expired_cannot_redrive", /內容已過期/],
  ["entitlement_not_active_cannot_redrive", /權益不符/],
]) {
  test("server refusal stops this member and retains the reason: " + code, async t => {
    const ui = await mount(t, () => problem(409, code));
    await ui.select(failed);
    await ui.reason();
    ui.button(redrive).click();
    await until(() => ui.detail()?.textContent.includes(code));
    assert.match(ui.detail().textContent, message);
    await ui.select(unknown);
    assert.doesNotMatch(ui.detail().textContent, message);
    await ui.select(failed);
    assert.ok(!ui.button(redrive));
    assert.match(ui.detail().textContent, message);
    assert.equal(ui.posts().length, 1);
  });
}

test("a stale allowed action or a job alone cannot authorize recovery", async t => {
  const ui = await mount(t, () => answer(receipt), [
    { ...delivered, dead_letter: letter, allowed_actions: failed.allowed_actions },
    { ...unknown, dead_letter: letter, allowed_actions: failed.allowed_actions },
    { ...failed, allowed_actions: [] },
  ]);
  for (const row of [delivered, unknown, failed]) {
    await ui.select(row);
    assert.ok(!ui.button(redrive));
    if (row !== unknown) assert.ok(!enabled(ui.button(query)));
  }
  assert.equal(ui.posts().length, 0);
});

test("a response for another member or job never becomes evidence for this delivery", async t => {
  const ui = await mount(t, ({ url }) => url === lookup
    ? answer({ ...unknown, customer_id: delivered.customer_id, version: 5, provider_message_ref: "wrong-member" })
    : answer({ ...receipt, event_id: crypto.randomUUID(), receipt_id: "wrong-receipt" }));
  for (const [row, label] of [[unknown, query], [failed, redrive]]) {
    await ui.select(row);
    await ui.reason();
    ui.button(label).click();
    await until(() => ui.find('[data-state="unknown"]'));
    assert.doesNotMatch(ui.text(), /wrong-member|wrong-receipt/);
    assert.ok(!ui.button(redrive));
  }
  assert.deepEqual(ui.posts().map(r => r.url), [lookup, retry]);
});

test("redrive 412 compares the job versions, rechecks the new action and never copies approval", async t => {
  const next = { ...failed, version: 5, dead_letter: { ...letter, version: 10, event_id: crypto.randomUUID() } };
  const fresh = Promise.withResolvers();
  const ui = await mount(t, (_, data) => {
    data.read = () => { data.read = null; return fresh.promise; };
    return problem(412, "changed_job", 10);
  });
  await ui.select(failed);
  await ui.reason();
  ui.button(redrive).click();
  await until(() => ui.detail()?.textContent.match(/v9.*v10/));
  assert.ok(!ui.button(redrive) && !ui.button("比較差異"));
  fresh.resolve(Response.json({ items: [delivered, unknown, next], as_of: now }));
  await until(() => ui.button("比較差異"));
  ui.button("比較差異").click();
  await until(() => ui.button("重新套入仍有效內容"));
  ui.button("重新套入仍有效內容").click();
  await until(() => enabled(ui.button(redrive)));
  assert.equal(ui.posts().length, 1);
  ui.button(redrive).click();
  await until(() => ui.posts().length === 2);
  assert.equal(ui.confirmations.length, 2);
  assert.equal(ui.posts()[1].headers.get("If-Match"), '"10"');
  assert.equal(JSON.parse(ui.posts()[1].body).expected_event_id, next.dead_letter.event_id);
});

test("late completion cannot override a different selection, a route remount, or a new identity", async t => {
  const pending = Promise.withResolvers();
  const ui = await mount(t, () => pending.promise);
  await ui.select(failed);
  await ui.reason();
  ui.button(redrive).click();
  await until(() => ui.posts().length);
  const key = ui.posts()[0].headers.get("Idempotency-Key");
  ui.window.location.hash = "#/deliveries?delivery=" + failed.id;
  await until(() => ui.find("tbody")?.rows.length === 1 && ui.detail()?.textContent.includes(key));
  assert.ok(!ui.button(redrive));
  ui.data.items = [{ ...failed, allowed_actions: [], dead_letter: undefined }];
  const identity = ui.window.document.querySelector(".identity select");
  ui.change(identity, "viewer");
  await until(() => ui.detail()?.textContent.includes(failed.id) && !ui.text().includes(key));
  pending.resolve(answer(receipt));
  await delay(30);
  assert.ok(!ui.text().includes(key) && !ui.text().includes(receipt.receipt_id));
  assert.ok(!ui.button(redrive));
  ui.change(identity, "operator");
  await until(() => ui.detail()?.textContent.includes(receipt.receipt_id));
  assert.ok(ui.detail().textContent.includes(key));
  ui.data.read = () => problem(403, "access_revoked");
  ui.button("查詢原筆").click();
  await until(() => ui.find('[data-state="denied"]'));
  assert.ok(!ui.text().includes(key) && !ui.text().includes(failed.customer_id));
  assert.equal(ui.posts().length, 1);
});

test("an inconclusive retry keeps the failed lookup reference and the original key", async t => {
  let tries = 0;
  const ui = await mount(t, (_, data) => {
    if (++tries === 1) return problem(503, "provider_lookup_failure");
    const stillUnknown = { ...unknown, version: 5, attempt_count: 2 };
    data.items = [delivered, stillUnknown, failed];
    return answer(stillUnknown);
  });
  await ui.select(unknown);
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.text().includes("provider_lookup_failure"));
  ui.button(query).click();
  await until(() => ui.detail()?.textContent.includes("交付更新為 v5"));
  assert.match(ui.detail().textContent, /ref-provider_lookup_failure/);
  assert.ok(ui.detail().textContent.includes(ui.posts()[0].headers.get("Idempotency-Key")));
  assert.deepEqual(ui.posts().map(r => r.url), [lookup, lookup]);
  assert.ok(!ui.button(redrive));
});

test("412 reports the server version even while the list still has the viewed job", async t => {
  const ui = await mount(t, () => problem(412, "version_conflict", 10));
  await ui.select(failed);
  await ui.reason();
  ui.button(redrive).click();
  await until(() => ui.button("重讀原交付"));
  assert.match(ui.find('[data-state="changed"]').textContent, /v9.*v10/);
  assert.ok(!ui.button("比較差異"));
  assert.ok(!ui.button("重新套入仍有效內容") && !ui.button(redrive));
  assert.equal(ui.posts().length, 1);
});

test("late success refreshes only matching evidence and keeps another member's draft", async t => {
  const pending = Promise.withResolvers();
  const ui = await mount(t, () => pending.promise);
  await ui.select(unknown);
  await ui.reason();
  ui.button(query).click();
  await ui.select(failed);
  await ui.reason();
  const matched = { ...unknown, version: 5, state: "accepted", provider_message_ref: "late-ref" };
  ui.data.items = [delivered, matched, failed];
  pending.resolve(answer(matched));
  await until(() => ui.text().includes("late-ref") && enabled(ui.button(redrive)));
  assert.doesNotMatch(ui.detail().textContent, /late-ref/);
  assert.ok(ui.detail().textContent.includes(failed.id));
  assert.equal(ui.find("#m09-reason").value, "query original");
  assert.equal(ui.posts().length, 1);
});

test("a concurrent redrive changes the delivery to unknown: only a new original lookup is allowed", async t => {
  const current = { ...failed, version: 5, state: "unknown", dead_letter: undefined,
    allowed_actions: ["reconcile_delivery"], last_error_code: "provider_result_unknown" };
  const ui = await mount(t, ({ url }, data) => {
    data.items = [delivered, unknown, current];
    return url === retry ? problem(412, "job_changed", 10) : problem(503, "lookup_unavailable");
  });
  await ui.select(failed);
  await ui.reason();
  ui.button(redrive).click();
  await until(() => ui.detail()?.textContent.includes("provider_result_unknown") && !ui.text().includes("更新回執中"));
  assert.ok(!ui.button(redrive));
  assert.ok(ui.find("#m09-reason"), "new delivery is queryable after the old job leaves the queue");
  assert.equal(ui.find("#m09-reason").value, "");
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.posts().length === 2);
  assert.deepEqual(ui.posts().map(r => r.url), [retry, "/api/v1/deliveries/" + failed.id + "/reconciliation"]);
  assert.equal(ui.posts()[1].headers.get("If-Match"), '"5"');
});

test("a competing lookup confirms failure: compare first, then start a fresh authorized retry", async t => {
  const job = { id: crypto.randomUUID(), event_id: crypto.randomUUID(), version: 12 };
  const current = { ...unknown, version: 5, state: "failed", dead_letter: job,
    allowed_actions: failed.allowed_actions, last_error_code: "provider_rejected" };
  const ui = await mount(t, ({ url }, data) => {
    data.items = [delivered, current, failed];
    return url === lookup ? problem(412, "delivery_changed", 5) : answer({ ...receipt, event_id: job.event_id });
  });
  await ui.select(unknown);
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.button("比較差異") && !ui.text().includes("更新回執中"));
  assert.ok(!ui.button(redrive));
  ui.button("比較差異").click();
  await until(() => ui.detail().textContent.includes("→ 明確失敗"));
  assert.doesNotMatch(ui.detail().textContent, /目前無法重新操作/);
  assert.ok(!ui.button("重新套入仍有效內容"));
  assert.ok(ui.button("使用新版交付"), "the new confirmed failure must not be locked by the stale lookup");
  ui.button("使用新版交付").click();
  await until(() => ui.button(redrive));
  assert.equal(ui.find("#m09-reason").value, "");
  assert.ok(!enabled(ui.button(redrive)));
  assert.equal(ui.posts().length, 1);
  assert.equal(ui.confirmations.length, 0);
  await ui.reason();
  ui.button(redrive).click();
  await until(() => ui.posts().length === 2);
  assert.equal(ui.confirmations.length, 1);
  assert.ok(ui.confirmations[0].includes(unknown.customer_id));
  assert.equal(ui.posts()[1].url, "/api/v1/dead-letters/" + job.id + "/redrive");
  assert.equal(ui.posts()[1].headers.get("If-Match"), '"12"');
  assert.equal(JSON.parse(ui.posts()[1].body).expected_event_id, job.event_id);
  assert.notEqual(ui.posts()[1].headers.get("Idempotency-Key"), ui.posts()[0].headers.get("Idempotency-Key"));
});

test("a competing lookup cannot unlock a newly failed delivery after permission is withdrawn", async t => {
  const ui = await mount(t, (_, data) => {
    data.items = [delivered, { ...unknown, version: 5, state: "failed",
      allowed_actions: [], last_error_code: "provider_rejected" }, failed];
    return problem(412, "delivery_changed", 5);
  });
  await ui.select(unknown);
  await ui.reason();
  ui.button(query).click();
  await until(() => ui.button("比較差異") && !ui.text().includes("更新回執中"));
  ui.button("比較差異").click();
  await until(() => ui.detail().textContent.includes("→ 明確失敗"));
  assert.ok(!ui.button("使用新版交付") && !ui.button("重新套入仍有效內容"));
  assert.ok(!ui.button(redrive) && !enabled(ui.button(query)));
  assert.equal(ui.posts().length, 1);
  assert.equal(ui.confirmations.length, 0);
});
