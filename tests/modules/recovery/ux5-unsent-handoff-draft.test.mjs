// Build apps/admin first. Exercise the actual App → OperationsScreen → RecoveryWorkbench.
// jsdom supplies the DOM. Only the HTTP boundary is synthetic.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const queue = "/api/v1/operations/recovery";
const at = "2026-12-12T02:20:00Z";
const row = {
  id: crypto.randomUUID(), kind: "delivery", related_id: crypto.randomUUID(), version: 2,
  state: "unknown", domain_state: "timeout", provider: "synthetic", provider_ref: null,
  correlation_id: crypto.randomUUID(), lookup_key_sha256: null, started_at: at, wait_seconds: 60,
  last_receipt: { kind: "attempt", ref: crypto.randomUUID(), at, state: "unknown" },
  last_lookup: { state: "unknown", unavailable: false, at, provider_ref: null, correlation_id: crypto.randomUUID() },
  responsible_role: null, allowed_actions: ["query_original", "handoff"],
};
const newer = { ...row, version: 3, domain_state: "checking",
  last_lookup: { ...row.last_lookup, state: "succeeded", correlation_id: crypto.randomUUID() } };
const reason = "callback_evidence_required";
const failure = status => Response.json({}, { status });
const detail = (value, headers = {}) => Response.json({ timeline: [], ...value },
  { headers: { ETag: '"' + value.version + '"', ...headers } });

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for " + check);
}
function choose(select, value) {
  select.value = value;
  select.dispatchEvent(new select.ownerDocument.defaultView.Event("change", { bubbles: true }));
}

async function mount(t) {
  const { window } = new JSDOM(html, { url: "https://synthetic.invalid/admin/?as=one#/operations/jobs",
    runScripts: "outside-only", pretendToBeVisual: true });
  t.after(() => window.close());
  const identities = ["one", "two"].map(key => ({
    key, actor_id: crypto.randomUUID(), label: key, group: "合成", roles: ["delivery_operator", "finance_operator"],
    actor_type: "human", authorization: "synthetic-" + key,
  }));
  const posts = [], reads = [];
  const model = {
    items: [row],
    get: value => detail(value),
    post: () => { throw new TypeError("lost response"); },
  };
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    const auth = init.headers.get("Authorization");
    if (init.method === "POST") {
      posts.push({ url, auth, body: init.body, etag: init.headers.get("If-Match"), key: init.headers.get("Idempotency-Key") });
      return model.post(posts.at(-1));
    }
    reads.push({ url, auth });
    if (url.startsWith(queue + "?")) return model.list?.() ?? Response.json({
      items: model.items, next_after: null, counts: { unknown: model.items.length, waiting: 0, failed: 0, succeeded: 0, closed: 0 },
    });
    const item = model.items.find(x => url === queue + "/" + x.id + "?kind=" + x.kind);
    return item ? model.get(item) : failure(404);
  };
  // jsdom lacks the native modal API. React owns the decisions and navigation.
  window.HTMLDialogElement.prototype.showModal ??= function () { this.open = true; };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = name => [...window.document.querySelectorAll("button")].find(b => b.textContent === name);
  const text = () => find(".recovery-detail")?.textContent ?? "";
  const open = async (item = row) => {
    const selector = "#recovery-" + item.kind + "-" + item.id;
    await until(() => find(selector));
    find(selector).click();
    await until(() => find(".recovery-facts dd")?.textContent === item.id && text().includes(item.related_id));
  };
  const back = async () => {
    button("返回佇列").click();
    await until(() => !find(".recovery-detail"));
  };
  await open();
  return { window, find, button, text, model, posts, reads, open, back };
}

const field = ".recovery-actions select";
test("keep and return to the same authorized version without submitting", async t => {
  const { find, button, open, posts } = await mount(t);
  choose(find(field), reason);
  button("返回佇列").click();
  await until(() => button("保留草稿並離開") || !find(".recovery-detail"));
  button("保留草稿並離開")?.click();
  await until(() => !find(".recovery-detail"));
  await open();
  assert.equal(find(field).value, reason);
  assert.equal(posts.length, 0);
});
