// Run after npm run build, from apps/admin. jsdom does not measure layout.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";

test("S08.1 and S08.2 check the original version without granting a member ticket", async t => {
  const { JSDOM } = createRequire(resolve("package.json"))("jsdom");
  const dist = pathToFileURL(resolve("dist") + "/");
  const publication = crypto.randomUUID();
  const customer = crypto.randomUUID();
  const url = "https://synthetic.invalid/admin/?as=delivery#/deliveries?publication=" + publication + "&customer_id=" + customer;
  const { window } = new JSDOM(readFileSync(new URL("index.html", dist), "utf8"), { url, pretendToBeVisual: true });
  t.after(() => window.close());
  Object.defineProperties(window, { innerWidth: { value: 1440 }, innerHeight: { value: 900 } });
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement", "Element"]) {
    globalThis[key] = window[key];
  }
  const row = { id: crypto.randomUUID(), tenant_id: crypto.randomUUID(), customer_id: customer,
    version: 1, content_sha256: "a".repeat(64), channel: "legendflow", state: "unknown", purpose: "service",
    report_version_id: crypto.randomUUID(), publication_id: publication, link_check_available: true,
    allowed_actions: ["reconcile_delivery"], attempt_count: 1 };
  const notice = { ...row, id: crypto.randomUUID(), purpose: "withdrawn_notice", state: "failed",
    replaces_delivery_id: row.id, link_check_available: false, publication_state: "withdrawn", allowed_actions: [] };
  const stopped = { ...row, id: crypto.randomUUID(), state: "suppressed", last_error_code: "entitlement_revoked",
    entitlement_checked_at: "2026-12-25T03:04:05Z", allowed_actions: [] };
  let status = "unreadable", assigned = true, globalOperatorRead = false;
  let pendingCheck;
  const denied = () => Response.json({ status: 403, code: "forbidden", correlation_id: "denied" }, { status: 403 });
  const format = date => new Date(date).toLocaleString("zh-TW", { timeZone: "Asia/Taipei", timeZoneName: "short" });
  const at = "2026-12-26T05:06:07Z";
  const salesReads = [];
  const requests = [];
  globalThis.fetch = async (path, init = {}) => {
    const u = new URL(path, url);
    requests.push([u.pathname, init.method || "GET"]);
    if (u.pathname === "/health/ready") return Response.json({ status: "ready", modules: ["M01", "M09"].map(module_id => ({ module_id, status: "loaded" })) });
    if (u.pathname === "/internal/platform/dev-identities") return Response.json({ items: [{
      key: "delivery", label: "delivery", actor_id: crypto.randomUUID(), actor_type: "human",
      roles: ["delivery_operator"], group: "test", authorization: "synthetic-delivery",
    }, {
      key: "sales", label: "sales", actor_id: crypto.randomUUID(), actor_type: "human",
      roles: ["sales"], group: "test", authorization: "synthetic-sales",
    }] });
    if (u.pathname === `/api/v1/customers/${customer}/360`) return denied();
    assert.equal(u.pathname, "/api/v1/deliveries");
    if (new Headers(init.headers).get("Authorization") === "synthetic-sales") {
      salesReads.push(u.searchParams.get("customer_id"));
      if (!assigned) return denied();
      return Response.json({ items: [{ ...row, adoption_status: "unknown", allowed_actions: [],
        link_check_available: false, read_at: at }], as_of: at });
    }
    if (!u.searchParams.has("publication_id") && !u.searchParams.has("customer_id") && !u.searchParams.has("check_delivery_id")) {
      globalOperatorRead = true;
      return Response.json({ items: [], as_of: at });
    }
    assert.equal(u.searchParams.get("publication_id"), publication);
    if (u.searchParams.has("check_delivery_id")) {
      assert.equal(u.searchParams.get("check_delivery_id"), row.id);
      assert.equal(u.searchParams.get("publication_id"), row.publication_id);
      if (pendingCheck) await pendingCheck;
      return Response.json({ items: [{ ...row, link_status: status, link_checked_at: at }] });
    }
    assert.equal(u.searchParams.get("customer_id"), customer);
    return Response.json({ items: [row, notice, stopped], as_of: "2026-12-26T00:00:00Z" });
  };
  const until = async fn => {
    for (let i = 0; i < 300; i++) {
      if (fn()) return;
      await delay(20);
    }
    assert.fail(document.body.textContent.slice(-800));
  };
  const src = document.querySelector('script[type="module"]').src;
  await import(new URL(new URL(src).pathname.slice("/admin/".length), dist));
  const button = () => [...document.querySelectorAll("button")].find(b => b.textContent === "查核原報告連結");
  await until(() => document.querySelectorAll(".m09-panel tbody tr").length === 3);
  assert.match(document.body.textContent, /通知失敗 1 筆/);
  assert.match(document.body.textContent, /1 筆結果未知/);
  const rows = document.querySelectorAll(".m09-panel tbody tr");
  rows[0].querySelector("button").click();
  await until(button);
  for (const [value, label] of [["unreadable", "報告連結不可讀"], ["not_entitled", "舊連結權益不足"], ["readable", "原版本連結可讀"],
    ["withdrawn", "撤回完成，連結已停止"], ["corrected", "已有更正版本"]]) {
    status = value;
    button().click();
    await until(() => document.body.textContent.includes(label));
    assert.ok(document.body.textContent.includes("原報告連結檢查時點：" + format(at)));
  }
  // Leaving and reopening even the same row must not attach an old check
  // time to a detail that never requested it.
  let finish;
  pendingCheck = new Promise(resolve => { finish = resolve; });
  button().click();
  await until(() => document.body.textContent.includes("查核中"));
  rows[1].querySelector("button").click();
  await until(() => document.body.textContent.includes("撤回完成"));
  assert.equal(button(), undefined);
  assert.doesNotMatch(document.body.textContent, /原報告連結檢查時點/);
  rows[0].querySelector("button").click();
  await until(button);
  finish();
  await delay(100);
  assert.doesNotMatch(document.body.textContent, /原報告連結檢查時點/);
  rows[2].querySelector("button").click();
  await until(() => document.body.textContent.includes("權益檢查時點：" + format(stopped.entitlement_checked_at)));

  // The sales-only account gets a denied M01 joined summary. The delivery
  // entry has its own scoped permission, including after reassignment.
  window.location.hash = "#/deliveries";
  await until(() => globalOperatorRead && !document.body.textContent.includes("權益檢查時點"));
  const identity = document.querySelector(".identity select");
  identity.value = "sales";
  identity.dispatchEvent(new window.Event("change", { bubbles: true }));
  await until(() => document.body.textContent.includes("請從本人負責的客戶"));
  assert.equal(document.querySelector('nav a[href="#/deliveries"]'), null);
  assert.deepEqual(salesReads, []);
  window.location.hash = "#/customers/" + customer;
  const history = () => [...document.querySelectorAll("button")].find(b => b.textContent === "查看交付與會員回報");
  await until(history);
  history().click();
  await until(() => document.body.textContent.includes("會員回報：未知"));
  assert.equal(window.location.hash, "#/deliveries?customer_id=" + customer);
  assert.equal(button(), undefined);
  assigned = false;
  document.querySelector(".m09-panel button").click();
  await until(() => !document.body.textContent.includes("會員回報：未知") && salesReads.length >= 3);
  assert.ok(salesReads.every(id => id === customer));
  window.location.hash = "#/customers/" + customer;
  await until(() => salesReads.length >= 4 && document.body.textContent.includes("無權限查看客戶資料"));
  assert.equal(history(), undefined);
  assert.ok(requests.every(([path, method]) => method === "GET" && !path.includes("/member/")));
});
