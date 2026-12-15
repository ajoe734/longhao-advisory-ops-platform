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

const checkReceipt = "以原鍵核對操作回執";
const unknown = '[data-state="unknown"]';
const pending = '[data-state="pending"]';
const changed = '[data-state="changed"]';
const trace = {
  action: "handoff", id: crypto.randomUUID(), at, actor_role: "delivery_operator", actor_id: crypto.randomUUID(),
  assigned_role: "delivery_operator", reason, correlation_id: crypto.randomUUID(), observation: null,
};
const recorded = { ...newer, responsible_role: "delivery_operator", allowed_actions: ["query_original"], timeline: [trace] };

test("failed GET, unchanged version, bad ETag and bad receipts stay unknown; only an exact replay releases it", async t => {
  const { button, find, model, posts, text, reads } = await mount(t);
  const select = find(".recovery-actions select");
  choose(select, reason);
  button("開啟人工核對").click();
  await until(() => find(unknown));
  const [first] = posts;
  assert.deepEqual(first, {
    url: queue + "/" + row.id + "/actions?kind=delivery", auth: "synthetic-one", etag: '"2"',
    body: JSON.stringify({ action: "handoff", reason }), key: first.key,
  });
  assert.ok(first.key);
  assert.ok(text().includes(first.key));
  assert.equal(button("重試同一筆操作"), undefined);
  model.get = () => failure(503);
  button("查詢原筆").click();
  await until(() => button("重新載入詳情"));
  assert.match(text(), /結果未知/);
  assert.equal(button(checkReceipt), undefined);
  model.get = () => detail(row);
  button("重新載入詳情").click();
  await until(() => find(unknown));
  assert.ok(text().includes(first.key));
  assert.equal(button(checkReceipt), undefined);
  model.get = () => detail(newer, { ETag: '"2"' });
  button("查詢原筆").click();
  await until(() => text().includes("checking"));
  assert.equal(button(checkReceipt), undefined);
  assert.equal(posts.length, 1);

  const latest = { ...recorded, version: 4, domain_state: "latest" };
  model.get = () => detail(latest);
  button("查詢原筆").click();
  await until(() => button(checkReceipt));
  assert.equal(posts.length, 1);
  assert.equal(reads.at(-1).url, queue + "/" + row.id + "?kind=delivery");
  assert.ok(find(unknown), "a matching handoff by itself is not the key's receipt");
  for (const respond of [
    () => failure(503), () => failure(409), () => detail(recorded, { "Idempotency-Replayed": "false" }),
    () => detail({ ...recorded, timeline: [{ ...trace, id: crypto.randomUUID() }] }, { "Idempotency-Replayed": "true" }),
  ]) {
    const previous = find(unknown);
    model.post = respond;
    button(checkReceipt).click();
    await until(() => find(unknown) && find(unknown) !== previous);
    assert.ok(text().includes(first.key));
    assert.equal(button("查詢原始結果"), undefined);
  }
  const receipt = Promise.withResolvers();
  model.post = () => receipt.promise;
  const check = button(checkReceipt);
  check.click();
  check.click();
  await until(() => find(pending));
  assert.equal(posts.length, 6);
  for (const request of posts) assert.deepEqual(request, first);
  receipt.resolve(detail(recorded, { "Idempotency-Replayed": "true" }));
  await until(() => text().includes("已記錄交接給交付作業員") && button("查詢原始結果"));
  assert.match(text(), /latest/);
  assert.doesNotMatch(text(), /checking/);
  assert.equal(button("開啟人工核對"), undefined);
  assert.ok(!text().includes(first.key));
});

test("unknown lookup at a newer version is still the original CAS; a 412 starts comparison", async t => {
  const { button, find, model, posts, text } = await mount(t);
  model.post = () => failure(503);
  button("查詢原始結果").click();
  await until(() => find(unknown));
  model.get = () => detail(newer);
  button("查詢原筆").click();
  await until(() => button(checkReceipt));
  assert.ok(!button("開啟人工核對"));
  model.post = () => failure(412);
  button(checkReceipt).click();
  await until(() => find(changed));
  assert.deepEqual(posts, [posts[0], posts[0]]);
  assert.deepEqual(JSON.parse(posts[0].body), { action: "query_original" });
  assert.match(text(), /v2.*v3/);
  assert.ok(!button("查詢原始結果"));
});

test("412 survives a failed read and another visit; discarded permissions cannot restore a handoff", async t => {
  const { button, find, model, posts, text, back, open } = await mount(t);
  choose(find(".recovery-actions select"), reason);
  model.post = () => failure(412);
  model.get = () => failure(503);
  button("開啟人工核對").click();
  await until(() => button("重新載入詳情"));
  assert.ok(!button("查詢原始結果"));
  model.get = () => detail(row);
  button("重新載入詳情").click();
  await until(() => find(changed));
  button("比較差異").click();
  await until(() => button("查詢原筆"));
  assert.equal(button("重新套入仍有效內容"), undefined);
  assert.equal(button("捨棄草稿，確認使用新版"), undefined);
  model.get = () => detail(recorded);
  await back();
  await open();
  assert.ok(find(changed));
  button("比較差異").click();
  await until(() => button("捨棄草稿，確認使用新版"));
  assert.match(text(), /待核對原始回執/);
  assert.equal(button("重新套入仍有效內容"), undefined);
  button("捨棄草稿，確認使用新版").click();
  await until(() => button("查詢原始結果"));
  assert.ok(!button("開啟人工核對"));
  assert.equal(posts.length, 1);
});

test("a pending case locks across queue reloads and does not lock another kind with the same id", async t => {
  const { button, find, model, posts, text, open, back } = await mount(t);
  const delayed = Promise.withResolvers();
  model.post = () => delayed.promise;
  button("查詢原始結果").click();
  await until(() => find(pending));
  const other = { ...row, kind: "refund", related_id: crypto.randomUUID(), domain_state: "other" };
  model.items = [row, other];
  button("重新載入").click();
  await until(() => !find(".recovery-detail") && find("#recovery-refund-" + row.id));
  await open();
  assert.ok(find(pending));
  assert.ok(button("查詢原始結果").disabled);
  await open(other);
  assert.ok(!find(pending));
  assert.ok(!text().includes(posts[0].key));
  model.post = () => failure(422);
  button("查詢原始結果").click();
  await until(() => find(".recovery-detail [role=alert]"));
  assert.notEqual(posts[1].key, posts[0].key);
  assert.ok(posts[1].url.endsWith("/actions?kind=refund"));
  delayed.reject(new TypeError("lost response"));
  await delay(30);
  assert.ok(!text().includes(posts[0].key) && text().includes("other"));
  await back();
  await open();
  assert.ok(find(unknown) && text().includes(posts[0].key));
  assert.equal(posts.length, 2);
});

for (const change of ["case", "identity", "queue denial", "detail denial"]) {
  test("delayed success cannot replace the view after " + change, async t => {
    const { button, find, model, posts, reads, text, open, back } = await mount(t);
    const delayed = Promise.withResolvers();
    model.post = () => delayed.promise;
    choose(find(".recovery-actions select"), reason);
    button("開啟人工核對").click();
    await until(() => find(pending));
    const other = { ...row, id: crypto.randomUUID(), related_id: crypto.randomUUID(), domain_state: "other" };
    if (change === "case") {
      model.items = [row, other];
      button("搜尋").click();
      await open(other);
    } else if (change === "identity") {
      model.items = [{ ...row, domain_state: "second-identity" }];
      choose(find(".identity select"), "two");
      await until(() => reads.at(-1).auth === "synthetic-two");
      await open();
      assert.match(text(), /second-identity/);
    } else if (change === "queue denial") {
      model.list = () => failure(403);
      button("搜尋").click();
      await until(() => find(".provider-recovery [role=alert]") && !find(".recovery-detail"));
    } else {
      await back();
      model.get = () => failure(404);
      model.list = () => Response.json({ items: [], counts: {}, next_after: null });
      find(".recovery-link").click();
      await until(() => find(".recovery-detail [role=alert]") && !find(".recovery-link"));
    }
    const before = text();
    const count = reads.length;
    delayed.resolve(detail(recorded));
    await delay(40);
    assert.equal(text(), before);
    assert.equal(reads.length, count);
    assert.equal(posts.length, 1);
    assert.ok(!text().includes(posts[0].key));
    if (change.endsWith("denial")) assert.ok(!find(".recovery-facts") && !find(".recovery-actions"));
  });
}

test("a delayed original GET cannot expose its data after an identity switch", async t => {
  const { button, find, model, reads, posts, text, open } = await mount(t);
  button("查詢原始結果").click();
  await until(() => find(unknown));
  const delayed = Promise.withResolvers();
  model.get = () => delayed.promise;
  button("查詢原筆").click();
  await until(() => text().includes("讀取原業務"));
  model.get = () => detail({ ...row, domain_state: "second-identity" });
  choose(find(".identity select"), "two");
  await until(() => reads.at(-1).auth === "synthetic-two");
  await open();
  delayed.resolve(detail({ ...newer, provider_ref: "private-reference" }));
  await delay(40);
  assert.match(text(), /second-identity/);
  assert.doesNotMatch(text(), /private-reference/);
  assert.ok(!text().includes(posts[0].key));
  assert.equal(posts.length, 1);
});

test("a 200 without a recorded handoff cannot invent a responsible role", async t => {
  const { button, find, model, posts, text } = await mount(t);
  choose(find(".recovery-actions select"), reason);
  model.post = () => detail(newer); // newer version but no handoff
  button("開啟人工核對").click();
  await until(() => find(unknown) || text().includes("已記錄交接"));
  assert.doesNotMatch(text(), /已記錄交接/);
  assert.ok(find(unknown) && text().includes(posts[0].key));
});

test("checking a receipt reauthorizes the original and a denial hides all previous evidence", async t => {
  const { button, find, model, posts, text } = await mount(t);
  choose(find(".recovery-actions select"), reason);
  button("開啟人工核對").click();
  await until(() => find(unknown));
  model.get = () => detail(recorded);
  button("查詢原筆").click();
  await until(() => button(checkReceipt));
  model.post = () => failure(403);
  model.items = [];
  button(checkReceipt).click();
  await until(() => find(".recovery-detail [role=alert]") && !find(".recovery-link"));
  assert.deepEqual(posts, [posts[0], posts[0]]);
  assert.ok(!find(".recovery-facts") && !find(unknown) && !button(checkReceipt));
  for (const privateValue of [posts[0].key, row.id, trace.id, trace.actor_id, "待核對原始回執"]) {
    assert.ok(!text().includes(privateValue));
  }
});

test("reopening the route retains an unresolved key without using browser storage", async t => {
  const { window, button, find, model, posts, text, open } = await mount(t);
  button("查詢原始結果").click();
  await until(() => find(unknown));
  model.get = () => detail(newer);
  window.location.hash = "#/unregistered";
  await until(() => !find(".provider-recovery"));
  window.location.hash = "#/operations/jobs";
  await open();
  assert.ok(find(unknown) && text().includes(posts[0].key));
  assert.equal(posts.length, 1);
  assert.ok(!JSON.stringify([window.localStorage, window.sessionStorage]).includes(posts[0].key));
});

test("a denied refund filter cannot erase the unresolved command on an authorized delivery", async t => {
  const { button, find, model, posts, text, open } = await mount(t);
  button("查詢原始結果").click();
  await until(() => find(unknown));
  model.list = () => failure(403);
  choose(find(".recovery-filters select"), "refund");
  await until(() => find(".provider-recovery [role=alert]") && !find(".recovery-detail"));
  model.list = undefined;
  choose(find(".recovery-filters select"), "delivery");
  await open();
  assert.ok(find(unknown) && text().includes(posts[0].key));
  assert.equal(button("查詢原始結果"), undefined);
});

test("a version bump with an old observation cannot stand in for a lookup receipt", async t => {
  const { button, find, model, posts, text } = await mount(t);
  model.post = () => detail({ ...row, version: 3 });
  button("查詢原始結果").click();
  await until(() => find(unknown) || text().includes("已查詢原筆"));
  assert.ok(find(unknown) && !text().includes("已查詢原筆"));
  const event = { ...trace, action: "query_original", assigned_role: null, reason: null,
    observation: "succeeded", correlation_id: newer.last_lookup.correlation_id };
  const lookup = { ...newer, timeline: [event] };
  model.get = () => detail(lookup);
  button("查詢原筆").click();
  await until(() => button(checkReceipt));
  model.post = () => detail(lookup, { "Idempotency-Replayed": "true" });
  button(checkReceipt).click();
  await until(() => text().includes("已查詢原筆") && button("查詢原始結果"));
  assert.match(text(), /待原業務模組驗證/);
  assert.deepEqual(posts, [posts[0], posts[0]]);
});
