import { crc32, inflateSync } from "node:zlib";
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve, join } from "node:path";
import { pathToFileURL } from "node:url";

export const states = {
  "S08.1-全部成功": ["目前清單全部送達，已讀另計", "已送達 2", "已讀回執 1"],
  "S08.1-部分未知": ["有 1 筆結果未知，請先查原筆", "結果未明，僅查詢原交付，不重送", "查詢供應商並對帳"],
  "S08.1-權益不符": ["權益不符", "已停止", "解除後仍須重驗內容時效"],
  "S08.1-報告連結不可讀": ["報告連結不可讀，請修復原版本後再查核", "停止 1"],
  "S08.2-修訂待簽": ["修訂待簽時請回研究覆核", "查詢替代發布", "更正理由"],
  "S08.2-撤回完成": ["撤回完成，舊連結已停止", "請至逐會員交付核對通知回執"],
  "S08.2-通知部分失敗": ["通知失敗 1 筆", "必要通知，只核對原收件人", "通知所指原交付"],
  "S08.2-舊連結權益不足": ["舊連結權益不足", "請客服核對原契約與歷史保留政策"],
};
const names = Object.keys(states);
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const now = "2026-12-01T09:00:00Z";

export function fixture(name) {
  const index = names.indexOf(name);
  assert.ok(index >= 0);
  const correction = index === 4 || index === 5;
  const publication = { id: randomUUID(), tenant_id: randomUUID(), report_version_id: randomUUID(),
    state: index === 5 ? "withdrawn" : "published", recipient_count: 2, version: 3,
    valid_until: "2027-01-01T00:00:00Z", allowed_actions: index === 4 ? ["link_publication_correction"] : [] };
  const actor = { key: "delivery", actor_type: "human", actor_id: randomUUID(), label: "合成測試",
    group: "測試", roles: correction ? ["analyst"] : ["delivery_operator"], authorization: "synthetic-delivery" };
  const base = { tenant_id: publication.tenant_id, publication_id: publication.id, report_version_id: publication.report_version_id,
    channel: "legendflow", version: 4, content_sha256: "a".repeat(64), entitlement_version: 1,
    updated_at: now, created_at: now, attempt_count: 1, allowed_actions: [], receipts: [] };
  const success = { ...base, id: randomUUID(), customer_id: randomUUID(), state: "delivered",
    accepted_at: now, sent_at: now, delivered_at: now, read_at: now, entitlement_id: randomUUID() };
  const row = { ...base, id: randomUUID(), customer_id: randomUUID(), entitlement_id: randomUUID(), ...[
    { state: "delivered", accepted_at: now, sent_at: now, delivered_at: now },
    { state: "unknown", last_error_code: "provider_result_unknown", allowed_actions: ["reconcile_delivery"] },
    { state: "suppressed", last_error_code: "entitlement_terminated" },
    { state: "suppressed", last_error_code: "report_not_readable" },
    {}, {}, { state: "failed", purpose: "withdrawn_notice", replaces_delivery_id: randomUUID(), last_error_code: "provider_rejected" },
    { state: "delivered", delivered_at: now, link_check_available: true },
  ][index] };
  const route = correction ? "/publications/" + publication.id : "/deliveries";
  const lookup = "/api/v1/deliveries/" + row.id + "/reconciliation";
  function answer(method, url) {
    const path = url.pathname;
    if (method === "POST" && index === 1 && path === lookup) return [202, { ...row, version: 5 }];
    if (method !== "GET") return [403, {}];
    switch (path) {
      case "/health/ready": return [200, { status: "ready", modules: ["M08", "M09"].map(module_id => ({ module_id, status: "loaded" })) }];
      case "/internal/platform/dev-identities": return [200, { items: [actor] }];
      case "/api/v1/publications": return [200, { items: [publication], as_of: now }];
      case "/api/v1/publications/" + publication.id: return [200, publication];
      case "/api/v1/deliveries":
        if (url.searchParams.has("check_delivery_id")) {
          if (index !== 7 || url.searchParams.get("check_delivery_id") !== row.id ||
              url.searchParams.get("publication_id") !== publication.id) return [403, {}];
          return [200, { items: [{ ...row, link_status: "not_entitled" }], as_of: now }];
        }
        return [200, { items: [row, success], as_of: now }];
      default: return [404, {}];
    }
  }
  return { index, route, row, lookup, answer, actor };
}

function checkPng(png) {
  assert.equal(png.subarray(0, 8).toString("hex"), "89504e470d0a1a0a");
  assert.equal(png.toString("ascii", 12, 16), "IHDR");
  assert.equal(png.readUInt32BE(16), 1440);
  assert.equal(png.readUInt32BE(20), 900);
  assert.equal(png[24], 8);
  assert.ok([2, 6].includes(png[25]));
  const parts = [];
  for (let offset = 8; offset < png.length;) {
    const end = offset + 8 + png.readUInt32BE(offset);
    const type = png.toString("ascii", offset + 4, offset + 8);
    assert.equal(crc32(png.subarray(offset + 4, end)), png.readUInt32BE(end));
    if (type === "IDAT") parts.push(png.subarray(offset + 8, end));
    offset = end + 4;
    if (type === "IEND") {
      assert.equal(offset, png.length);
      const size = 900 * (1 + 1440 * (png[25] === 2 ? 3 : 4));
      assert.equal(inflateSync(Buffer.concat(parts), { maxOutputLength: size }).length, size);
      return;
    }
  }
  assert.fail("truncated PNG");
}

export function validate(record, identity, dir) {
  assert.deepEqual(record.identity, identity);
  assert.deepEqual(record.rows.map(r => r.name), names);
  assert.match(String(record.version), /^\d+\.\d+\.\d+\.\d+$/);
  const images = new Map(), problems = [];
  for (const r of record.rows) {
    try {
      validateRow(r, record, identity, dir, images);
    } catch (error) { problems.push(r.name + ": " + error.message); }
  }
  const files = record.rows.flatMap(r => (r.shots ?? []).map(shot => shot.file));
  if (JSON.stringify(readdirSync(dir).filter(f => f.endsWith(".png")).sort()) !== JSON.stringify([...files].sort()))
    problems.push("picture files differ from the recorded shots");
  if (problems.length) throw new Error(problems.join("\n"));
}

function validateRow(r, record, identity, dir, images) {
  assert.deepEqual(r.identity, identity);
  assert.equal(r.version, record.version);
  assert.equal(r.status, "passed", r.status + " " + JSON.stringify(r.errors ?? r.reason));
  assert.equal(r.locale, "zh-TW");
  assert.deepEqual(r.errors, []);
  assert.deepEqual(r.assertions, states[r.name]);
  for (const phrase of r.assertions) assert.ok(r.text.includes(phrase), phrase);
  assert.ok(r.shots.length > 0);
  const seen = new Set();
  r.shots.forEach((shot, n) => {
    assert.equal(shot.file, shotName(r.name, n));
    const png = readFileSync(join(dir, shot.file));
    assert.equal(sha(png), shot.digest, shot.file);
    checkPng(png);
    assert.ok(!images.has(shot.digest), shot.file + " repeats " + images.get(shot.digest));
    images.set(shot.digest, shot.file);
    // Only the first picture, the top of the page, may show just the context.
    assert.ok(n === 0 || shot.visible.length > 0, shot.file);
    for (const phrase of shot.visible) seen.add(phrase);
  });
  assert.deepEqual([...seen].sort(), [...r.assertions].sort(), "phrases outside every picture");
  const i = names.indexOf(r.name);
  const api = i === 4 || i === 5 ? "/api/v1/publications/" : "/api/v1/deliveries";
  assert.ok(r.requests.some(x => x.path.startsWith(api) && x.method === "GET"));
  assert.ok(r.requests.every(x => x.status === 200 || x.status === 202));
  if (i === 7) assert.ok(r.requests.some(x => x.path.includes("check_delivery_id=" + r.id)));
  assert.deepEqual(r.counts, requestCounts(r.requests));
  const writes = r.requests.filter(x => x.method !== "GET");
  assert.equal(writes.length, i === 1 ? 1 : 0);
  if (i === 1) {
    const [x] = writes;
    assert.equal(x.path, "/api/v1/deliveries/" + r.id + "/reconciliation");
    assert.equal(x.method, "POST");
    assert.equal(x.status, 202);
    assert.equal(x.match, '"4"');
    assert.ok(x.key);
    assert.deepEqual(x.body, { reason_code: "check_original" });
    assert.equal(x.state, "unknown");
  }
}

const shotName = (name, n) => name + (n ? "-" + (n + 1) : "") + ".png";

// An assertion that does not hold is a result. Anything else that stops a step
// (timeout, closed page, launch failure) says nothing about the product.
export const statusOf = error => error instanceof assert.AssertionError ? "failed" : "error";

// Runs in the page. True only when the whole phrase is painted in the viewport.
function phraseInView([phrase, scroll]) {
  const holders = [...document.body.querySelectorAll("*")].filter(el => el.textContent.includes(phrase) &&
    ![...el.children].some(child => child.textContent.includes(phrase)));
  for (const el of holders) {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    const at = el.textContent.indexOf(phrase), range = document.createRange();
    let offset = 0;
    for (const node of nodes) {
      const next = offset + node.length;
      if (at >= offset && at < next) range.setStart(node, at - offset);
      if (at + phrase.length > offset && at + phrase.length <= next) range.setEnd(node, at + phrase.length - offset);
      offset = next;
    }
    const rects = () => [...range.getClientRects()].filter(box => box.width && box.height);
    if (!rects().length) continue;
    if (scroll) el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
    if (rects().every(box => {
      const x = box.left + box.width / 2, y = box.top + box.height / 2;
      return box.left >= 0 && box.top >= 0 && box.right <= innerWidth && box.bottom <= innerHeight &&
        el.contains(document.elementFromPoint(x, y));
    })) return true;
  }
  return false;
}

function requestCounts(requests) {
  return { lookups: requests.filter(x => x.path.endsWith("/reconciliation")).length,
    redrives: requests.filter(x => x.path.endsWith("/redrive")).length };
}

const origin = "https://synthetic.invalid";

async function open(browser, dist, answer, r) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: "zh-TW", serviceWorkers: "block" });
  page.setDefaultTimeout(8000);
  page.on("pageerror", e => r.errors.push(String(e)));
  await page.route("**/*", async route => {
    const req = route.request(), url = new URL(req.url()), path = url.pathname;
    if (url.origin !== origin) {
      r.errors.push("external request blocked");
      return route.abort();
    }
    if (path === "/favicon.ico") return route.fulfill({ status: 204 });
    if (path === "/admin/" || /^\/admin\/assets\/[\w.-]+$/.test(path))
      return route.fulfill({ path: join(dist, path.slice(7) || "index.html") });
    const [status, json] = answer(req.method(), url);
    r.requests.push({ method: req.method(), path: path + url.search, status, state: json.state,
      key: req.headers()["idempotency-key"], match: req.headers()["if-match"], body: req.postDataJSON() });
    return route.fulfill({ status, json, headers: { ETag: '"' + (json.version ?? 1) + '"' } });
  });
  return page;
}

async function capture(browser, name, identity, dist, dir) {
  const f = fixture(name);
  const r = { name, identity, version: browser.version(), id: f.row.id, route: f.route, roles: f.actor.roles,
    requests: [], errors: [], assertions: states[name], shots: [], status: "error" };
  const page = await open(browser, dist, f.answer, r);
  const button = name => page.getByRole("button", { name, exact: true });
  async function shoot() {
    const file = shotName(name, r.shots.length), visible = [];
    for (const phrase of r.assertions) if (await page.evaluate(phraseInView, [phrase, false])) visible.push(phrase);
    r.shots.push({ file, visible, digest: sha(await page.screenshot({ path: join(dir, file) })) });
  }
  try {
    await page.goto(origin + "/admin/?as=delivery#" + f.route);
    r.locale = await page.evaluate(() => navigator.language);
    if ([1, 2, 3, 6, 7].includes(f.index)) {
      await button("查看原始回執與對帳").first().click();
      if (f.index === 7) await button("查核原報告連結").click();
      if (f.index === 1) {
        await page.locator("#m09-reason").fill("check_original");
        await Promise.all([page.waitForResponse(res => res.url() === origin + f.lookup), button("查詢供應商並對帳").click()]);
      }
    }
    await page.getByText(r.assertions[0], { exact: false }).first().waitFor();
    if (f.index === 4 || f.index === 5) assert.ok(await button("建立更正連結").isDisabled());
    r.text = (await page.locator("body").innerText()).replace(/\s+/g, " ");
    for (const phrase of r.assertions) assert.ok(r.text.includes(phrase), phrase);
    // First the top of the page with the role and the list, then each phrase still out of view.
    await page.evaluate(() => scrollTo({ top: 0, behavior: "instant" }));
    await shoot();
    for (const phrase of r.assertions) {
      if (r.shots.some(shot => shot.visible.includes(phrase))) continue;
      assert.ok(await page.evaluate(phraseInView, [phrase, true]), "cannot bring into view: " + phrase);
      await shoot();
    }
    assert.deepEqual(r.errors, []);
    r.status = "passed";
  } catch (e) {
    r.errors.push(String(e));
    r.status = statusOf(e);
    try {
      r.text ??= await page.locator("body").innerText();
      await shoot();
    } catch (error) { r.errors.push(String(error)); }
  } finally { await page.close(); }
  r.counts = requestCounts(r.requests);
  return r;
}

// The samples of the unchanged tests/delivery-monitor-layout.mjs, and the same
// samples with the fields the product demands before it offers a command
// (api.ts validTarget and deliveryClient). Facts to attribute the failures of the
// unchanged tests in this round. They never replace a result of those tests.
export const refs = [["UAT 未提供", null], ["short", "ref-1"], ["long", "synthetic" + "x".repeat(64)]];
export function sample(ref, complete) {
  const row = { id: randomUUID(), publication_id: randomUUID(), customer_id: randomUUID(),
    state: "unknown", channel: "legendflow", version: 1, allowed_actions: ["reconcile_delivery"],
    last_error_code: "provider_result_unknown", provider_message_ref: ref, attempt_count: 1,
    ...complete && { tenant_id: randomUUID(), content_sha256: "a".repeat(64) } };
  const actor = { key: "delivery", label: "delivery", actor_id: "delivery", roles: ["delivery_operator"],
    group: "test", authorization: "synthetic-delivery", ...complete && { actor_type: "human" } };
  return (method, { pathname }) => method !== "GET" ? [403, {}] : ({
    "/health/ready": [200, { status: "ready", modules: [{ module_id: "M09", status: "loaded" }] }],
    "/internal/platform/dev-identities": [200, { items: [actor] }],
    "/api/v1/deliveries": [200, { items: [row], as_of: "2026-01-01T00:00:00Z" }],
  })[pathname] ?? [404, {}];
}

async function measure(browser, dist, name, ref, complete) {
  const r = { name, complete, requests: [], errors: [] };
  const page = await open(browser, dist, sample(ref, complete), r);
  try {
    await page.goto(origin + "/admin/?as=delivery#/deliveries");
    const scroll = page.locator(".m09-table-scroll");
    await scroll.locator("td").first().waitFor();
    await scroll.focus();
    Object.assign(r, await scroll.evaluate(el => ({ client: el.clientWidth, content: el.scrollWidth })));
    await page.keyboard.press("ArrowRight");
    await page.waitForFunction(() => document.querySelector(".m09-table-scroll").scrollLeft > 0,
      null, { timeout: 3000 }).catch(() => {});
    r.left = await scroll.evaluate(el => el.scrollLeft);
    await page.getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
    await page.getByRole("heading", { name: "原始回執", exact: true }).waitFor();
    r.reason = await page.locator("#m09-reason").count() === 1;
    if (r.reason) await page.locator("#m09-reason").fill("check original");
    r.query = await page.getByRole("button", { name: "查詢供應商並對帳", exact: true }).isEnabled();
  } catch (e) { r.errors.push(String(e)); }
  finally { await page.close(); }
  return r;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , mode, dir, raw] = process.argv;
  const identity = JSON.parse(raw);
  const file = join(dir, "browser.json");
  if (mode === "collect") {
    assert.equal(process.platform, "win32");
    const admin = resolve("apps/admin");
    const result = { identity, version: null, samples: [], rows: names.map(name => ({
      name, identity, status: "not_run", reason: "Browser or capture unavailable. See browser.log",
    })) };
    writeFileSync(file, JSON.stringify(result, null, 2));
    const { chromium } = createRequire(join(admin, "package.json"))("playwright");
    const browser = await chromium.launch({ channel: identity.lane });
    result.version = browser.version();
    try {
      for (const name of names) {
        try {
          result.rows[names.indexOf(name)] = await capture(browser, name, identity, join(admin, "dist"), dir);
        } catch (error) {
          Object.assign(result.rows[names.indexOf(name)], { status: "error", reason: String(error) });
        }
        writeFileSync(file, JSON.stringify(result, null, 2));
      }
      for (const complete of [false, true]) for (const [name, ref] of refs)
        result.samples.push(await measure(browser, join(admin, "dist"), name, ref, complete));
      writeFileSync(file, JSON.stringify(result, null, 2));
    } finally { await browser.close(); }
  }
  validate(JSON.parse(readFileSync(file)), identity, dir);
}
