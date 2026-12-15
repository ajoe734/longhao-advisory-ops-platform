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

for (const action of ["query_original", "handoff"]) {
  test(action + " accepts only one submission in the same event loop turn", async t => {
    const { button, find, model, posts } = await mount(t);
    const deferred = Promise.withResolvers();
    model.post = () => deferred.promise;
    choose(find(".recovery-actions select"), reason);
    const form = find(".recovery-actions form");
    const lookup = button("查詢原始結果");
    const send = () => action === "handoff" ? form.requestSubmit() : lookup.click();
    send();
    send();
    form.requestSubmit();
    assert.equal(posts.length, 1);
    assert.equal(JSON.parse(posts[0].body).action, action);
    assert.ok(posts[0].key);
    deferred.resolve(failure(422));
    await until(() => find(".recovery-detail [role=alert]"));
  });
}

test("lost POST survives closing and refreshing detail despite a newer provider observation", async t => {
  const { button, find, model, posts, text, back, open } = await mount(t);
  choose(find(".recovery-actions select"), reason);
  button("開啟人工核對").click();
  await until(() => find(".recovery-detail [role=alert], [data-state=unknown]"));
  model.get = () => detail(newer);
  await back();
  await open();
  assert.match(text(), /待原業務模組驗證/);
  assert.ok(!button("查詢原始結果") || button("查詢原始結果").disabled, "new command enabled after lost POST");
  assert.ok(find("[data-state=unknown]"));
  assert.match(text(), /待核對原始回執/);
  assert.equal(posts.length, 1);
});

test("412 preserves the handoff draft until comparison and explicit confirmation", async t => {
  const { button, find, model, posts, text } = await mount(t);
  choose(find(".recovery-actions select"), reason);
  model.post = () => failure(412);
  model.get = () => detail(newer);
  button("開啟人工核對").click();
  await until(() => text().includes("案件已有更新") && text().includes("checking"));
  assert.ok(!button("查詢原始結果") || button("查詢原始結果").disabled, "unconfirmed version enabled");
  assert.match(text(), /v2.*v3/);
  button("比較差異").click();
  await until(() => button("重新套入仍有效內容"));
  assert.match(text(), /timeout/);
  assert.match(text(), /待核對原始回執/);
  button("重新套入仍有效內容").click();
  await until(() => find(".recovery-actions select")?.value === reason);
  assert.equal(posts.length, 1);
  model.post = () => failure(422);
  button("開啟人工核對").click();
  await until(() => posts.length === 2 && find(".recovery-detail [role=alert]"));
  assert.equal(posts[1].body, posts[0].body);
  assert.notEqual(posts[1].key, posts[0].key);
  assert.deepEqual(posts.map(x => x.etag), ['"2"', '"3"']);
});
