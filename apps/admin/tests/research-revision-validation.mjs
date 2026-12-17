// From apps/admin: npm install --no-save --no-package-lock jsdom@26.1.0
// node --test tests/research-revision-validation.mjs
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";
import { JSDOM } from "jsdom";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { build } from "vite";

test("a replacement file clears the field error and submits the preserved revision once", async (t) => {
  const root = fileURLToPath(new URL("../", import.meta.url));
  const outDir = await mkdtemp(root + ".research-test-");
  t.after(() => rm(outDir, { recursive: true, force: true }));
  await build({
    root, configFile: false, logLevel: "error",
    build: {
      outDir, lib: { entry: { forms: "src/features/research/ResearchForms.tsx", api: "src/features/research/api.ts" },
        formats: ["es"], fileName: (_, name) => name + ".js" },
      rolldownOptions: { external: ["react", "react/jsx-runtime"] },
    },
  });
  const { UploadForm } = await import(pathToFileURL(join(outDir, "forms.js")).href);
  const { ResearchApi } = await import(pathToFileURL(join(outDir, "api.js")).href);
  const dom = new JSDOM("<main></main>");
  const { window } = dom;
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  // jsdom lacks File.arrayBuffer and a writable FileList. Supply a native
  // Node File while letting FormData read both textareas from the real form.
  let selected;
  globalThis.FormData = class extends window.FormData {
    get(name) { return name === "file" ? selected : super.get(name); }
  };
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });
  const posts = [];
  const api = new ResearchApi(async (path, options) => {
    posts.push({ path, ...options });
    return Response.json({}, { status: 201 });
  }, "case");
  const workspace = {
    report: { current_version_id: "v1" },
    versions: [{ id: "v1", version_number: 1, channel_texts: [] }],
  };
  await act(() => app.render(createElement(UploadForm, { api, workspace, etag: '"1"', onChanged() {} })));
  const form = document.querySelector("form");
  const { file, change_summary: summary, signal_text: signal } = form.elements;
  summary.value = "補充來源";
  signal.value = "修訂後的訊號";
  const choose = async (bytes) => {
    selected = new File([bytes], "研究.md");
    await act(() => { file.dispatchEvent(new window.Event("change", { bubbles: true })); });
  };
  const submit = () => act(async () => {
    form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));
  });
  await choose(Uint8Array.of(0xc3, 0x28));
  await submit();
  assert.equal(posts.length, 0);
  const alert = document.querySelector('[role="alert"]');
  assert.match(alert.textContent, /請.*UTF-8.*重新選擇/);
  assert.equal(file.getAttribute("aria-invalid"), "true");
  assert.equal(file.getAttribute("aria-describedby"), alert.id);
  const content = "\uFEFF研究修訂\r\n";
  await choose(content);
  assert.equal(document.querySelector('[role="alert"]'), null);
  assert.equal(file.hasAttribute("aria-invalid"), false);
  assert.equal(summary.value, "補充來源");
  assert.equal(signal.value, "修訂後的訊號");
  assert.equal(posts.length, 0);
  await submit();
  assert.equal(posts.length, 1);
  assert.equal(posts[0].method, "POST");
  assert.equal(posts[0].path, "/api/v1/review-cases/case/research-versions");
  assert.equal(posts[0].headers["If-Match"], '"1"');
  assert.deepEqual(JSON.parse(posts[0].body), {
    filename: "研究.md", content, change_summary: "補充來源", signal_text: "修訂後的訊號", base_version_id: "v1",
  });
});
