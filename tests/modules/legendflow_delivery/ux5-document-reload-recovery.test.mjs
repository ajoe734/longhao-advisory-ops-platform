// Each load runs the actual App bundle in a new document. Only HTTP, confirm and
// the browser's transfer of tab storage across document destruction are faked.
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
const uuid = n => "90000000-0000-4000-8000-" + String(n).padStart(12, "0");
const actor = { key: "operator", actor_id: uuid(1), actor_type: "human", group: "合成", label: "交付營運",
  roles: ["delivery_operator", "delivery_supervisor", "service_agent"], authorization: "synthetic-first" };
const job = { id: uuid(2), event_id: uuid(3), version: 9 };
const unknown = {
  tenant_id: uuid(4), publication_id: uuid(5), id: uuid(6), customer_id: uuid(7), entitlement_id: uuid(8),
  channel: "legendflow", content_sha256: "a".repeat(64), version: 4, entitlement_version: 1,
  state: "unknown", updated_at: now, created_at: now, attempt_count: 1, read_capability: "unknown",
  accepted_at: null, sent_at: null, delivered_at: null, read_at: null, provider_message_ref: null,
  last_error_code: "provider_result_unknown", allowed_actions: ["reconcile_delivery"], receipts: [],
};
const failed = { ...unknown, id: uuid(9), customer_id: uuid(10), entitlement_id: uuid(11),
  state: "failed", last_error_code: "provider_rejected", dead_letter: job,
  allowed_actions: ["reconcile_delivery", "redrive_delivery_event"] };
const delivered = { ...unknown, id: uuid(12), customer_id: uuid(13), entitlement_id: uuid(14),
  state: "delivered", delivered_at: now, last_error_code: null, allowed_actions: [] };
const query = "查詢供應商並對帳", redrive = "重試已確認失敗項";
const reason = "核對原筆 A-09";
const lost = () => { throw new TypeError("response lost after possible commit"); };

async function until(check) {
  for (let i = 0; i < 150; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

function tab(t) {
  const posts = [], reads = [];
  let saved = {}, current;
  async function load(row, { identity = actor, items = [failed, unknown, delivered], post = lost, read } = {}) {
    const { window } = new JSDOM('<div id="root"></div>', {
      url: "https://example.invalid/admin/?as=operator#/deliveries?delivery=" + row.id,
      runScripts: "outside-only", pretendToBeVisual: true,
    });
    t.after(() => window.close());
    current = window;
    for (const [key, value] of Object.entries(saved)) window.sessionStorage.setItem(key, value);
    window.confirm = () => true;
    window.fetch = async (url, init = {}) => {
      if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M09", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") {
        return identity ? Response.json({ items: [identity] }) : new Response(null, { status: 404 });
      }
      if (url === "/api/v1/publications/" + row.publication_id) {
        return Response.json({ id: row.publication_id, tenant_id: row.tenant_id, report_version_id: uuid(15) });
      }
      const auth = init.headers.get("Authorization");
      if (init.method === "POST") {
        const envelope = { url, key: init.headers.get("Idempotency-Key"), version: init.headers.get("If-Match"),
          body: init.body };
        posts.push({ auth, envelope });
        return post(envelope);
      }
      assert.ok(url.startsWith("/api/v1/deliveries?"));
      reads.push(auth);
      return read?.() ?? Response.json({ items, as_of: now });
    };
    window.eval(script);
    const find = selector => window.document.querySelector(".screen " + selector);
    const text = () => window.document.querySelector(".screen")?.textContent ?? "";
    const button = name => [...window.document.querySelectorAll(".screen button")].find(b => b.textContent.trim() === name);
    const submit = async (name, value = reason) => {
      const field = find("#m09-reason");
      if (field && !field.readOnly) {
        Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set.call(field, value);
        field.dispatchEvent(new window.Event("input", { bubbles: true }));
        await until(() => button(name)?.disabled === false);
      }
      button(name)?.click();
    };
    const close = () => {
      saved = { ...window.sessionStorage };
      window.close();
      return saved;
    };
    await until(() => text().includes("原始回執") || text().includes("目前查無") ||
      find('[data-state="denied"]') || find('[data-state="failed"]'));
    return { find, text, button, submit, close, window };
  }
  return { posts, reads, load, current: () => current };
}

test("lost redrive response + full reload + stale failed job cannot mint a second key", async t => {
  const { load, posts } = tab(t);
  const first = await load(failed);
  await first.submit(redrive);
  await until(() => first.find('[data-state="unknown"]'));
  const saved = first.close();
  const next = await load(failed);
  await next.submit(redrive);
  await delay(30);
  assert.equal(posts.length, 1, JSON.stringify(posts.map(p => p.envelope)));
  const { key, body, version, url } = posts[0].envelope;
  assert.equal(url, "/api/v1/dead-letters/" + job.id + "/redrive");
  assert.equal(version, '"9"');
  assert.deepEqual(JSON.parse(body), { reason_code: reason, approved_by: actor.actor_id,
    expected_event_id: job.event_id, revalidate_entitlement: true, revalidate_content_expiry: true });
  const { attempt } = JSON.parse(Object.values(saved).find(record => record.includes(key)));
  assert.equal(attempt.body, body);
  assert.equal(attempt.original.id, failed.id);
  assert.equal(attempt.original.version, failed.version);
  assert.deepEqual(attempt.original.dead_letter, job);
  assert.doesNotMatch(JSON.stringify(saved), /synthetic-first|authorization|allowed_actions|receipts|provider_message_ref/i);
  assert.ok(next.text().includes(key) && next.find('[data-state="unknown"]'));
  assert.ok(!next.button(redrive) && next.button("查詢原筆"));
});

async function loseCommand(session, row, action) {
  const ui = await session.load(row);
  await ui.submit(action);
  await until(() => ui.find('[data-state="unknown"]'));
  ui.close();
  return session.posts.at(-1).envelope;
}

function assertLocked(ui) {
  assert.ok(!ui.button(redrive));
  assert.ok(!ui.button(query) || ui.button(query).disabled);
  assert.ok(!ui.find("#m09-reason"));
}

test("fresh identity and authorized delivery are required before exact original lookup replay", async t => {
  const session = tab(t);
  const original = await loseCommand(session, unknown, query);
  assert.equal(original.url, "/api/v1/deliveries/" + unknown.id + "/reconciliation");
  assert.equal(original.version, '"4"');
  assert.deepEqual(JSON.parse(original.body), { reason_code: reason });
  const access = Promise.withResolvers();
  const identity = { ...actor, authorization: "synthetic-rotated" };
  const loading = session.load(unknown, { identity, read: () => access.promise });
  await until(() => session.reads.at(-1) === identity.authorization);
  assert.ok(!session.current().document.body.textContent.includes(original.key));
  assert.ok(!session.current().document.querySelector("#m09-reason"));
  access.resolve(Response.json({ items: [unknown], as_of: now }));
  const ui = await loading;
  assert.equal(session.posts.length, 1, "no automatic replay");
  assert.ok(ui.text().includes(original.key));
  assert.equal(ui.find("#m09-reason").value, reason);
  assert.ok(ui.find("#m09-reason").readOnly);
  await ui.submit(query);
  await until(() => session.posts.length === 2 && ui.find('[data-state="unknown"]'));
  assert.deepEqual(session.posts[1], { auth: identity.authorization, envelope: original });
  assert.ok(!JSON.stringify(ui.close()).includes(identity.authorization));
});

test("unload before response keeps a submitted redrive pending, including its original bytes", async t => {
  const session = tab(t);
  const result = Promise.withResolvers();
  const first = await session.load(failed, { post: () => result.promise });
  await first.submit(redrive);
  await until(() => session.posts.length === 1);
  const { key, body } = session.posts[0].envelope;
  const stored = JSON.parse(Object.values(first.close()).find(record => record.includes(key))).attempt;
  assert.equal(stored.body, body);
  assert.equal(stored.phase, "submitting");
  const restored = await session.load(failed);
  assert.ok(restored.text().includes(key) && restored.find('[data-state="unknown"]'));
  assertLocked(restored);
  result.resolve(Response.json({ event_id: job.event_id, receipt_id: "late-receipt", status: "accepted",
    received_at: now, correlation_id: "late" }, { status: 202 }));
  await delay(30);
  assert.ok(!restored.text().includes("late-receipt"));
  restored.button("查詢原筆").click();
  await until(() => session.reads.length >= 3 && restored.button("查詢原筆"));
  assertLocked(restored);
  assert.equal(session.posts.length, 1);
});

test("missing original, denied read, absent identity and revoked action hide the command without discarding it", async t => {
  const session = tab(t);
  const { key } = await loseCommand(session, unknown, query);
  const missing = await session.load(unknown, { items: [delivered] });
  assert.match(missing.text(), /目前查無/);
  assert.ok(!missing.text().includes(key));
  assertLocked(missing);
  missing.close();
  const denied = await session.load(unknown, { read: () => Response.json({ code: "revoked",
    correlation_id: "access-denied" }, { status: 403 }) });
  assert.ok(denied.find('[data-state="denied"]'));
  assert.ok(!denied.text().includes(key) && !denied.text().includes(unknown.customer_id));
  assertLocked(denied);
  denied.close();
  for (const options of [{ identity: null }, { items: [{ ...unknown, allowed_actions: [] }] }]) {
    const restricted = await session.load(unknown, options);
    assert.ok(!restricted.text().includes(key));
    assertLocked(restricted);
    restricted.close();
  }
  const original = await session.load(unknown);
  assert.ok(original.text().includes(key));
  assert.equal(original.find("#m09-reason").value, reason);
  assert.equal(session.posts.length, 1);
});

test("same identity picker key, other actor or tenant, then original actor: independent pending commands", async t => {
  const session = tab(t);
  const original = await loseCommand(session, unknown, query);
  const other = { ...actor, actor_id: uuid(31), authorization: "synthetic-other" };
  for (const options of [{ identity: other }, { items: [{ ...unknown, tenant_id: uuid(32) }] }]) {
    const ui = await session.load(unknown, options);
    assert.ok(!ui.text().includes(original.key));
    assert.equal(ui.find("#m09-reason").value, "");
    await ui.submit(query, "other lookup");
    await until(() => ui.find('[data-state="unknown"]'));
    assert.notEqual(session.posts.at(-1).envelope.key, original.key);
    assert.equal(session.posts.at(-1).auth, (options.identity ?? actor).authorization);
    ui.close();
  }
  assert.equal(new Set(session.posts.map(p => p.envelope.key)).size, 3);
  const restored = await session.load(unknown);
  assert.equal(restored.find("#m09-reason").value, reason);
  await restored.submit(query);
  await until(() => session.posts.length === 4);
  assert.deepEqual(session.posts[3].envelope, original);
});

test("another member, changed lineage, older rows or a different job cannot resolve or replace a lost redrive", async t => {
  const session = tab(t);
  const { key } = await loseCommand(session, failed, redrive);
  for (const change of [
    { customer_id: uuid(40) }, { publication_id: uuid(41) }, { channel: "sms" }, { content_sha256: "b".repeat(64) },
    { entitlement_id: uuid(42) }, { entitlement_version: 2 }, { replaces_delivery_id: uuid(43) },
    { version: 3 }, { dead_letter: { ...job, version: 8 } }, { dead_letter: { ...job, id: uuid(44) } },
    { dead_letter: { ...job, event_id: uuid(45) } }, { dead_letter: undefined },
    { version: 5, dead_letter: { ...job, version: 10, event_id: uuid(46) } },
    { version: 5, state: "unknown", allowed_actions: ["reconcile_delivery"], dead_letter: undefined },
    { allowed_actions: ["reconcile_delivery"] },
  ]) {
    const ui = await session.load(failed, { items: [{ ...failed, ...change }] });
    assertLocked(ui);
    assert.ok(!ui.text().includes(key), JSON.stringify(change));
    assert.doesNotMatch(ui.text(), /原交付更新為|工作受理回執/);
    ui.close();
  }
  const back = await session.load(failed);
  assert.ok(back.text().includes(key) && back.find('[data-state="unknown"]'));
  assertLocked(back);
  assert.equal(session.posts.length, 1);
});

test("a concurrent lookup, lower result version and success rows never confer redrive authority", async t => {
  const session = tab(t);
  const original = await loseCommand(session, unknown, query);
  const stale = await session.load(unknown, { items: [{ ...unknown, version: 3 }] });
  assertLocked(stale);
  stale.close();
  const current = await session.load(unknown, { items: [{ ...unknown, version: 5, state: "failed",
    dead_letter: job, allowed_actions: failed.allowed_actions }] });
  assertLocked(current);
  assert.doesNotMatch(current.text(), /原交付更新為/);
  current.close();
  const success = await session.load(delivered, {
    items: [{ ...delivered, allowed_actions: failed.allowed_actions, dead_letter: job }],
  });
  assertLocked(success);
  assert.ok(!success.text().includes(original.key));
  success.close();
  const replay = await session.load(unknown, {
    post: () => Response.json({ ...unknown, version: 3, state: "accepted" }, { status: 202 }),
  });
  await replay.submit(query);
  await until(() => session.posts.length === 2 && replay.find('[data-state="unknown"]'));
  assert.deepEqual(session.posts.map(p => p.envelope), [original, original]);
  assert.doesNotMatch(replay.text(), /原交付更新為|工作受理回執/);
  assert.ok(replay.text().includes(original.key) && !replay.button(redrive));
});

test("failed storage write prevents POST and malformed saved body cannot become a fresh command", async t => {
  const session = tab(t);
  const full = await session.load(failed);
  full.window.Storage.prototype.setItem = () => { throw new Error("storage unavailable"); };
  await full.submit(redrive);
  await until(() => full.text().includes("無法保存原請求"));
  assert.equal(session.posts.length, 0);
  full.close();
  const { key } = await loseCommand(session, unknown, query);
  const valid = await session.load(unknown);
  const storage = valid.window.sessionStorage;
  const name = Object.keys(storage).find(k => storage.getItem(k).includes(key));
  const record = JSON.parse(storage.getItem(name));
  record.attempt.body = '{"reason_code":"changed"}';
  storage.setItem(name, JSON.stringify(record));
  valid.close();
  const broken = await session.load(unknown);
  assertLocked(broken);
  assert.equal(session.posts.length, 1);
});

test("only a matching replay response acknowledges the lookup, stale reads still wait for its version", async t => {
  const session = tab(t);
  const original = await loseCommand(session, unknown, query);
  const next = { ...unknown, version: 5, state: "accepted", provider_message_ref: "confirmed" };
  // The reconciliation response omits list-only fields in Delivery.to_api.
  const { entitlement_id, entitlement_version, receipts, ...result } = next;
  const ui = await session.load(unknown, { post: () => Response.json(result, { status: 202 }) });
  await ui.submit(query);
  await until(() => session.reads.length >= 3 && ui.text().includes("等待更新回執") && !ui.text().includes("更新回執中"));
  assertLocked(ui);
  ui.close();
  const stale = await session.load(unknown);
  assertLocked(stale);
  assert.ok(stale.text().includes(original.key) && stale.find('[data-state="pending"]'));
  stale.close();
  const confirmed = await session.load(unknown, { items: [next] });
  assert.match(confirmed.text(), /原交付更新為 v5/);
  assert.ok(confirmed.text().includes("confirmed") && !confirmed.button(redrive));
  assert.deepEqual(session.posts.map(p => p.envelope), [original, original]);
});

test("403 during replay cannot acknowledge the lost request or disclose it without a current grant", async t => {
  const session = tab(t);
  const original = await loseCommand(session, unknown, query);
  let revoked = false;
  const ui = await session.load(unknown, {
    post: () => {
      revoked = true;
      return Response.json({ code: "forbidden", correlation_id: "revoked" }, { status: 403 });
    },
    read: () => Response.json({ items: [revoked ? { ...unknown, allowed_actions: [],
      last_error_code: "readonly-after-revocation" } : unknown], as_of: now }),
  });
  await ui.submit(query);
  await until(() => ui.text().includes("readonly-after-revocation") && !ui.text().includes("更新回執中"));
  assertLocked(ui);
  assert.ok(!ui.text().includes(original.key));
  ui.close();
  const restored = await session.load(unknown);
  assert.ok(restored.find('[data-state="unknown"]'));
  assert.equal(restored.find("#m09-reason").value, reason);
  await restored.submit(query);
  await until(() => session.posts.length === 3);
  assert.deepEqual(session.posts.map(p => p.envelope), [original, original, original]);
});
