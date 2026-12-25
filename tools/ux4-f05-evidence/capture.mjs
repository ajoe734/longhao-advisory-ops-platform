// PR #119 only. Collect the F05 research file encoding evidence in headed Edge on Windows.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, openSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release, tmpdir, version as osVersion } from "node:os";
import { delimiter, join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";

const verifier = join(import.meta.dirname, "verify.py");
const sha256 = bytes => createHash("sha256").update(bytes).digest("hex");
const now = () => new Date().toISOString();

const content = "## 結論\r\n| 配置 | 5% |\r\n估值 120，風險中等。\r\n";
export const inputs = {
  "input-baseline.md": Buffer.from(content),
  "input-invalid.md": Buffer.of(0xc3, 0x28),
  "input-valid.md": Buffer.from(content),
  "input-revision.md": Buffer.from("## 結論\r\n| 配置 | 8% |\r\n估值 145，補入流動性風險與證據。\r\n"),
};
export const texts = {
  title: "合成研究 F05 編碼驗證",
  baseline: { summary: "建立第一版", signal: "合成訊號：第一版草案" },
  revision: { summary: "補入流動性風險", signal: "合成訊號：第二版草案，待覆核" },
};

// The product's own scenario fixture and server. Only an access log is added, so
// the requests that reached the server can be compared with the browser's record.
const FIXTURE = String.raw`
import json, logging, os

class Row(logging.Formatter):
    def format(self, record):
        _, method, path, _, status = record.args
        return json.dumps([method, path, status])

handler = logging.FileHandler(os.environ["F05_ACCESS_LOG"], mode="x", encoding="utf-8")
handler.setFormatter(Row())
access = logging.getLogger("uvicorn.access")
access.setLevel(logging.INFO)
access.propagate = False
access.addHandler(handler)
from run_windows import serve_fixture
serve_fixture("manual")
`;
const FIXTURE_FILES = ["listener.json", "records.json", "replay.json", "scenarios.json"];

function isolatedEnv() {
  const keep = new Set(["PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PROGRAMFILES",
    "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
    "HOMEDRIVE", "HOMEPATH", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"]);
  return { ...Object.fromEntries(Object.entries(process.env).filter(([key]) => keep.has(key.toUpperCase()))),
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: "1", NPM_CONFIG_UPDATE_NOTIFIER: "false",
    GIT_TERMINAL_PROMPT: "0", PYTHONUTF8: "1", PYTHONDONTWRITEBYTECODE: "1" };
}

// Record trusted DOM events only. Nothing here changes the page.
function observe() {
  window.f05Trace = [];
  for (const type of ["click", "change", "submit"]) {
    document.addEventListener(type, event => {
      const target = event.target;
      window.f05Trace.push([type, target.getAttribute("name") ?? target.textContent.trim().slice(0, 40), event.isTrusted]);
    }, true);
  }
}

async function sample() {
  const rect = el => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
    return { box: [r.x, r.y, r.width, r.height], visible: !!hit && el.contains(hit) };
  };
  const work = document.querySelector(".research-workbench");
  const input = work?.querySelector('input[type="file"]');
  const form = input?.closest("form");
  const file = input?.files[0];
  const bytes = file && new Uint8Array(await file.arrayBuffer());
  const select = [...work?.querySelectorAll("label") ?? []].find(el => el.textContent.startsWith("查看報告版本"))
    ?.querySelector("select");
  const focus = document.activeElement;
  return {
    trace: window.f05Trace.splice(0), hash: location.hash, viewport: [innerWidth, innerHeight],
    scroll: [scrollX, scrollY], foreground: document.visibilityState === "visible" && document.hasFocus(),
    actor: document.querySelector(".identity select").value,
    focus: [focus.tagName, focus.getAttribute("name") ?? focus.textContent.trim().slice(0, 40)],
    form: form ? {
      legend: form.querySelector("legend").textContent, disabled: input.matches(":disabled"),
      files: input.files.length, file: file ? file.name : null,
      hex: bytes ? [...bytes].map(b => b.toString(16).padStart(2, "0")).join("") : null,
      invalid: input.getAttribute("aria-invalid"), described: input.getAttribute("aria-describedby"),
      summary: form.elements.change_summary.value, signal: form.elements.signal_text.value, input: rect(input),
    } : null,
    alerts: [...work?.querySelectorAll('[role="alert"]') ?? []].map(el => ({
      id: el.id || null, text: el.textContent, field: !!form?.contains(el),
      resolved: !!el.id && document.getElementById(el.id) === el, rect: rect(el),
    })),
    notices: [...work?.querySelectorAll('[role="status"]') ?? []].map(el => el.textContent),
    selected: select?.value ?? null,
    options: select ? [...select.options].map(el => [el.value, el.textContent.trim()]) : [],
    digest: [...work?.querySelectorAll("details[open] dt") ?? []].find(el => el.textContent === "文件 SHA-256")
      ?.nextElementSibling.textContent ?? null,
    preview: work?.querySelector(".research-preview")?.textContent ?? null,
  };
}

async function exercise(context, origin, reviewCase, report, evidence, out) {
  const { http, steps } = evidence;
  const actors = new Map((await (await context.request.get(origin + "/internal/platform/dev-identities",
    { maxRedirects: 0 })).json()).items.map(item => [item.authorization, item.key]));
  const casePath = "/api/v1/review-cases/" + reviewCase;
  const rows = new Map();
  const pending = new Set();
  const faults = [];

  await context.addInitScript(observe);
  await context.routeWebSocket("**/*", socket => socket.close());
  await context.route("**/*", async route => {
    const request = route.request();
    if (new URL(request.url()).origin === origin && ["GET", "POST"].includes(request.method())) return route.continue();
    faults.push("blocked " + request.method() + " " + request.url());
    await route.abort();
  });
  context.on("request", request => {
    if (request.url().startsWith("blob:")) return;
    const url = new URL(request.url());
    const row = { seq: http.length + 1, ms: performance.now(), method: request.method(),
      path: url.pathname + url.search, actor: actors.get(request.headers().authorization) ?? null, status: null };
    if (row.method !== "GET") {
      const headers = request.headers();
      Object.assign(row, { ifMatch: headers["if-match"], keyHash: sha256(headers["idempotency-key"] ?? ""),
        body: request.postData() });
    }
    http.push(row);
    rows.set(request, row);
  });
  context.on("requestfailed", request => {
    if (rows.has(request)) rows.get(request).failure = request.failure()?.errorText ?? "failed";
  });
  context.on("requestfinished", request => {
    const row = rows.get(request);
    if (!row) return;
    const task = (async () => {
      const response = await request.response();
      row.status = response.status();
      if (!row.path.startsWith(casePath + "/research-")) return;
      const bytes = await response.body();
      row.etag = response.headers().etag ?? null;
      row.sha256 = sha256(bytes);
      if (!row.path.includes("/research-artifacts/")) row.response = bytes.toString("utf8");
    })().catch(error => faults.push(row.path + " " + error.message)).finally(() => pending.delete(task));
    pending.add(task);
  });

  const page = await context.newPage();
  page.setDefaultTimeout(30000);
  page.on("pageerror", error => faults.push("page error " + error.message));
  page.on("crash", () => faults.push("page crash"));
  evidence.page = page;

  const health = await page.goto(origin + "/health/ready");
  const { status, environment, provider_mode, loaded_modules } = await health.json();
  evidence.ready = { status, environment, provider_mode, loaded_modules };
  // CDP may report the Chromium build. Read the Edge brand on the loopback origin.
  const hints = await page.evaluate(() => navigator.userAgentData.getHighEntropyValues(["fullVersionList"]));
  report.edge = hints.fullVersionList.find(entry => entry.brand === "Microsoft Edge")?.version ?? null;
  evidence.platform = hints.platform;
  assert.match(report.edge ?? "", /^\d+\.\d+\.\d+\.\d+$/);

  const form = page.locator(".research-workbench form").filter({ has: page.locator('input[type="file"]') });
  const file = form.locator('input[type="file"]');
  const fieldAlert = form.locator('[role="alert"]');
  const versions = page.getByLabel("查看報告版本");

  async function settle() {
    // Leave time for an unexpected late request before counting.
    await page.waitForTimeout(1000);
    const deadline = performance.now() + 30000;
    while (pending.size || http.some(row => row.status === null && !row.failure)) {
      assert.ok(performance.now() < deadline, "A request did not finish");
      await page.waitForTimeout(100);
    }
    assert.deepEqual(faults, []);
  }
  async function step(name, target) {
    await settle();
    const natural = target ? await target.evaluate(el => {
      const r = el.getBoundingClientRect();
      return r.y >= 0 && r.y + r.height <= innerHeight;
    }) : null;
    if (target) await target.scrollIntoViewIfNeeded();
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    const state = await page.evaluate(sample);
    const image = name + ".png";
    writeFileSync(join(out, image), await page.screenshot({ fullPage: false }));
    steps.push({ step: name, ms: performance.now(), utc: now(), requests: http.length, image, natural, ...state });
    console.log("Captured", name, "after", http.filter(row => row.method === "POST").length, "POST");
  }
  async function choose(name) {
    const [chooser] = await Promise.all([page.waitForEvent("filechooser"), file.click()]);
    await chooser.setFiles(join(out, name));
  }
  async function write(field, value) {
    await form.locator(`[name="${field}"]`).click();
    await page.keyboard.press("Control+a");
    await page.keyboard.type(value);
  }
  const submit = () => form.getByRole("button", { name: "上傳並建立新版本", exact: true }).click();

  await page.goto(origin + "/admin/?as=analyst#/reviews/" + reviewCase);
  await form.waitFor();
  await step("open", form.locator("legend"));

  // The first version is the base for the unchanged upload and the revision.
  await write("title", texts.title);
  await choose("input-baseline.md");
  await write("change_summary", texts.baseline.summary);
  await write("signal_text", texts.baseline.signal);
  await submit();
  await form.getByText("基於 v1", { exact: true }).waitFor();
  await step("baseline", versions);

  await write("change_summary", texts.revision.summary);
  await write("signal_text", texts.revision.signal);
  await choose("input-invalid.md");
  await step("selected", file);
  await submit();
  await fieldAlert.waitFor();
  await step("invalid", fieldAlert);

  await choose("input-valid.md");
  await fieldAlert.waitFor({ state: "detached" });
  await step("replaced", file);

  // Same bytes and same signal as v1. The server must refuse this upload.
  await write("signal_text", texts.baseline.signal);
  await submit();
  const refused = form.locator('xpath=following-sibling::p[@role="alert"]');
  await refused.waitFor();
  await step("unchanged", refused);

  await choose("input-revision.md");
  await write("signal_text", texts.revision.signal);
  await step("edited", file);
  await submit();
  await form.getByText("基於 v2", { exact: true }).waitFor();
  await step("revision", versions);

  async function download(name, number) {
    const id = await versions.locator("option").filter({ hasText: new RegExp(`^\\s*v${number} `) }).getAttribute("value");
    if (await versions.inputValue() !== id) {
      const loaded = page.waitForResponse(response => response.url().includes("version_id=" + id));
      await versions.selectOption(id);
      await loaded;
    }
    await page.locator(".research-workbench p strong").filter({ hasText: new RegExp(`^v${number}$`) }).waitFor();
    await page.getByText("訊號、版次與覆核證據", { exact: true }).click();
    const [saved] = await Promise.all([
      page.waitForEvent("download"), page.getByRole("button", { name: "下載目前預覽", exact: true }).click(),
    ]);
    assert.equal(await saved.failure(), null);
    await saved.saveAs(join(out, `download-v${number}.md`));
    evidence.downloads.push({ version: id, filename: saved.suggestedFilename(), file: `download-v${number}.md` });
    await step(name, versions);
  }
  await download("previous", 1);
  await download("current", 2);
}

async function main() {
  const { values } = parseArgs({ options: Object.fromEntries(
    ["product", "out", "tool-sha", "run-id", "attempt"].map(key => [key, { type: "string" }])) });
  assert.ok(process.platform === "win32" && values.product && values.out, "Windows, --product and --out are required");
  assert.match(values["tool-sha"] ?? "", /^[0-9a-f]{40}$/);
  assert.match(values["run-id"] ?? "", /^[1-9]\d*$/);
  assert.match(values.attempt ?? "", /^[1-9]\d*$/);
  const product = resolve(values.product);
  const admin = join(product, "apps", "admin");
  const out = resolve(values.out);
  mkdirSync(out);

  const report = { schema: "UX4-F05/1", acceptance: "pending", visual_review_required: true,
    original_task: "UX4-UAT-F05-ENCODING", run_id: values["run-id"], attempt: values.attempt,
    tool_sha: values["tool-sha"], product: null, system: process.platform, windows: release(), windows_name: osVersion(),
    image: [process.env.ImageOS ?? null, process.env.ImageVersion ?? null], node: process.versions.node, npm: null,
    python: null, edge: null, playwright: null, channel: "msedge", headless: false, started: now(), ended: null,
    stage: "start", failed_at: null, error: null, commands: [], review_case: null, versions: [], requests: [], files: {} };
  const evidence = { origin: null, review_case: null, ready: null, platform: null, http: [], steps: [], downloads: [] };
  const receipt = join(out, "receipt.json");
  const env = isolatedEnv();
  const work = mkdtempSync(join(tmpdir(), "ux4-f05-"));

  // Every command keeps its complete output, exit code and environment names.
  function command(stage, argv, cwd, label = argv) {
    report.stage = stage;
    console.log("Running", stage);
    const started = now();
    const result = spawnSync(argv[0], argv.slice(1), { env, cwd, timeout: 900000, maxBuffer: 64 * 1024 * 1024 });
    const log = `log-${stage}.txt`;
    writeFileSync(join(out, log), Buffer.concat([result.stdout ?? Buffer.alloc(0), result.stderr ?? Buffer.alloc(0)]));
    report.commands.push({ stage, argv: label, exit: result.status, started, ended: now(), log, env: Object.keys(env).sort() });
    if (result.status !== 0) throw new Error(`${stage} exited ${result.status}. See ${log}`);
    return (result.stdout ?? "").toString("utf8").trim();
  }
  const npm = (stage, ...args) => command(stage, ["cmd.exe", "/d", "/c", "npm.cmd", ...args], admin, ["npm", ...args]);
  const bind = stage => JSON.parse(command(stage,
    ["python", "-I", "-X", "utf8", "-B", verifier, "bind", "--tool-sha", report.tool_sha, "--product", product], product,
    ["python", "verify.py", "bind"]));

  try {
    report.product = bind("binding").product;
    assert.ok(!FIXTURE_FILES.some(name => existsSync(join(product, name))), "Fixture files already exist");
    for (const [name, bytes] of Object.entries(inputs)) writeFileSync(join(out, name), bytes);

    // Regression first, exactly as the original task states it.
    command("node-version", ["node", "--version"], admin);
    report.npm = npm("npm-version", "--version");
    npm("install", "install", "--no-save", "--no-package-lock", "jsdom@26.1.0");
    writeFileSync(join(out, "installed.json"), readFileSync(join(admin, "node_modules", ".package-lock.json")));
    command("regression", ["node", "--test", "tests/research-revision-validation.mjs"], admin);
    npm("build", "run", "build");
    assert.ok(existsSync(join(admin, "dist", "index.html")), "The admin build is missing");

    const venv = join(work, "venv");
    const python = join(venv, "Scripts", "python.exe");
    command("venv", ["python", "-m", "venv", venv], product, ["python", "-m", "venv"]);
    report.python = command("python-version", [python, "-c", "import platform; print(platform.python_version())"], product,
      ["python", "platform.python_version()"]);
    const dependencies = JSON.parse(command("dependencies", [python, "-c",
      'import tomllib,json; print(json.dumps(tomllib.load(open("apps/api/pyproject.toml","rb"))["project"]["dependencies"]))'],
    product, ["python", "pyproject dependencies"]));
    const packages = [...dependencies, "PyYAML==6.0.3", "tzdata==2026.6", "pytest==9.2.0"];
    command("packages", [python, "-m", "pip", "--isolated", "install", "--disable-pip-version-check", ...packages], product,
      ["pip", "install", ...packages]);

    report.stage = "fixture";
    const log = openSync(join(out, "log-fixture.txt"), "wx");
    const server = spawn(python, ["-X", "utf8", "-B", "-c", FIXTURE], { cwd: product, stdio: ["pipe", log, log], env: {
      ...env, LONGHAO_ENV: "test", LONGHAO_SYNTHETIC_PROVIDERS: "true", LONGHAO_ALLOW_MISSING_MODULES: "false",
      LONGHAO_BIND_HOST: "127.0.0.1", LONGHAO_DECISION_SQLITE_PATH: ":memory:", LONGHAO_ADMIN_ROOT: join(admin, "dist"),
      F05_ACCESS_LOG: join(out, "server-access.log"),
      PYTHONPATH: [join(product, "apps", "api", "src"), product, join(product, "tests", "e2e", "ux4_uat", "windows")].join(delimiter),
    } });
    const closed = new Promise(done => { server.once("error", () => done(null)); server.once("close", done); });
    let browser;
    let exit;
    try {
      const deadline = performance.now() + 900000;
      while (!existsSync(join(product, "listener.json"))) {
        assert.ok(server.exitCode === null && performance.now() < deadline, "The fixture failed or timed out");
        await delay(500);
      }
      const origin = JSON.parse(readFileSync(join(product, "listener.json"), "utf8"));
      assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
      const reviewCase = JSON.parse(readFileSync(join(product, "records.json"), "utf8")).draft;
      Object.assign(evidence, { origin, review_case: reviewCase });
      report.review_case = reviewCase;
      report.stage = "browser";
      const require = createRequire(join(admin, "package.json"));
      report.playwright = require("playwright/package.json").version;
      browser = await require("playwright").chromium.launch({ channel: "msedge", headless: false, env,
        args: ["--no-proxy-server"] });
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1,
        locale: "zh-TW", timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: true });
      await exercise(context, origin, reviewCase, report, evidence, out);
      assert.equal(server.exitCode, null, "The fixture stopped early");
      report.versions = [1, 2].map(number => evidence.steps.at(-1).options.find(([, text]) => text.startsWith(`v${number} `))[0]);
    } catch (error) {
      const { page } = evidence;
      if (page && !page.isClosed()) {
        await page.screenshot({ path: join(out, "failure.png") }).catch(() => {});
        evidence.failure = await page.evaluate(sample).catch(() => null);
      }
      throw error;
    } finally {
      await browser?.close().catch(() => {});
      server.stdin.end();
      const stop = setTimeout(() => server.kill(), 20000);
      exit = await closed;
      clearTimeout(stop);
      report.commands.push({ stage: "fixture", argv: ["python", "serve_fixture(manual)"], exit, log: "log-fixture.txt" });
      for (const name of FIXTURE_FILES) rmSync(join(product, name), { force: true });
    }
    assert.equal(exit, 0, "The fixture did not shut down cleanly");
    bind("binding-after");
    report.stage = "closed";
  } catch (error) {
    report.failed_at = report.stage;
    report.stage = "failed";
    report.error = String(error?.message ?? error);
    console.error("Stopped at", report.failed_at + ":", report.error);
    process.exitCode = 1;
  } finally {
    delete evidence.page;
    writeFileSync(join(out, "events.json"), JSON.stringify(evidence, null, 2));
    report.requests = evidence.http.map(({ seq, method, path, status }) => [seq, method, path, status]);
    report.ended = now();
    for (const name of readdirSync(out).sort()) report.files[name] = sha256(readFileSync(join(out, name)));
    writeFileSync(receipt, JSON.stringify(report, null, 2));
    console.log("Independent receipt SHA-256", sha256(readFileSync(receipt)));
    rmSync(work, { recursive: true, force: true, maxRetries: 3 });
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  main().catch(error => {
    console.error("Capture unavailable:", error.message);
    process.exitCode = 1;
  });
}
