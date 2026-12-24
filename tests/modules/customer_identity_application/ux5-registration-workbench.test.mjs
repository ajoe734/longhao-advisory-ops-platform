// Real App, hash routing, workbench, queue, receipt and command client.
// Replay this run's composed ASGI responses at the transport boundary.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const root = new URL("../../../apps/admin/", import.meta.url);
const admin = createRequire(new URL("package.json", root));
const { JSDOM } = admin("jsdom");
const { build } = admin("vite");
const [bundle] = await build({
  root: fileURLToPath(root), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "App" } },
});
const script = bundle.output.find(item => item.type === "chunk").code;
const records = JSON.parse(execFileSync("python3", [
  fileURLToPath(new URL("test_ux5_registration_work_items.py", import.meta.url)),
], { cwd: new URL("../../../", import.meta.url), env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, encoding: "utf8" }));
const operator = "cms-operator";
const finance = "finance-operator";
const original = records[operator];
const { id, customer_id: customer, answer_sha256: digest } = original.detail;
const list = "/api/v1/legendflow/registrations";
const scoped = list + "?customer_id=" + customer;
const read = list + "/" + id;
const card = "/api/v1/customers/" + customer + "/360";
const work = "/api/v1/work-items";
const link = original.work.items.find(item => item.open_path.includes(id)).open_path;
const other = "00000000-0000-4000-8000-000000000099";
const problem = status => Response.json({ code: status === 409 ? "registration_list_changed" : "failed",
  correlation_id: "ref-" + status, detail: "private-error" }, { status });
const json = row => Response.json(row, { headers: { ETag: '"' + row.version + '"' } });

function login(t, actor = operator, path = "/work", overrides = {}) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=" + actor + "#" + path, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { document } = window;
  const find = selector => document.querySelector(selector);
  const button = label => [...document.querySelectorAll("button")].find(item => item.textContent.trim() === label);
  const text = () => find("main").textContent;
  const reads = [], writes = [], unexpected = [];
  const identities = Object.keys(records).map(key => ({
    key, label: key, group: "合成", actor_type: "human", actor_id: key,
    roles: [key.replaceAll("-", "_")], authorization: "synthetic-" + key,
  }));
  window.confirm = () => true;
  window.scrollTo = () => {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M01", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    const key = identities.find(row => init.headers.get("Authorization") === row.authorization)?.key;
    const data = records[key];
    if (!data) { unexpected.push("identity"); return problem(401); }
    if (init.method && init.method !== "GET") {
      writes.push({ url, ...init });
      return overrides.post?.() ?? problem(503);
    }
    reads.push({ url, key, include: init.headers.get("X-Include-Open-Corrections") });
    if (key === finance && url !== card) { unexpected.push(url); return problem(403); }
    if (url === work) return Response.json(overrides.work ?? data.work);
    if (url === card) return overrides.card?.() ?? json(data.context);
    if (url === read) return overrides.detail?.(key) ?? json(data.detail);
    if (url === list || url.startsWith(list + "?")) return overrides.page?.(url) ?? Response.json(data.page);
    unexpected.push(url);
    return problem(404);
  };
  t.after(() => { window.close(); assert.deepEqual(unexpected, []); });
  window.eval(script);
  async function until(check) {
    for (let i = 0; i < 250; i++) {
      if (check()) return;
      await delay(10);
    }
    assert.fail("No match for " + check + " — " + text());
  }
  function change(input, value) {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value").set.call(input, value);
    input.dispatchEvent(new window.Event(input.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
  }
  async function open() {
    await until(() => button("開啟工作"));
    find('[id="registration:' + id + '"] > button').click();
    await until(() => window.location.hash === "#" + link && text().includes(digest));
  }
  return { window, find, button, text, reads, writes, until, change, open };
}

for (const actor of Object.keys(records).filter(key => key !== finance)) {
  test(actor + " opens the original from My Work and the same customer queue without ID entry", async t => {
    const ui = login(t, actor);
    await ui.open();
    assert.deepEqual(ui.reads.map(r => r.url), [work, card, read]);
    assert.equal(ui.reads.at(-1).include, "true");
    assert.ok(ui.text().includes(original.detail.event_id));
    assert.equal(!!ui.button("提出更正要求"), actor === operator);
    ui.button("查看本戶收件清單").click();
    await ui.until(() => ui.find("tbody tr button"));
    assert.equal(ui.reads.at(-1).url, scoped);
    assert.equal(!!ui.find('select[name="has_open_correction"]'), actor === operator);
    assert.ok(!ui.text().includes(digest));
    ui.find('button[aria-label="開啟收件 ' + id + '"]').click();
    await ui.until(() => ui.text().includes(digest));
    assert.deepEqual(ui.reads.slice(-2).map(r => r.url), [card, read]);
    ui.button("返回原工作清單").click();
    await ui.until(() => ui.button("開啟工作"));
    assert.equal(ui.reads.at(-1).url, work);
    assert.ok(ui.reads.every(r => r.key === actor));
    assert.deepEqual(ui.writes, []);
  });
}

const queuePath = "/customers/" + customer + "?registrations";
const pageWith = (changes, next_cursor = null) => Response.json({
  ...original.page, next_cursor, items: [{ ...original.page.items[0], ...changes }],
});
const newer = { ...original.detail, version: 2, event_version: 2, answers_version: "Q-02", answer_sha256: "b".repeat(64) };

for (const [path, initial] of [[link, read], [queuePath, scoped]]) {
  test("switch to finance clears " + (path === link ? "the pinned receipt" : "the scoped queue") + " without preloading it", async t => {
    const ui = login(t, operator, path, { detail: () => json(original.recovered) });
    await ui.until(() => path === link ? ui.button("查詢原筆") : ui.find("tbody tr button"));
    assert.ok(ui.text().includes(path === link ? original.body.reason_code : id));
    ui.change(ui.find(".identity select"), finance);
    await ui.until(() => ui.find('[data-state="denied"]'));
    assert.deepEqual(ui.reads.map(r => [r.key, r.url]), [[operator, card], [operator, initial], [finance, card]]);
    assert.ok(ui.text().includes(customer));
    assert.ok(!ui.text().includes(id) && !ui.text().includes(digest) && !ui.text().includes(original.body.reason_code));
    assert.ok(!ui.button("查看本戶收件清單") && !ui.button("開啟收件") && !ui.button("查詢原筆"));
    assert.deepEqual(ui.writes, []);
  });
}

test("legacy Customer360 lookup is directly usable and only reads a receipt on submit", async t => {
  const ui = login(t, operator, "/customers/" + customer);
  await ui.until(() => ui.find(".lookup input"));
  const field = ui.find(".lookup input");
  assert.ok(!field.closest("details:not([open]), [hidden]"), "the existing lookup must be visible");
  assert.deepEqual(ui.reads.map(r => r.url), [card]);
  ui.change(field, id);
  ui.button("開啟收件").click();
  await ui.until(() => ui.text().includes(digest));
  assert.deepEqual(ui.reads.map(r => r.url), [card, read]);
  assert.deepEqual(ui.writes, []);
});

test("global queue restores filter and focus through a fresh GET, selecting the exact customer", async t => {
  const ui = login(t, operator, "/customers?registrations");
  await ui.until(() => ui.find("tbody tr button"));
  ui.change(ui.find("select[name=state]"), "validated");
  await ui.until(() => ui.reads.length === 2 && ui.find("tbody tr button"));
  ui.find("tbody tr button").click();
  await ui.until(() => ui.text().includes(digest));
  ui.button("返回收件清單").click();
  await ui.until(() => ui.find("tbody tr button"));
  assert.equal(ui.find("select[name=state]").value, "validated");
  assert.equal(ui.window.document.activeElement, ui.find("tbody tr button"));
  assert.deepEqual(ui.reads.map(r => r.url), [list, list + "?state=validated", card, read, list + "?state=validated"]);
  assert.deepEqual(ui.writes, []);
});

test("scoped queue discards changed page and cursor, 503 retries first, 403 erases rows", async t => {
  const pages = [pageWith({}, "opaque"), problem(409), problem(503), pageWith({}), problem(403)];
  const ui = login(t, operator, queuePath, { page: () => pages.shift() });
  await ui.until(() => ui.button("下一頁"));
  ui.button("下一頁").click();
  await ui.until(() => ui.find('[data-state="failed"]'));
  assert.match(ui.text(), /捨棄舊分頁.*ref-503/s);
  assert.ok(!ui.text().includes(id) && !ui.find('[data-state="empty"]'));
  ui.button("重新載入").click();
  await ui.until(() => ui.find("tbody tr button"));
  ui.button("更新清單").click();
  await ui.until(() => ui.find('[data-state="denied"]'));
  assert.ok(!ui.text().includes(id) && !ui.button("開啟收件"));
  assert.deepEqual(ui.reads.map(r => r.url), [card, scoped, scoped + "&cursor=opaque", scoped, scoped, scoped]);
  assert.deepEqual(ui.writes, []);
});

for (const [name, path, overrides, expectedReads] of [
  ["different customer in 360", link, { card: () => json({ ...original.context,
    customer: { ...original.context.customer, id: other } }) }, [card]],
  ["foreign queue row", queuePath, { page: () => pageWith({ customer_id: other }) }, [card, scoped]],
  ...["id", "customer_id", "tenant_id"].map(field => [
    "mismatched receipt " + field, link, { detail: () => json({ ...original.detail, [field]: other }) }, [card, read],
  ]),
  ["foreign correction", link, { detail: () => {
    const data = structuredClone(original.recovered);
    data.open_corrections[0].request.registration_id = other;
    return json(data);
  } }, [card, read]],
]) {
  test(name + " cannot open evidence or cause a write", async t => {
    const ui = login(t, operator, path, overrides);
    await ui.until(() => ui.find('[data-state="denied"]'));
    assert.ok(!ui.text().includes(digest) && !ui.text().includes(other) && !ui.text().includes(original.body.reason_code));
    assert.ok(!ui.button("提出更正要求") && !ui.button("開啟收件"));
    assert.deepEqual(ui.reads.map(r => r.url), expectedReads);
    assert.deepEqual(ui.writes, []);
  });
}

test("duplicate version fails closed before detail, stale deep link needs fresh selection", async t => {
  const ui = login(t, operator, link + "&version=2", { detail: () => json(newer), page: () => pageWith(newer) });
  await ui.until(() => ui.find('[data-state="failed"]'));
  assert.deepEqual(ui.reads.map(r => r.url), [card]);
  ui.window.location.hash = link;
  await ui.until(() => ui.find('[data-state="changed"]'));
  assert.ok(!ui.button("提出更正要求") && !ui.text().includes(newer.answer_sha256));
  ui.button("查看本戶收件清單").click();
  await ui.until(() => ui.find("tbody tr button"));
  ui.find("tbody tr button").click();
  await ui.until(() => ui.button("提出更正要求"));
  assert.ok(ui.text().includes(newer.answer_sha256));
  assert.ok(ui.window.location.hash.endsWith("&version=2"));
  assert.deepEqual(ui.writes, []);
});

test("switch during detail load ignores the previous operator's late notification", async t => {
  const late = Promise.withResolvers();
  const ui = login(t, operator, link, {
    detail: key => key === operator ? late.promise : json(records["internal-auditor"].detail),
  });
  await ui.until(() => ui.reads.some(r => r.url === read));
  ui.change(ui.find(".identity select"), "internal-auditor");
  await ui.until(() => ui.text().includes(digest));
  late.resolve(json(original.recovered));
  await delay(40);
  assert.ok(!ui.text().includes(original.body.reason_code) && !ui.button("提出更正要求"));
  assert.equal(ui.reads.at(-1).key, "internal-auditor");
  assert.deepEqual(ui.writes, []);
});

async function send(ui) {
  ui.button("提出更正要求").click();
  await ui.until(() => ui.find("dialog[open]"));
  ui.find('input[value="answers_version"]').click();
  ui.change(ui.find('input[name="reason_code"]'), original.body.reason_code);
  await ui.until(() => ui.text().includes(original.body.reason_code));
  const button = ui.button("送出更正要求");
  button.click();
  button.click();
}

test("work selection cannot send an old draft on a newer preflight version", async t => {
  const source = {};
  const ui = login(t, operator, "/work", source);
  await ui.open();
  source.detail = () => json(newer);
  await send(ui);
  await ui.until(() => ui.find('[data-state="changed"]'));
  ui.button("比較差異").click();
  await ui.until(() => ui.button("核對新版"));
  assert.ok(ui.text().includes(original.body.reason_code) && ui.text().includes(newer.answer_sha256));
  ui.button("核對新版").click();
  await ui.until(() => ui.button("提出更正要求"));
  assert.equal(ui.find('input[name="reason_code"]').value, "");
  assert.equal(ui.find('input[value="answers_version"]').checked, false);
  assert.deepEqual(ui.writes, []);
});

test("technical failure stays read-only, recovery reads the same receipt and compares versions", async t => {
  const source = { detail: () => json({ ...original.detail, state: "sync_failed", submission_state: "sync_failed" }) };
  const ui = login(t, operator, link, source);
  await ui.until(() => ui.find('[data-state="returned"]'));
  assert.match(ui.text(), /資訊維運.*請勿要求客戶重送/s);
  assert.ok(!ui.button("提出更正要求") && !ui.find('input[type="file"]'));
  source.detail = () => problem(503);
  ui.button("查來源證據").click();
  await ui.until(() => ui.find('[data-state="failed"]'));
  assert.ok(!ui.text().includes(digest) && !ui.button("提出更正要求"));
  source.detail = () => json(newer);
  ui.button("重新載入").click();
  await ui.until(() => ui.find('[data-state="changed"]'));
  assert.deepEqual(ui.reads.map(r => r.url), [card, read, read, read]);
  assert.deepEqual(ui.writes, []);
});

test("lost correction response, restart and provider receipt lookup never resend", async t => {
  const source = { post: () => { throw new TypeError("lost reply"); } };
  const ui = login(t, operator, "/work", source);
  await ui.open();
  await send(ui);
  await ui.until(() => ui.find('[data-state="unknown"]'));
  const [sent] = ui.writes;
  assert.equal(sent.url, read + "/correction-requests");
  assert.equal(sent.method, "POST");
  assert.equal(sent.headers.get("If-Match"), '"1"');
  assert.ok(sent.headers.get("Idempotency-Key"));
  assert.deepEqual(JSON.parse(sent.body), original.body);
  assert.ok(!ui.button("提出更正要求"));
  source.detail = () => problem(503);
  ui.button("查詢原筆").click();
  await ui.until(() => ui.find('[data-state="failed"]'));
  assert.equal(ui.writes.length, 1);
  ui.window.close();
  const fresh = login(t, operator, "/work", { work: original.reopened, detail: () => json(original.recovered) });
  await fresh.open();
  const request = original.recovered.open_corrections[0].request;
  assert.ok(fresh.text().includes(request.id) && fresh.text().includes(request.provider_reference));
  assert.ok(!fresh.button("提出更正要求"));
  fresh.button("查詢原筆").click();
  await fresh.until(() => fresh.reads.length === 4 && fresh.text().includes(request.provider_reference));
  assert.deepEqual(fresh.reads.map(r => r.url), [work, card, read, read]);
  assert.deepEqual(fresh.writes, []);
});

test("inconsistent event version or ETag blocks the original until a consistent read", async t => {
  const reads = [
    json({ ...original.detail, event_version: 2 }),
    Response.json(original.detail, { headers: { ETag: '"2"' } }),
    json(original.detail),
  ];
  const ui = login(t, operator, link, { detail: () => reads.shift() });
  for (const remaining of [2, 1]) {
    await ui.until(() => reads.length === remaining && ui.find('[data-state="failed"]'));
    assert.ok(!ui.button("提出更正要求") && !ui.text().includes(digest));
    ui.button("重新載入").click();
  }
  await ui.until(() => ui.button("提出更正要求"));
  assert.deepEqual(ui.writes, []);
});

test("same customer queue drops restricted filters and cursor after a 403", async t => {
  const pages = [pageWith({}), pageWith({}, "revoked"), problem(403), pageWith({})];
  const ui = login(t, operator, queuePath, { page: () => pages.shift() });
  await ui.until(() => ui.find("tbody tr button"));
  ui.change(ui.find("select[name=has_open_correction]"), "false");
  await ui.until(() => ui.button("下一頁"));
  ui.button("下一頁").click();
  await ui.until(() => ui.find('[data-state="denied"]'));
  assert.equal(ui.find("select[name=has_open_correction]").value, "");
  assert.ok(!ui.text().includes(id));
  ui.button("更新清單").click();
  await ui.until(() => ui.find("tbody tr button"));
  assert.equal(ui.reads.at(-1).url, scoped);
  assert.deepEqual(ui.writes, []);
});
