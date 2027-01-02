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
  let status = "unreadable";
  const requests = [];
  globalThis.fetch = async (path, init = {}) => {
    const u = new URL(path, url);
    requests.push([u.pathname, init.method || "GET"]);
    if (u.pathname === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M09", status: "loaded" }] });
    if (u.pathname === "/internal/platform/dev-identities") return Response.json({ items: [{
      key: "delivery", label: "delivery", actor_id: crypto.randomUUID(), actor_type: "human",
      roles: ["delivery_operator"], group: "test", authorization: "synthetic-delivery",
    }] });
    assert.equal(u.pathname, "/api/v1/deliveries");
    assert.equal(u.searchParams.get("publication_id"), publication);
    if (u.searchParams.has("check_delivery_id")) {
      assert.equal(u.searchParams.get("check_delivery_id"), row.id);
      assert.equal(u.searchParams.get("publication_id"), row.publication_id);
      return Response.json({ items: [{ ...row, link_status: status }] });
    }
    assert.equal(u.searchParams.get("customer_id"), customer);
    return Response.json({ items: [row, notice], as_of: "2026-12-26T00:00:00Z" });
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
  await until(() => document.querySelectorAll(".m09-panel tbody tr").length === 2);
  assert.match(document.body.textContent, /通知失敗 1 筆/);
  assert.match(document.body.textContent, /1 筆結果未知/);
  const rows = document.querySelectorAll(".m09-panel tbody tr");
  rows[0].querySelector("button").click();
  await until(button);
  for (const [value, label] of [["unreadable", "報告連結不可讀"], ["not_entitled", "舊連結權益不足"], ["readable", "原版本連結可讀"]]) {
    status = value;
    button().click();
    await until(() => document.body.textContent.includes(label));
  }
  rows[1].querySelector("button").click();
  await until(() => document.body.textContent.includes("撤回完成"));
  assert.equal(button(), undefined);
  assert.ok(requests.every(([path, method]) => method === "GET" && !path.includes("/member/")));
});
