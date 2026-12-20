// PR #118 only. The fixture is shared with a listener-free TestClient probe.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release, tmpdir } from "node:os";
import { join, relative, resolve, sep } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";

const root = resolve(import.meta.dirname, "../..");
const verifier = join(import.meta.dirname, "verify.py");
const sha256 = bytes => createHash("sha256").update(bytes).digest("hex");
const now = () => new Date().toISOString();

export const fixture = String.raw`
import json, os, sys
from pathlib import Path
sys.path[:0] = [str(Path.cwd() / "apps/api/src"), str(Path.cwd())]
os.environ.update(LONGHAO_ENV="test", LONGHAO_SYNTHETIC_PROVIDERS="true",
                  LONGHAO_ALLOW_MISSING_MODULES="false", LONGHAO_DECISION_SQLITE_PATH=":memory:")
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.synthetic_seed import seed_configuration, onboard_customer
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_subscriptions import SubscriptionSeeder, prepare_catalog

authority = CompanyAuthorityFixture()
runtime = PlatformRuntime.bootstrap(company_approvals=authority)
if ROOT != Path.cwd() or runtime.config.environment != "test" or not runtime.config.synthetic_providers:
    raise RuntimeError("isolated synthetic product required")
app = create_app(runtime)
with TestClient(app) as client:
    demo = SubscriptionSeeder(client, existing_world(runtime))
    config = seed_configuration(demo)
    active = onboard_customer(demo, config, "member-a", "合成會員甲", "+886900008601")
    onboard_customer(demo, config, "member-b", "合成會員乙", "+886900008602", stop_after="signed")
    prepare_catalog((demo, authority, config, active))
    contract = active["contract_id"]
`;

const listener = String.raw`
if sys.platform != "win32":
    raise RuntimeError("Windows only")
import socket, threading, time, uvicorn
with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    sock.bind(("127.0.0.1", 0))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    def monitor():
        while not server.started and not server.should_exit:
            time.sleep(0.05)
        if server.started:
            print(json.dumps(dict(origin=f"http://127.0.0.1:{sock.getsockname()[1]}", contract=contract,
                                  python=sys.version.split()[0])), flush=True)
            os.read(0, 1)
            server.should_exit = True
    threading.Thread(target=monitor, daemon=True).start()
    server.run(sockets=[sock])
`;

// Read-only instrumentation. Record trusted input and focus changes in DOM order.
// Keep page-relative timestamps separate from Node's monotonic sample times.
function observe() {
  const kind = el => el === document.body ? "body" : el?.matches(".lookup input") ? "lookup" :
    el?.matches(".lookup button") ? "open" : el?.matches("fieldset input:not([type=checkbox])") ?
      "preceding" : el?.matches("fieldset button[type=submit]") ? "submit" : "other";
  const trace = [];
  for (const type of ["focusin", "focusout", "keydown", "input", "submit"]) {
    document.addEventListener(type, event => {
      if (!event.isTrusted) return;
      const target = type === "submit" ? document.activeElement : event.target;
      const key = event.key === "a" && event.ctrlKey ? "select-all" : event.key;
      if (type === "keydown" && !["select-all", "Enter", "Tab", "Backspace"].includes(key)) return;
      trace.push([performance.now(), type === "keydown" ? key : type, kind(target)]);
    }, true);
  }
  window.f10Sample = field => {
    const input = document.querySelector(field === "lookup" ? ".lookup input" : "fieldset input");
    const hint = document.querySelector(".screen [role=alert]");
    const focus = document.activeElement;
    function rect(el) {
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const center = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
      return { box: [r.x, r.y, r.width, r.height],
        visible: el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && el.contains(center) };
    }
    return {
      trace: trace.splice(0), hash: location.hash, viewport: [innerWidth, innerHeight],
      foreground: document.visibilityState === "visible" && document.hasFocus(),
      actor: document.querySelector(".identity select").value,
      field: kind(input), value: input.value, disabled: input.matches(":disabled"), fieldRect: rect(input),
      focus: kind(focus), focusRect: rect(focus), scroll: [scrollX, scrollY],
      hint: hint?.textContent ?? null, hintRect: rect(hint), hintId: hint?.id ?? null,
      described: input.getAttribute("aria-describedby"), invalid: input.getAttribute("aria-invalid"),
      handoff: document.querySelector("fieldset section p")?.textContent ?? null,
    };
  };
}

const applications = "/api/v1/subscriptions/applications";
const selection = "/api/v1/member/portfolio-matching/selection";
const unknown = "12345678-1234-4234-8234-123456789abc";

async function exercise(context, data, save, image) {
  const { origin, contract, name } = data;
  const page = await context.newPage();
  const identities = await context.request.get(origin + "/internal/platform/dev-identities", { maxRedirects: 0 });
  const actors = new Map((await identities.json()).items.map(i => [i.authorization, i.key]));
  const actor = request => actors.get(request.headers().authorization);
  let gate;
  let unexpected = false;
  let posts = 0;
  page.on("pageerror", () => { unexpected = true; });
  await context.routeWebSocket("**/*", socket => socket.close());
  await context.route("**/*", async route => {
    try {
      const req = route.request();
      const url = new URL(req.url());
      assert.ok(url.origin === origin && !url.username && !url.password && !req.redirectedFrom());
      assert.ok(["GET", "POST"].includes(req.method()));
      if (req.method() === "POST") {
        posts++;
        const current = gate;
        assert.ok(current && !current.seen && actor(req) === "member-a");
        if (req.url() === origin + applications) {
          current.seen = true;
          current.arrived.resolve(req);
          await current.release.promise;
        } else {
          assert.ok(req.url() === origin + selection && posts === 1);
        }
      }
      const response = await route.fetch({ maxRedirects: 0, maxRetries: 0 });
      assert.ok(response.status() < 300 || response.status() >= 400);
      await route.fulfill({ response });
    } catch {
      unexpected = true;
      await route.abort().catch(() => {});
    }
  });

  const health = await page.goto(origin + "/health/ready");
  const { status, environment, provider_mode, loaded_modules } = await health.json();
  data.ready = { status, environment, provider_mode, loaded_modules };
  assert.deepEqual(data.ready, { status: "ready", environment: "test", provider_mode: "synthetic", loaded_modules: 14 });
  const hints = await page.evaluate(() => navigator.userAgentData.getHighEntropyValues(["fullVersionList"]));
  data.edge = hints.fullVersionList.find(entry => entry.brand === "Microsoft Edge")?.version;
  data.platform = hints.platform;
  assert.equal(data.platform, "Windows");
  assert.match(data.edge, /^\d+\.\d+\.\d+\.\d+$/);
  await page.goto(origin + "/admin/?as=member-a#/applications");
  const plan = page.getByRole("button", { name: "選擇模型訊號訂閱", exact: true });
  await plan.waitFor();
  await page.evaluate(observe);
  const lookup = page.locator(".lookup input");
  const field = page.locator(".screen fieldset input").first();
  const alert = page.locator(".screen [role=alert]");
  const keyboard = page.keyboard;

  function record(event, values) {
    data.events.push({ event, ms: performance.now(), utc: now(), ...values });
    save();
  }
  async function shot(event, which = "preceding") {
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done()))));
    const sample = await page.evaluate(key => window.f10Sample(key), which);
    record(event, sample);
    await image(page, event);
  }
  async function edit(value) {
    await keyboard.press("Control+a");
    await keyboard.press("Backspace");
    await keyboard.type(value);
    await alert.waitFor({ state: "detached" });
  }
  await lookup.click();
  await keyboard.type("   ");
  for (const step of ["empty-1", "empty-2"]) {
    await keyboard.press("Tab");
    await keyboard.press("Enter");
    await alert.waitFor();
    await shot(step, "lookup");
  }
  await edit("");
  await plan.click();
  const models = page.locator(".screen fieldset input[type=checkbox]:enabled");
  await models.nth(0).check();
  await models.nth(1).check();
  await page.getByText(/每月合計 2400.00 TWD/).waitFor();
  await field.click();
  await keyboard.type("bad-contract");
  await shot("bad");

  // Pause the unmodified application POST at dispatch. The external move must
  // occur after the fieldset locks and before the backend can answer.
  async function submit(step) {
    gate = { arrived: Promise.withResolvers(), release: Promise.withResolvers(), seen: false };
    const choice = step === "bad" ? page.waitForResponse(r => r.url() === origin + selection) : null;
    const response = page.waitForResponse(r => r.url() === origin + applications && r.request().method() === "POST");
    const timeout = setTimeout(() => gate.arrived.reject(new Error("missing POST")), 30000);
    try {
      await keyboard.press("Enter");
      if (choice) {
        const result = await choice;
        const request = result.request();
        record("selection", { status: result.status(), actor: actor(request), path: selection,
          body: request.postDataJSON(), ifMatch: request.headers()["if-match"], handoff: (await result.json()).handoff_id });
      }
      const request = await gate.arrived.promise;
      await page.locator(".screen fieldset:disabled").waitFor();
      await page.getByText("模型選擇已確認 · " + request.postDataJSON().handoff_id, { exact: true }).waitFor();
      const busy = await page.evaluate(() => window.f10Sample("preceding"));
      record(step + "-request", { busy, path: applications, actor: actor(request), body: request.postDataJSON(),
        keyHash: sha256(request.headers()["idempotency-key"]) });
      if (step === "move") {
        await lookup.click();
        await shot("moved");
      }
      gate.release.resolve();
      const result = await response;
      const received = performance.now();
      const body = await result.json();
      const evidence = result.status() === 422 ? { loc: body.detail[0].loc } :
        result.status() === 404 ? { code: body.code, detail: body.detail, correlation: body.correlation_id } :
        { id: body.application_id, state: body.state, preceding: body.preceding_contract_id,
          handoff: body.handoff_id, total: body.fixed_total, plan: body.plan_id };
      record(step + "-response", { ms: received, status: result.status(), ...evidence });
      if (step !== "retry") {
        await alert.waitFor();
        await page.locator(".screen fieldset:enabled").waitFor();
        await shot({ bad: "invalid", move: "protected", unknown: "problem" }[step]);
      }
      return body.application_id;
    } finally {
      clearTimeout(timeout);
      gate.release.resolve();
      gate = null;
    }
  }

  await submit("bad");
  // Deliberately no focus(), fill(), click or scroll here. Use the restored focus.
  await edit("still-invalid");
  await shot("edited");
  await submit("move");
  await field.click();
  await edit(" " + unknown + " ");
  await shot("unknown");
  await submit("unknown");
  await field.click();
  await edit(name === "upgrade" ? " " + contract + " " : "   ");
  await shot("corrected");
  const id = await submit("retry");
  await page.waitForURL(origin + "/admin/?as=member-a#/applications/" + id);
  const progress = page.locator('[aria-labelledby="subscription-progress"]');
  await progress.getByText("草稿", { exact: true }).waitFor();
  await progress.scrollIntoViewIfNeeded();
  record("draft", await progress.evaluate(el => ({
    hash: location.hash, actor: document.querySelector(".identity select").value,
    draft: el.textContent.includes("草稿"), price: el.textContent.includes("2400.00 TWD"),
    preceding: el.querySelector('a[href^="#/contracts/"]')?.textContent ?? null,
    foreground: document.hasFocus() && document.visibilityState === "visible", viewport: [innerWidth, innerHeight],
  })));
  await image(page, "draft");

  // Exercise the real UI-04 GET. An anonymous request during identity loading is
  // not a role result. Keep unrelated employee AcceptanceScreen alerts separate.
  const roles = name === "desk" ? ["member-a", "sales", "member-b", "contract-operator"] : ["member-a"];
  for (const role of roles) {
    const path = applications + "/" + id;
    const pending = page.waitForResponse(r => r.url() === origin + path && r.request().method() === "GET"
      && actor(r.request()) === role);
    if (role === "member-a") await page.reload();
    else await page.goto(origin + "/admin/?as=" + role + "#/applications/" + id);
    const res = await pending;
    const body = await res.json();
    if (res.status() === 200) await progress.getByText("草稿", { exact: true }).waitFor();
    else await page.getByText(new RegExp(body.code)).first().waitFor();
    record(role, { actor: actor(res.request()), path, status: res.status(),
      id: body.application_id ?? null, state: body.state ?? null, code: body.code ?? null,
      ...await page.evaluate(() => ({ selected: document.querySelector(".identity select").value,
        foreground: document.hasFocus() && document.visibilityState === "visible", viewport: [innerWidth, innerHeight] })) });
    await image(page, role);
  }
  assert.ok(!unexpected && posts === 5);
}

function isolatedEnv() {
  const keep = new Set(["PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PROGRAMFILES",
    "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
    "HOMEDRIVE", "HOMEPATH", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"]);
  return { ...Object.fromEntries(Object.entries(process.env).filter(([key]) => keep.has(key.toUpperCase()))),
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD: "1", GIT_TERMINAL_PROMPT: "0" };
}

async function runCase(name, browser, python, options, report, write) {
  const child = spawn(python, ["-I", "-X", "utf8", "-B", "-c", fixture + listener],
    { ...options, stdio: ["pipe", "pipe", "ignore"] });
  const closed = new Promise(resolve => {
    child.once("error", () => resolve(null));
    child.once("close", resolve);
  });
  const lines = createInterface({ input: child.stdout });
  const timer = setTimeout(() => child.kill(), 480000);
  let context;
  try {
    const first = await lines[Symbol.asyncIterator]().next();
    clearTimeout(timer);
    assert.ok(!first.done);
    const seed = JSON.parse(first.value);
    assert.match(seed.origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
    const data = { ...seed, run: report.run, product: report.product.merge, name, events: [], state: "running" };
    const save = () => write(name + ".json", JSON.stringify(data, null, 2));
    save();
    context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1,
      locale: "zh-TW", serviceWorkers: "block", acceptDownloads: false });
    await exercise(context, data, save, async (page, event) => {
      assert.equal(new URL(page.url()).origin, seed.origin);
      write(name + "-" + event + ".png", await page.screenshot({ fullPage: false }));
    });
    assert.equal(child.exitCode, null);
    data.state = "captured";
    save();
  } finally {
    clearTimeout(timer);
    child.stdin.end();
    const stop = setTimeout(() => child.kill(), 20000);
    report.exits[name] = await closed;
    clearTimeout(stop);
    await context?.close();
  }
  assert.equal(report.exits[name], 0);
}

async function main() {
  const { values } = parseArgs({ options: {
    "authorized-desktop": { type: "boolean" }, "tool-sha": { type: "string" }, out: { type: "string" },
  } });
  if (process.platform !== "win32" || !values["authorized-desktop"] || !values.out ||
      !/^[0-9a-f]{40}$/.test(values["tool-sha"]) || Object.keys(process.env).some(k => /^LONGHAO_/i.test(k))) {
    throw new Error("Requires an authorized Windows desktop, clean environment, trusted tool SHA and fresh output");
  }
  const output = resolve(values.out);
  const parent = realpathSync(resolve(output, ".."));
  assert.ok(relative(root, parent).startsWith(".." + sep) || relative(root, parent) === ".."
    || /^[A-Z]:/i.test(relative(root, parent)), "output must be outside the checkout");
  mkdirSync(output);
  const report = { schema: "UX4-F10/1", source: "windows-edge", acceptance: "pending", visualReviewRequired: true,
    run: randomUUID(), started: now(), stage: "binding", tool: values["tool-sha"], system: process.platform,
    windows: release(), node: process.versions.node, headless: false, channel: "msedge", exits: {}, files: {} };
  const receipt = join(output, "receipt.json");
  const save = () => writeFileSync(receipt, JSON.stringify(report, null, 2));
  function write(name, bytes) {
    writeFileSync(join(output, name), bytes);
    report.files[name] = sha256(bytes);
  }
  const env = isolatedEnv();
  const work = mkdtempSync(join(tmpdir(), "ux4-f10-"));
  const cwd = join(work, "product");
  const py = ["-3.12", "-I", "-X", "utf8", "-B"];
  function command(stage, program, args, directory = cwd) {
    report.stage = stage;
    save();
    const result = spawnSync(program, args, { env, cwd: directory, encoding: "utf8", timeout: 600000,
      maxBuffer: 8 * 1024 * 1024, stdio: ["ignore", "pipe", "ignore"] });
    report.exits[stage] = result.status;
    assert.equal(result.status, 0);
    return result.stdout.trim();
  }
  try {
    const binding = JSON.parse(command("binding", "py", [...py, verifier, "bind", "--tool-sha", report.tool,
      "--export", cwd], root));
    report.product = binding.product;
    report.blobs = binding.blobs;
    const [major, minor] = process.versions.node.split(".").map(Number);
    assert.ok(major > 22 || major === 22 && minor >= 12);
    const npm = (stage, args) => command(stage, "cmd.exe", ["/d", "/c", "npm.cmd", ...args]);
    report.npm = npm("npm", ["--version"]);
    const venv = join(work, "venv");
    const python = join(venv, "Scripts", "python.exe");
    command("venv", "py", [...py, "-m", "venv", venv]);
    const deps = JSON.parse(command("dependencies", python, ["-I", "-c",
      'import tomllib,json; print(json.dumps(tomllib.load(open("apps/api/pyproject.toml","rb"))["project"]["dependencies"]))']));
    command("packages", python, ["-I", "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
      ...deps, "PyYAML==6.0.3", "tzdata==2026.6", "pytest==9.2.0"]);
    npm("admin", ["install", "--prefix", "apps/admin", "--ignore-scripts", "--no-package-lock", "--no-audit", "--no-fund"]);
    npm("build", ["run", "build", "--prefix", "apps/admin"]);
    const require = createRequire(join(cwd, "apps/admin/package.json"));
    report.playwright = require("playwright/package.json").version;
    report.stage = "edge";
    save();
    const browser = await require("playwright").chromium.launch({
      channel: "msedge", headless: false, env, args: ["--no-proxy-server"],
    });
    try {
      for (const name of ["blank", "upgrade", "desk"]) {
        report.stage = name;
        save();
        await runCase(name, browser, python, { env, cwd }, report, write);
      }
    } finally {
      await browser.close();
    }
    report.stage = "closed";
    report.ended = now();
    save();
    const checked = spawnSync("py", [...py, verifier, "check", output, "--tool-sha", report.tool,
      "--sha256", sha256(readFileSync(receipt))], { env, cwd: root, timeout: 120000, stdio: "inherit" });
    if (checked.status !== 0) {
      report.stage = "verification";
      throw new Error("verification failed");
    }
  } catch {
    report.failedAt = report.stage;
    report.stage = "failed";
    report.ended = now();
    save();
    console.error("Stopped at", report.failedAt, "Keep the partial evidence. Acceptance pending.");
    process.exitCode = 1;
  } finally {
    console.log("Tool SHA", report.tool);
    console.log("Independent receipt SHA-256", sha256(readFileSync(receipt)));
    rmSync(work, { recursive: true, force: true, maxRetries: 3 });
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === resolve(process.argv[1])) {
  main().catch(() => {
    console.error("Capture unavailable. Check Windows authorization, clean environment, tool SHA and output path.");
    process.exitCode = 1;
  });
}
