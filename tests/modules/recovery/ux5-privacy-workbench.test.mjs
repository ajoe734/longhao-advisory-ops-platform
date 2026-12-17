// Build apps/admin first. Run the shipped App and its actual identity switcher.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";

const admin = new URL("../../../apps/admin/", import.meta.url);
const { JSDOM } = createRequire(new URL("package.json", admin))("jsdom");
const html = readFileSync(new URL("dist/index.html", admin), "utf8");
const script = readFileSync(new URL("dist/" + html.match(/src="\/admin\/([^"]+)"/)[1], admin), "utf8");
const prefix = "/api/v1/operations/privacy-requests/";
const identities = Object.entries({
  owner: ["cms_operator"], maker: ["compliance_reviewer"], checker: ["compliance_supervisor"],
  both: ["compliance_reviewer", "compliance_supervisor"], service: ["service_agent"],
  mixed: ["delivery_operator", "finance_operator", "compliance_reviewer"],
}).map(([key, roles]) => ({
  key, roles, label: key, actor_type: "human", actor_id: crypto.randomUUID(), group: "合成",
  authorization: "token-" + key,
}));

async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail("Timed out waiting for " + check);
}

function change(element, value) {
  const win = element.ownerDocument.defaultView;
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value").set.call(element, value);
  element.dispatchEvent(new win.Event(element.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
}

async function mount(t, who, respond) {
  const { window } = new JSDOM(html, {
    url: "https://synthetic.invalid/admin/?as=" + who + "#/operations/jobs",
    runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const requests = [];
  window.confirm = () => true;
  window.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready" });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    if (url.startsWith("/api/v1/operations/recovery?")) {
      return Response.json({ items: [], next_after: null, counts: { waiting: 0, unknown: 0, succeeded: 0, failed: 0 } });
    }
    const actor = identities.find(i => i.authorization === init.headers.get("Authorization"))?.key;
    const request = { url, actor, method: init.method ?? "GET", body: init.body,
      etag: init.headers.get("If-Match"), key: init.headers.get("Idempotency-Key") };
    requests.push(request);
    return respond(request);
  };
  window.eval(script);
  const find = selector => window.document.querySelector(selector);
  const button = name => [...window.document.querySelectorAll(".screen button")].find(b => b.textContent === name);
  const text = () => find(".screen")?.textContent ?? "";
  await until(() => find(".identity select")?.value === who && find("#recovery-queue"));
  return { window, find, button, text, requests };
}

test("UI-34 opens S21.3 and returns to the filtered three-domain queue without preloading privacy data", async t => {
  const { window, find, button, requests } = await mount(t, "mixed");
  const select = find(".recovery-filters select");
  assert.deepEqual([...select.options].map(o => o.value), ["", "signature", "delivery", "refund"]);
  change(select, "delivery");
  assert.ok(button("個資請求"), "missing privacy mode at OperationsScreen");
  button("個資請求").click();
  await until(() => find("#privacy-id"));
  assert.equal(find("#recovery-queue"), null);
  assert.equal(window.document.activeElement, find("#privacy-id"));
  button("返回恢復清單").click();
  await until(() => find("#recovery-queue"));
  assert.equal(find(".recovery-filters select").value, "delivery");
  assert.equal(window.document.activeElement, button("個資請求"));
  assert.deepEqual(requests, []);
});
