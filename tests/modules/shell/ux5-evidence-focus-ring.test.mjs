// S00.1: 證據 ID, 接手 and 查詢原筆 each need room for their focus ring before the button that follows.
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

const style = node => window.getComputedStyle(node);
const fill = (name, value) => {
  const field = find(`form [name="${name}"]`);
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, value);
  field.dispatchEvent(new Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }));
};
/** Two inline controls with nothing between them, so only margins separate them. */
function clear(first, second, ...inside) {
  assert.equal(first.nextSibling, second);
  assert.equal(style(first.parentElement).display, "block");
  const gap = [first, ...inside].reduce((sum, node) => sum + px(style(node).marginRight), px(style(second).marginLeft));
  const reach = ring.width_px + ring.offset_px;
  assert.equal(reach, 4);
  assert.ok(gap >= reach, `${gap}px before ${second.textContent} cannot hold a ${reach}px focus ring`);
}
/** The new spacing reaches no other button of the page. */
function onlyMoved(...expected) {
  const moved = [...document.querySelectorAll("button")].filter(node => px(style(node).marginLeft) > 0);
  assert.deepEqual(moved.map(node => node.textContent), expected.map(node => node.textContent));
}

/** Opens a research signing item, the only one that asks for evidence. Its commands never get an answer. */
async function openItem(t, { offers = ["transfer"], people = ["peer"] } = {}) {
  const posts = [];
  const list = { shown: true };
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
    if (init.method === "POST") {
      assert.equal(url, "/api/v1/people/work-items/r1/actions");
      posts.push([init.headers.get("If-Match"), init.headers.get("Idempotency-Key"), init.body]);
      throw new TypeError("network");
    }
    if (url === "/api/v1/work-items") return Response.json({ items: !list.shown ? [] : [{
      title: "合成報告", source: "合成來源", reason: "合成原因", subject: "合成對象", work_type: "合成", workspace: "合成工作區",
      next_step: "查看迴避與改派", status: "in_progress", priority: "normal", due_at: null, open_path: "/admin/access",
      work_item_id: "w1", assignee: "待指派",
      assignment: { condition: "合成條件", operation: "change_people_work_item", object_id: "r1", offers } }] });
    if (url === "/api/v1/people/work-items") return Response.json({ items: [{
      report_version_id: "r1", revision: 1, assignee_id: null, state: "ready_to_sign", expires_at: "2027-01-02T00:00:00Z",
      allowed_actions: ["assign"], history: [], eligible_assignees: people.map(id => ({ staff_id: id, name: "合成" + id })) }] });
    return Response.json({ status: 404, code: "not_found" }, { status: 404 });
  };
  await import(pathToFileURL(built(/src="\/admin\/([^"]+\.js)"/)) + "?case=" + encodeURIComponent(t.name));
  await until(() => button("轉派"));
  return { posts, list };
}

async function openForm(t) {
  const { posts, list } = await openItem(t);
  button("轉派").click();
  await until(() => find('form [name="evidence"]') && button("建立合成證據"));
  return { field: find('form [name="evidence"]'), create: button("建立合成證據"), posts, list };
}

test("證據 ID keeps its whole focus ring clear of 建立合成證據", async t => {
  const { field, create } = await openForm(t);
  const label = field.closest("label");
  assert.equal(label.lastElementChild, field);
  clear(label, create, field);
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
  onlyMoved(create);
  create.click();
  await until(() => field.value === "synthetic-evidence");
});

test("接手 keeps its whole focus ring clear of 轉派", async t => {
  await openItem(t, { offers: ["take_over", "transfer"], people: ["me", "peer"] });
  clear(button("接手"), button("轉派"));
  onlyMoved(button("轉派"));
});

test("查詢原筆 keeps its whole focus ring clear of 以原請求重送, beside the item and above the list", async t => {
  const { field, create, posts, list } = await openForm(t);
  create.click();
  await until(() => field.value === "synthetic-evidence");
  fill("target", "peer");
  fill("reason", "工作量調整");
  button("確認轉派").click();
  await until(() => button("查詢原筆"));
  onlyMoved();
  button("查詢原筆").click();
  await until(() => button("以原請求重送"));
  assert.ok(button("查詢原筆").closest('[aria-label="責任指派"]'));
  clear(button("查詢原筆"), button("以原請求重送"));
  onlyMoved(button("以原請求重送"));
  // The spacing must not change what the button does.
  button("以原請求重送").click();
  await until(() => posts.length === 2 && button("查詢原筆") && !button("以原請求重送"));
  assert.deepEqual(posts[0], posts[1]);
  button("查詢原筆").click();
  await until(() => button("以原請求重送"));

  // The same notice moves above the list once its item is no longer there.
  list.shown = false;
  button("更新清單").click();
  await until(() => !find('[aria-label="責任指派"]') && button("以原請求重送"));
  clear(button("查詢原筆"), button("以原請求重送"));
  onlyMoved(button("以原請求重送"));
});
