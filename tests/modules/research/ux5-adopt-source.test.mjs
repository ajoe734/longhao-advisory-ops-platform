import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { act, createElement } = require("react");
const { createRoot } = require("react-dom/client");
const { build } = await import(pathToFileURL(require.resolve("vite")));
const root = fileURLToPath(admin);
const outDir = await mkdtemp(join(root, ".research-test-"));
after(() => rm(outDir, { recursive: true, force: true }));
await build({
  root, configFile: false, logLevel: "error",
  build: {
    outDir, lib: { entry: "src/features/research/ResearchWorkbench.tsx", formats: ["es"], fileName: () => "workbench.js" },
    rolldownOptions: { external: ["react", "react/jsx-runtime"] },
  },
});
const { ResearchWorkbench } = await import(pathToFileURL(join(outDir, "workbench.js")));
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { once } from "node:events";

test("assigned analyst rechecks changed source and recovers a lost M07 receipt through HTTP", async t => {
  const python = spawn("python3", ["tests/modules/research/test_ux5_adopt_source.py"], {
    cwd: fileURLToPath(new URL("../../../", import.meta.url)),
    env: { ...process.env, PYTHONPATH: ".:apps/api/src" }, stdio: ["pipe", "pipe", "inherit"],
  });
  const exit = once(python, "exit");
  t.after(async () => { python.stdin.end(); assert.deepEqual(await exit, [0, null]); });
  const replies = createInterface({ input: python.stdout })[Symbol.asyncIterator]();
  const read = async () => JSON.parse((await replies.next()).value);
  const caseId = await read();
  const { window } = new JSDOM("<main></main>");
  const { document } = window;
  Object.assign(globalThis, { window, document, FormData: window.FormData, IS_REACT_ACT_ENVIRONMENT: true });
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });
  const posts = [], results = [];
  let inflight;
  async function send(url, { method = "GET", body, headers }) {
    const request = { url, method, body, headers };
    if (method === "POST") posts.push(request);
    else assert.match(url, /research-workbench/);
    python.stdin.write(JSON.stringify({ ...request, missing: results.length === 0, advance: method === "POST" && posts.length === 1 }) + "\n");
    const result = await read();
    results.push(result);
    if (method === "POST" && posts.length === 2) throw new Error("lost reply");
    return new Response(result.body, result);
  }
  const fetcher = (url, options) => (inflight = send(url, options));
  async function settle() {
    while (inflight) {
      const request = inflight;
      inflight = null;
      await act(async () => { await request.catch(() => {}); });
    }
  }
  await act(() => app.render(createElement(ResearchWorkbench, { caseId, fetcher })));
  await settle();
  const page = () => document.body.textContent;
  const button = text => [...document.querySelectorAll("button")].find(b => b.textContent.includes(text));
  const adopt = () => button("採用此來源版本");
  async function click(target) {
    assert.ok(target && !target.matches(":disabled"));
    await act(async () => target.click());
    await settle();
  }
  assert.match(page(), /來源驗證快照缺漏/);
  assert.ok(!adopt());
  assert.equal(document.querySelector('a[href^="#/research/candidates/"]').getAttribute("href"),
    "#/research/candidates/" + JSON.parse(results[0].body).candidate_id);
  await click(button("重新核對來源"));
  assert.match(page(), /synthetic Pantheon research/);
  assert.match(page(), /synthetic evidence bundle/);
  assert.ok(button("上傳並建立新版本"));
  for (let round = 0; round < 2; round++) {
    const fields = adopt().form.elements;
    for (const [name, value] of Object.entries({ title: "合成研究", market: "TWSE", instrument_code: "2330",
      instrument_type: "equity", signal_text: "維持配置", risks: "市場風險", audience: "合成訂戶" })) {
      fields.namedItem(name).value = value;
    }
    const checks = [...fields].filter(f => f.type === "checkbox");
    assert.equal(checks.length, 4);
    assert.ok(checks.every(f => !f.checked));
    await click(adopt());
    assert.equal(posts.length, round);
    for (const check of checks) await click(check);
    if (!round) {
      fields.instrument_type.value = "etf";
      await act(() => fields.instrument_type.dispatchEvent(new window.Event("change", { bubbles: true })));
      assert.ok(checks.every(f => !f.checked));
      fields.instrument_type.value = "equity";
      for (const check of checks) await click(check);
    }
    await click(adopt());
    if (!round) assert.match(page(), /來源或附件已更新/);
  }
  assert.match(page(), /結果未知/);
  assert.ok(adopt().matches(":disabled"));
  await click(button("查回原筆採用結果"));
  assert.deepEqual(posts[2], posts[1]);
  assert.equal(posts[1].url, "/api/v1/review-cases/" + caseId + "/research-versions/adopt-source");
  assert.notEqual(JSON.parse(posts[0].body).source_digest, JSON.parse(posts[1].body).source_digest);
  assert.ok(!("content" in JSON.parse(posts[1].body)));
  assert.deepEqual(results.map(r => r.status), [200, 200, 409, 200, 201, 201, 200]);
  assert.equal(results.at(-2).headers["idempotency-replayed"], "true");
  assert.equal(JSON.parse(results.at(-1).body).versions.length, 1);
  assert.match(page(), /市場風險/);
  assert.match(page(), /此版可編修及覆核/);
  assert.ok(!adopt() && button("上傳並建立新版本"));
});
