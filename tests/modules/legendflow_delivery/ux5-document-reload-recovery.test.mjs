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
  let saved = {};
  async function load(row, { identity = actor, items = [failed, unknown, delivered], post = lost, read } = {}) {
    const { window } = new JSDOM('<div id="root"></div>', {
      url: "https://example.invalid/admin/?as=operator#/deliveries?delivery=" + row.id,
      runScripts: "outside-only", pretendToBeVisual: true,
    });
    t.after(() => window.close());
    for (const [key, value] of Object.entries(saved)) window.sessionStorage.setItem(key, value);
    window.confirm = () => true;
    window.fetch = async (url, init = {}) => {
      if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M09", status: "loaded" }] });
      if (url === "/internal/platform/dev-identities") return Response.json({ items: [identity] });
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
  return { posts, reads, load };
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
  assert.ok(Object.values(saved).some(record => record.includes(key) && record.includes(failed.id)));
  assert.ok(!JSON.stringify(saved).includes(actor.authorization));
  assert.ok(next.text().includes(key) && next.find('[data-state="unknown"]'));
  assert.ok(!next.button(redrive) && next.button("查詢原筆"));
});
