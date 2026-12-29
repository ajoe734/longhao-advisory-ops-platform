// Mounted UC-20 and S14 screens. The Python test owns the ASGI app and provides a line transport.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const repo = fileURLToPath(new URL("../../../", import.meta.url));
const admin = join(repo, "apps/admin");
if (!process.argv.includes("--asgi")) {
  const patched = existsSync(join(repo, "events/examples/audit.service_referral_changed.v1.json"));
  execFileSync("python3", ["-m", "pytest", "-q", "-s", "--tb=short",
    "tests/modules/audit/test_ux5_service_referral_integration.py::" + (patched ? "test_mounted_dom" : "test_isolated_host")],
  { cwd: repo, stdio: "inherit", env: { ...process.env, PYTHONPATH: ".:apps/api/src" } });
} else {
  const require = createRequire(join(admin, "package.json"));
  const { JSDOM } = require("jsdom");
  const { window } = new JSDOM("<main></main>", { url: "https://example.invalid/" });
  const { document, FormData, sessionStorage } = window;
  Object.assign(globalThis, { window, document, FormData, sessionStorage, IS_REACT_ACT_ENVIRONMENT: true });
  const { act, createElement } = require("react");
  const { createRoot } = require("react-dom/client");
  const root = createRoot(document.querySelector("main"));
  const outDir = await mkdtemp(join(admin, ".referrals-"));
  const lines = createInterface({ input: process.stdin });
  const input = lines[Symbol.asyncIterator]();
  const read = async () => JSON.parse((await input.next()).value);
  const [normal, restricted, stale, planId, findingId] = await read();
  const calls = [];
  let queue = Promise.resolve();
  let fault = "";
  const fetchFor = actor => (path, options = {}) => {
    const current = fault;
    fault = "";
    const call = { actor, path, fault: current, method: options.method || "GET",
      headers: Object.fromEntries(new Headers(options.headers)), body: options.body };
    calls.push(call);
    const result = queue.then(async () => {
      process.stdout.write(JSON.stringify(call) + "\n");
      const [status, headers, data] = await read();
      if (current === "lost") throw new TypeError("synthetic lost response");
      return Response.json(data, { status, headers });
    });
    queue = result.catch(() => {});
    return result;
  };
  async function interact(fn) {
    await act(async () => { fn(); });
    // Flush chained React effects and ASGI reads as well as the initial click.
    for (let n = 0; n < 10; n++) {
      const previous = queue;
      await act(async () => { await previous; await new Promise(resolve => setImmediate(resolve)); });
      if (previous === queue) return;
    }
    assert.fail("component did not settle");
  }
  const text = () => document.body.textContent;
  function click(label) {
    const button = [...document.querySelectorAll("button")].find(b => b.textContent === label);
    assert.ok(button && !button.disabled, label + " / " + text());
    return interact(() => button.click());
  }
  const choose = (label, value) => interact(() => {
    const select = [...document.querySelectorAll("select")].find(el => el.parentElement.textContent.startsWith(label));
    assert.ok(select, label);
    select.value = value;
    select.dispatchEvent(new window.Event("change", { bubbles: true }));
  });
  const inspect = async payload => {
    document.querySelector('input[name="case_id"]').value = payload.case_id;
    await click("核對來源事件");
  };
  try {
    await require("vite").build({
      root: admin, configFile: false, logLevel: "error", build: {
        outDir, lib: { entry: { screen: "src/screens/serviceWorkspace.tsx", work: "src/features/audit/Workbench.tsx",
          api: "src/features/audit/api.ts" }, formats: ["cjs"], fileName: (_, name) => name + ".cjs" },
        rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom", "react-dom/client"] },
      },
    });
    const { AuditApi } = require(join(outDir, "api.cjs"));
    const { AuditWorkbench } = require(join(outDir, "work.cjs"));
    const { ServiceWorkspaceCaseScreen } = require(join(outDir, "screen.cjs"));
    const audit = actor => interact(() => root.render(createElement(AuditWorkbench, { api: new AuditApi(fetchFor(actor)) })));
    await audit("internal-auditor");
    await click("服務案件轉介");
    fault = "timeout";
    await inspect(normal);
    assert.match(text(), /來源待查/);
    assert.doesNotMatch(text(), /接收轉介|沒有缺失/);
    await click("重讀轉介");
    assert.match(text(), /test_reason/);
    fault = "lost";
    await click("接收轉介");
    assert.match(text(), /結果未知/);
    await click("重讀轉介");
    assert.match(text(), /待判定 · 版本 1/);
    await choose("本頁可查閱計畫", planId);
    await choose("未結案缺失", findingId);
    document.querySelector('textarea[name="reason"]').value = "合成連結判定";
    fault = "lost";
    await click("確認連結缺失");
    await click("確認連結缺失");
    const sent = calls.filter(c => c.path.endsWith("/accept"));
    assert.equal(sent.length, 2);
    assert.equal(sent[0].headers["if-match"], '"1"');
    assert.ok(sent[0].headers["idempotency-key"]);
    assert.equal(sent[1].headers["idempotency-key"], sent[0].headers["idempotency-key"]);
    assert.deepEqual(JSON.parse(sent[1].body), { plan_id: planId, finding_id: findingId, materiality_rationale: "合成連結判定" });
    assert.match(text(), /已連結缺失 · 版本 2/);
    await click("開啟原缺失");
    assert.ok(document.getElementById("audit-finding-" + findingId).open);
    await click("查閱來源服務案件");
    assert.ok(document.querySelector('[aria-label="來源服務案件"]').textContent.includes(normal.case_id));
    await inspect(restricted);
    await click("接收轉介");
    await choose("處理方式", "reject");
    document.querySelector('textarea[name="reason"]').value = "合成受限理由";
    await click("確認不接受");
    assert.match(text(), /不接受 · 版本 2/);
    assert.doesNotMatch(text(), /合成受限理由/);
    await inspect(stale);
    await click("接收轉介");
    await choose("處理方式", "reject");
    document.querySelector('textarea[name="reason"]').value = "原始草稿";
    fault = "race";
    await click("確認不接受");
    await click("重讀並比較版本");
    assert.match(text(), /目前版本 2/);
    assert.equal(document.querySelector('textarea[name="reason"]').value, "原始草稿");
    await audit("audit-service-owner");
    assert.doesNotMatch(text(), /服務案件轉介|test_reason|原始草稿/);
    const start = calls.length;
    let reader = "service-agent";
    const fetcher = (url, init) => fetchFor(reader)(url, init);
    const service = payload => interact(() => root.render(createElement(ServiceWorkspaceCaseScreen, {
      path: "/support/" + payload.case_id, template: "/support/:id", fetcher,
      identity: { key: reader, roles: ["service_agent"] },
    })));
    await service(normal);
    await click("查閱轉介進度");
    assert.match(text(), /已連結缺失/);
    reader = "analyst";
    await click("重讀轉介進度");
    assert.match(text(), /無權查閱/);
    assert.doesNotMatch(text(), /已連結缺失/);
    reader = "service-agent";
    await service(restricted);
    await click("查閱轉介進度");
    assert.match(text(), /受限事項 · 不接受/);
    assert.doesNotMatch(text(), /合成受限理由|合成連結判定|test_reason/);
    assert.ok(calls.slice(start).every(c => !c.path.startsWith("/api/v1/audit/")));
  } finally {
    await act(async () => root.unmount());
    window.close();
    lines.close();
    process.stdin.unref();
    await rm(outDir, { recursive: true, force: true });
  }
}
