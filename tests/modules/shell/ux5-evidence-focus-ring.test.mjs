// S00.1: the 證據 ID field needs room for its focus ring before 建立合成證據.
// Builds and mounts the real App with its built stylesheet. Only HTTP is simulated.
// jsdom has no layout, so this proves structure and style rules, never painted pixels.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = await import(pathToFileURL(require.resolve("vite")));
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".evidence-ring-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({ root, logLevel: "error", build: { outDir, sourcemap: false, chunkSizeWarningLimit: 5000 } });

const html = readFileSync(join(outDir, "index.html"), "utf8");
const built = pattern => join(outDir, html.match(pattern)[1]);
const css = readFileSync(built(/href="\/admin\/([^"]+\.css)"/), "utf8");
const { focus_ring: ring } = JSON.parse(readFileSync(new URL("../../../design/tokens.json", import.meta.url), "utf8"));

const find = selector => document.querySelector(selector);
const button = text => [...document.querySelectorAll("button")].find(node => node.textContent === text);
async function until(check) {
  for (let i = 0; i < 300; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(`${check}\n${find("#main")?.textContent}`);
}
/** A computed length in px. jsdom keeps var() as written, so read the token from :root. */
function px(value) {
  const token = value.match(/^var\((--[\w-]+)\)$/)?.[1];
  const length = token ? css.match(new RegExp(`${token}:\\s*([^;}]+)`))?.[1] : value || "0px";
  assert.match(length ?? "", /^(0|[\d.]+px)$/, `cannot read the length ${value}`);
  return parseFloat(length);
}

/** Opens the 轉派 form of a research signing item, the only one that asks for evidence. */
async function openForm(t) {
  const dom = new JSDOM(html, { url: "https://example.invalid/admin/?as=me#/work", pretendToBeVisual: true });
  t.after(() => dom.window.close());
  for (const key of ["window", "document", "location", "Event", "MutationObserver", "Node", "HTMLElement",
    "Element", "AbortController", "FormData"]) globalThis[key] = dom.window[key];
  window.scrollTo = () => {};
  document.head.append(Object.assign(document.createElement("style"), { textContent: css }));
  globalThis.fetch = async (url, init = {}) => {
    if (url === "/health/ready") return Response.json({ status: "ready", modules: [{ module_id: "M07", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: [
      { key: "me", actor_id: "me", roles: ["research_supervisor"], label: "合成主管", authorization: "me" }] });
    if (url === "/internal/platform/world/assets") return Response.json({ asset_id: "synthetic-evidence" });
    assert.ok(!init.method || init.method === "GET", "this test never sends an assignment");
    if (url === "/api/v1/work-items") return Response.json({ items: [{
      title: "合成報告", source: "合成來源", reason: "合成原因", subject: "合成對象", work_type: "合成", workspace: "合成工作區",
      next_step: "查看迴避與改派", status: "in_progress", priority: "normal", due_at: null, open_path: "/admin/access",
      work_item_id: "w1", assignee: "待指派",
      assignment: { condition: "合成條件", operation: "change_people_work_item", object_id: "r1", offers: ["transfer"] } }] });
    if (url === "/api/v1/people/work-items") return Response.json({ items: [{
      report_version_id: "r1", revision: 1, assignee_id: null, state: "ready_to_sign", expires_at: "2027-01-02T00:00:00Z",
      allowed_actions: ["assign"], history: [], eligible_assignees: [{ staff_id: "peer", name: "合成同事" }] }] });
    return Response.json({ status: 404, code: "not_found" }, { status: 404 });
  };
  await import(pathToFileURL(built(/src="\/admin\/([^"]+\.js)"/)) + "?case=" + encodeURIComponent(t.name));
  await until(() => button("轉派"));
  button("轉派").click();
  await until(() => find('form [name="evidence"]') && button("建立合成證據"));
  return { field: find('form [name="evidence"]'), create: button("建立合成證據") };
}

test("證據 ID keeps its whole focus ring clear of 建立合成證據", async t => {
  const { field, create } = await openForm(t);
  // Both sit on one inline line with nothing between them, so only margins separate them.
  const label = field.closest("label");
  assert.equal(label.lastElementChild, field);
  assert.equal(label.nextSibling, create);
  const style = node => window.getComputedStyle(node);
  assert.equal(style(label.parentElement).display, "block");
  const gap = px(style(field).marginRight) + px(style(label).marginRight) + px(style(create).marginLeft);
  const reach = ring.width_px + ring.offset_px;
  assert.equal(reach, 4);
  assert.ok(gap >= reach, `${gap}px between the field and the button cannot hold a ${reach}px focus ring`);
});

test("the shared ring, control size and evidence action are unchanged", async t => {
  const { field, create } = await openForm(t);
  const rule = css.match(/\.app-shell :focus-visible:focus-visible[^{]*\{([^}]*)\}/)[1];
  assert.match(rule, /outline:\s*var\(--focus-width\) solid var\(--focus-color\)/);
  assert.match(rule, /outline-offset:\s*2px/);
  assert.equal(px("var(--focus-width)"), ring.width_px);
  for (const node of [field, create]) {
    assert.ok(node.closest(".app-shell"));
    assert.equal(px(window.getComputedStyle(node).minHeight), 36);
    assert.equal(px(window.getComputedStyle(node).borderRadius), 6);
  }
  // The new spacing reaches no other button of the page.
  const moved = [...document.querySelectorAll("button")].filter(node => px(window.getComputedStyle(node).marginLeft) > 0);
  assert.deepEqual(moved.filter(node => node !== create).map(node => node.textContent), []);
  create.click();
  await until(() => field.value === "synthetic-evidence");
});
