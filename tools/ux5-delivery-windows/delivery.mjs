import { crc32, inflateSync } from "node:zlib";
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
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
  assert.match(record.version, /^\d+\.\d+\.\d+\.\d+$/);
  assert.deepEqual(record.rows.map(r => r.name), names);
  const images = new Set();
  for (const r of record.rows) {
    assert.deepEqual(r.identity, identity);
    assert.equal(r.version, record.version);
    assert.equal(r.status, "passed");
    assert.equal(r.locale, "zh-TW");
    assert.deepEqual(r.errors, []);
    assert.deepEqual(r.assertions, states[r.name]);
    for (const phrase of r.assertions) assert.ok(r.text.includes(phrase), phrase);
    const png = readFileSync(join(dir, r.name + ".png"));
    assert.equal(sha(png), r.digest);
    checkPng(png);
    images.add(r.digest);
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
  assert.equal(images.size, 8);
}

function requestCounts(requests) {
  return { lookups: requests.filter(x => x.path.endsWith("/reconciliation")).length,
    redrives: requests.filter(x => x.path.endsWith("/redrive")).length };
}

async function capture(browser, name, identity, dist, dir) {
  const f = fixture(name);
  const r = { name, identity, version: browser.version(), id: f.row.id, route: f.route, roles: f.actor.roles,
    requests: [], errors: [], assertions: states[name], status: "failed" };
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, locale: "zh-TW", serviceWorkers: "block" });
  page.setDefaultTimeout(8000);
  page.on("pageerror", e => r.errors.push(String(e)));
  const origin = "https://synthetic.invalid";
  const button = name => page.getByRole("button", { name, exact: true });
  try {
    await page.route("**/*", async route => {
      const req = route.request(), url = new URL(req.url()), path = url.pathname;
      if (url.origin !== origin) {
        r.errors.push("external request blocked");
        return route.abort();
      }
      if (path === "/favicon.ico") return route.fulfill({ status: 204 });
      if (path === "/admin/" || /^\/admin\/assets\/[\w.-]+$/.test(path))
        return route.fulfill({ path: join(dist, path.slice(7) || "index.html") });
      const [status, json] = f.answer(req.method(), url);
      r.requests.push({ method: req.method(), path: path + url.search, status, state: json.state,
        key: req.headers()["idempotency-key"], match: req.headers()["if-match"], body: req.postDataJSON() });
      return route.fulfill({ status, json, headers: { ETag: '"' + (json.version ?? 1) + '"' } });
    });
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
    await page.getByText(r.assertions.at(-1), { exact: false }).first().scrollIntoViewIfNeeded();
    r.text = (await page.locator("body").innerText()).replace(/\s+/g, " ");
    for (const phrase of r.assertions) assert.ok(r.text.includes(phrase), phrase);
    assert.deepEqual(r.errors, []);
    r.status = "passed";
  } catch (e) { r.errors.push(String(e)); }
  finally {
    try {
      r.text ??= await page.locator("body").innerText();
      r.digest = sha(await page.screenshot({ path: join(dir, name + ".png") }));
    } catch (e) { r.errors.push(String(e)); r.status = "failed"; }
    await page.close();
  }
  r.counts = requestCounts(r.requests);
  return r;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [, , mode, dir, raw] = process.argv;
  const identity = JSON.parse(raw);
  const file = join(dir, "browser.json");
  if (mode === "collect") {
    assert.equal(process.platform, "win32");
    const admin = resolve("apps/admin");
    const result = { identity, version: null, rows: names.map(name => ({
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
          result.rows[names.indexOf(name)].reason = String(error);
        }
        writeFileSync(file, JSON.stringify(result, null, 2));
      }
    } finally { await browser.close(); }
  }
  validate(JSON.parse(readFileSync(file)), identity, dir);
}
