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
const other = { ...row, id: crypto.randomUUID(), related_id: crypto.randomUUID() };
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
  t.after(() => assert.deepEqual(posts, [], "draft navigation must never POST"));
  const model = {
    items: [row, other],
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
  window.HTMLDialogElement.prototype.close ??= function () { this.open = false; };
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
  const decide = async label => {
    await until(() => find(".provider-recovery dialog[open]"));
    button(label).click();
    await until(() => !find(".provider-recovery dialog"));
  };
  const keep = async () => {
    choose(find(field), reason);
    button("返回佇列").click();
    await decide("保留草稿並離開");
    await until(() => !find(".recovery-detail"));
  };
  const back = async () => {
    button("返回佇列").click();
    await until(() => !find(".recovery-detail"));
  };
  await open();
  return { window, find, button, model, posts, reads, open, back, keep, decide };
}

const field = ".recovery-actions select";
test("keep and return to the same authorized version without submitting", async t => {
  const { find, button, open, posts } = await mount(t);
  choose(find(field), reason);
  button("返回佇列").click();
  await until(() => button("保留草稿並離開") || !find(".recovery-detail"));
  button("保留草稿並離開")?.click();
  await until(() => !find(".recovery-detail"));
  assert.equal(find(".recovery-link").ownerDocument.activeElement, find(".recovery-link"));
  await open();
  assert.equal(find(field).value, reason);
  assert.equal(posts.length, 0);
});

test("cancel return keeps the original case and input, discard removes it", async t => {
  const { find, button, decide, open } = await mount(t);
  const original = find(field);
  choose(original, reason);
  button("返回佇列").click();
  await decide("取消離開");
  assert.equal(find(field), original);
  assert.equal(original.value, reason);
  button("返回佇列").click();
  await decide("捨棄草稿並離開");
  await until(() => !find(".recovery-detail"));
  await open();
  assert.equal(find(field).value, "");
});

test("switch case prompts before reading, keeps each reason in memory only", async t => {
  const { find, decide, reads, window } = await mount(t);
  const switchTo = item => find("#recovery-delivery-" + item.id).click();
  choose(find(field), reason);
  const before = reads.length;
  switchTo(other);
  await decide("取消離開");
  assert.equal(reads.length, before);
  assert.equal(find(field).value, reason);
  switchTo(other);
  await decide("保留草稿並離開");
  await until(() => find(".recovery-facts dd")?.textContent === other.id);
  assert.equal(find(field).value, "");
  choose(find(field), "domain_follow_up");
  switchTo(row);
  await decide("保留草稿並離開");
  await until(() => find(".recovery-facts dd")?.textContent === row.id);
  assert.equal(find(field).value, reason);
  assert.doesNotMatch(JSON.stringify([window.localStorage, window.sessionStorage]), /callback_evidence_required|domain_follow_up/);
});

test("identity switch drops kept drafts even on switching back", async t => {
  const { keep, find, reads, open } = await mount(t);
  await keep();
  for (const identity of ["two", "one"]) {
    choose(find(".identity select"), identity);
    await until(() => reads.at(-1).auth === "synthetic-" + identity);
    await open();
    assert.equal(find(field).value, "");
  }
});

for (const change of ["version", "related_id", "ETag", "handoff removed", 401, 403, 404]) {
  test("detail invalidates the draft permanently on " + change, async t => {
    const { keep, open, find, model, back } = await mount(t);
    await keep();
    if (typeof change === "number") model.get = () => failure(change);
    if (change === "version") model.get = () => detail({ ...row, version: 3 });
    if (change === "related_id") model.get = () => detail({ ...row, related_id: other.related_id });
    if (change === "ETag") model.get = () => detail(row, { ETag: '"9"' });
    if (change === "handoff removed") model.get = () => detail({ ...row, allowed_actions: ["query_original"] });
    find(".recovery-link").click();
    await until(() => find(".recovery-detail [role=alert], .recovery-facts"));
    assert.ok(!find(field)?.value);
    if (change === "ETag") assert.equal(find(field).disabled, true);
    else if (change !== "version") assert.equal(find(field), null);
    await back();
    model.get = detail;
    await open();
    assert.equal(find(field).value, "");
  });
}

for (const change of ["queue denial", "queue handoff removed", "queue related_id changed"]) {
  test(change + " clears active input and prevents restoration after regrant", async t => {
    const { find, button, model, open } = await mount(t);
    choose(find(field), reason);
    if (change === "queue denial") model.list = () => failure(403);
    else model.items = [change === "queue handoff removed"
      ? { ...row, allowed_actions: ["query_original"] } : { ...row, related_id: other.related_id }];
    button("搜尋").click();
    await until(() => !find(".recovery-detail"));
    model.list = undefined;
    model.items = [row];
    button("搜尋").click();
    await until(() => find(".recovery-link small")?.textContent === row.id);
    await open();
    assert.equal(find(field).value, "");
  });
}
