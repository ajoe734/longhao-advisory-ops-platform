// npm install --no-save --no-package-lock jsdom@26.1.0
// npm run build && node --test tests/workbench-return-focus.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { JSDOM } from "jsdom";

const dist = new URL("../dist/", import.meta.url);
const page = readFileSync(new URL("index.html", dist), "utf8");
const actor = { key: "service-agent", label: "客服", actor_id: "synthetic", roles: ["service_agent"],
  group: "test", authorization: "synthetic-service" };
const item = {
  work_item_id: "support:case", workspace: "客服", work_type: "案件", title: "合成案件",
  source: "test", subject: "test", reason: "test", assignee: "客服", due_at: null,
  priority: "normal", status: "completed", next_step: "查看", open_path: "/support/case",
  correlation_reference: null, safe_recovery: null,
};

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(`Timed out waiting for ${check}`);
}

// Run the built shell with saved return context, a held HTTP response and a simulated viewport.
for (const action of ["ordinary", "sidebar", "scroll", "PageDown", "wheel"]) {
  test("worklist return during loading: " + action, async t => {
    const dom = new JSDOM(page, { url: "https://example.invalid/admin/?as=service-agent#/work", pretendToBeVisual: true });
    t.after(() => dom.window.close());
    for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement", "Element", "AbortController"]) {
      globalThis[key] = dom.window[key];
    }
    window.sessionStorage.setItem("longhao.admin.worklist-context:service-agent",
      JSON.stringify({ filter: "completed", focusId: item.work_item_id, scrollY: 1607 }));
    window.scrollTo = ({ top }) => { window.scrollY = top; };
    const response = Promise.withResolvers();
    let pending = false;
    globalThis.fetch = async url => {
      if (url === "/health/ready") return Response.json({ status: "ready" });
      if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
      assert.equal(url, "/api/v1/work-items");
      pending = true;
      await response.promise;
      return Response.json({ items: [item] });
    };
    const entry = new URL(document.querySelector('script[type="module"]').src).pathname.replace("/admin/", "");
    await import(new URL(entry + "?test=" + action, dist));
    await until(() => pending && document.querySelector(".worklist-state[aria-busy=true]"));
    const sidebar = document.querySelector('.sidebar a[href="#/support"]');
    // A queued scroll event from the detail view collapsing must not cancel an ordinary return.
    if (action === "ordinary") window.dispatchEvent(new Event("scroll"));
    if (action === "sidebar") sidebar.focus();
    if (action === "scroll") {
      window.scrollY = 120;
      window.dispatchEvent(new Event("scroll"));
    }
    if (action === "PageDown") document.body.dispatchEvent(new window.KeyboardEvent("keydown", { key: action, bubbles: true }));
    if (action === "wheel") document.body.dispatchEvent(new window.WheelEvent("wheel", { deltaY: 100, bubbles: true }));
    const expectedFocus = action === "sidebar" ? sidebar : document.body;
    const expectedScroll = action === "ordinary" ? 1607 : window.scrollY;
    response.resolve();
    await until(() => document.getElementById(item.work_item_id));
    await delay(30); // Include the original post-render restoration timer.
    assert.equal(document.querySelector(".worklist-controls select").value, "completed");
    assert.ok(document.activeElement === (action === "ordinary" ? document.getElementById(item.work_item_id) : expectedFocus));
    assert.equal(window.scrollY, expectedScroll);
  });
}

// Second scenario: the saved row is gone by the time the list loads (filtered out, or
// resolved away while the user was elsewhere) and only a different row remains. An ordinary
// return must still restore the saved scroll position and hand focus to the row now in the
// removed row's place (Y1), but an explicit cancel (scroll/PageDown/wheel) must stop that
// same redirect from stealing focus back from <body> (Y2).
for (const action of ["ordinary", "sidebar", "scroll", "PageDown", "wheel"]) {
  test("worklist return when the saved row is gone: " + action, async t => {
    const dom = new JSDOM(page, { url: "https://example.invalid/admin/?as=service-agent#/work", pretendToBeVisual: true });
    t.after(() => dom.window.close());
    for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement", "Element", "AbortController"]) {
      globalThis[key] = dom.window[key];
    }
    window.sessionStorage.setItem("longhao.admin.worklist-context:service-agent",
      JSON.stringify({ filter: "completed", focusId: "support:removed", scrollY: 1607 }));
    window.scrollTo = ({ top }) => { window.scrollY = top; };
    const response = Promise.withResolvers();
    let pending = false;
    globalThis.fetch = async url => {
      if (url === "/health/ready") return Response.json({ status: "ready" });
      if (url === "/internal/platform/dev-identities") return Response.json({ items: [actor] });
      assert.equal(url, "/api/v1/work-items");
      pending = true;
      await response.promise;
      return Response.json({ items: [item] }); // "support:removed" never comes back.
    };
    const entry = new URL(document.querySelector('script[type="module"]').src).pathname.replace("/admin/", "");
    await import(new URL(entry + "?test=missing-" + action, dist));
    await until(() => pending && document.querySelector(".worklist-state[aria-busy=true]"));
    const sidebar = document.querySelector('.sidebar a[href="#/support"]');
    if (action === "ordinary") window.dispatchEvent(new Event("scroll"));
    if (action === "sidebar") sidebar.focus();
    if (action === "scroll") {
      window.scrollY = 120;
      window.dispatchEvent(new Event("scroll"));
    }
    if (action === "PageDown") document.body.dispatchEvent(new window.KeyboardEvent("keydown", { key: action, bubbles: true }));
    if (action === "wheel") document.body.dispatchEvent(new window.WheelEvent("wheel", { deltaY: 100, bubbles: true }));
    const expectedScroll = action === "ordinary" ? 1607 : window.scrollY;
    // Only an ordinary return is allowed to redirect; every explicit cancel leaves focus on
    // <body> (or wherever the user already moved it) instead of stealing it back.
    const expectedFocus = action === "sidebar" ? sidebar : action === "ordinary" ? undefined : document.body;
    response.resolve();
    await until(() => document.getElementById(item.work_item_id));
    await delay(30); // Include the original post-render restoration timer.
    assert.equal(document.querySelector(".worklist-controls select").value, "completed");
    assert.ok(document.activeElement === (expectedFocus ?? document.getElementById(item.work_item_id)), action);
    assert.equal(window.scrollY, expectedScroll, action);
  });
}
