// UX5-FOUNDATION browser acceptance: real ASGI server, synthetic data, keyboard, visible Chrome or Edge.
// Consolidates focus.mjs, measure.mjs, nav.mjs and assignment.mjs of the DEV-4 trial. See README.md.
import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { createWriteStream } from "node:fs";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { release, tmpdir, version as osVersion } from "node:os";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { parseArgs } from "node:util";

const { values: options } = parseArgs({ options: {
  channel: { type: "string" }, target: { type: "string" }, out: { type: "string" },
  python: { type: "string", default: "python" }, "tool-sha": { type: "string" },
  "run-id": { type: "string" }, attempt: { type: "string" },
} });
const BRANDS = { chrome: "Google Chrome", msedge: "Microsoft Edge" };
if (!BRANDS[options.channel]) throw new Error("--channel must be chrome or msedge");
for (const name of ["target", "out", "tool-sha", "run-id", "attempt"]) if (!options[name]) throw new Error("missing --" + name);

const WIDTHS = [1280];
const HEIGHT = 900;
const WORKERS = 3;
const RING = "2px solid rgb(20, 93, 171) offset 2px";
const LANDING = "SECTION[責任指派]";
const target = path.resolve(options.target);
const admin = path.join(target, "apps", "admin");
const out = path.resolve(options.out);
const scratch = await mkdtemp(path.join(tmpdir(), "ux5-foundation-"));
// The browser may only reach the loopback server, including its own update traffic.
const LAUNCH = {
  channel: options.channel, headless: false,
  args: ["--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"],
};

// Every item comes from the real module commands, through the target's own backend test helpers.
const SCENARIO_SERVER = `
import os, sys
from datetime import timedelta
os.environ["LONGHAO_DECISION_SQLITE_PATH"] = ":memory:"
port, scenario, repo = int(sys.argv[1]), sys.argv[2], sys.argv[3]
sys.path[:0] = [os.path.join(repo, "apps", "api", "src"), repo]
import pytest, uvicorn
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, publish_research
from longhao_platform.synthetic_world import existing_world
from modules.service_cases.fulfillment import INVESTMENT, QualifiedHandler
from qa import test_ux_v5_workbench_assignment as qa
from qa.test_ux_v4_people import frozen_report, signing_ready
from qa.test_ux_v4_research import CandidateReady, CandidateSeeder


class Auth(qa.DualRole):
    """The two dual-role staff of the backend test, also listed in the identity picker."""
    @staticmethod
    def personas():
        rows = qa.SyntheticAuthenticator.personas()
        for key, base, label in (("qa-service-lead", "service-supervisor", "合成客服主管兼客服"),
                                 ("qa-research-lead", "analyst", "合成研究主管兼分析師")):
            row = next(r for r in rows if r["key"] == base)
            roles = sorted(Auth._principals["Bearer " + key].roles)
            rows.append({**row, "key": key, "label": label, "roles": roles, "authorization": "Bearer " + key})
        return rows


runtime = PlatformRuntime.bootstrap(authenticator=Auth())
app = create_app(runtime)
with TestClient(app) as client:
    s = Seeder(client, existing_world(runtime))
    if scenario == "general":
        qa.open_case(s, "billing")
    elif scenario == "many":
        for n in range(10):
            s.call("member-a", "POST", "/service-cases", {
                "intake_channel": "web", "category": "billing", "subject": f"合成長清單案件 {n + 1}",
                "description": "合成客服資料", "priority": "normal"})
    elif scenario == "complaint":
        qa.hand_off(s, qa.open_case(s, "complaint"), "compliance")
    elif scenario == "investment":
        # As in test_investment_take_over_follows_the_original_list: the supervisor is qualified,
        # so the module itself offers take-over and transfer side by side.
        qa.hand_off(s, qa.open_case(s, "research_question"), "analyst")
        s.service("M13", "service_qualifications").register(s.world.tenant_id, QualifiedHandler(
            s.actor("service-supervisor"), "合成主管兼具投資資格", INVESTMENT, "synthetic-take-over",
            s.now + timedelta(days=1)))
    elif scenario == "pool":
        qa.pool._get_wrapped_function()(s)
    elif scenario == "signing":
        _version, content, _etag = frozen_report(s)
        signing_ready(s, content["credential_id"])
    elif scenario == "review":
        with pytest.raises(CandidateReady):
            publish_research(CandidateSeeder(client, s.world), instrument="2330")
    else:
        raise SystemExit("unknown scenario")
uvicorn.run(app, host="127.0.0.1", port=port, log_config=None)
`;
const scenarioServer = path.join(scratch, "scenario_server.py");
await writeFile(scenarioServer, SCENARIO_SERVER, "utf8");

const sha256 = data => createHash("sha256").update(data).digest("hex");
const git = (...args) => execFileSync("git", ["-C", target, ...args], { encoding: "utf8" }).trim();
const oneLine = text => text.replace(/\s+/g, " ").trim();

const serverEnv = {
  ...process.env, LONGHAO_ENV: "test", LONGHAO_BIND_HOST: "127.0.0.1", LONGHAO_SYNTHETIC_PROVIDERS: "true",
  LONGHAO_ADMIN_ROOT: path.join(admin, "dist"), PYTHONUTF8: "1", PYTHONDONTWRITEBYTECODE: "1",
  PYTHONPATH: [path.join(target, "apps", "api", "src"), target].join(path.delimiter),
};
let nextPort = 18300;
async function startServer(name, script, ...args) {
  const port = nextPort++;
  const origin = `http://127.0.0.1:${port}`;
  const log = createWriteStream(path.join(out, "logs", name + ".log"));
  const child = spawn(options.python, [script, String(port), ...args], { cwd: target, windowsHide: true, env: serverEnv });
  child.stdout.pipe(log, { end: false });
  child.stderr.pipe(log, { end: false });
  let failure = null;
  child.on("error", error => { failure = error; });
  const stop = async () => {
    if (child.exitCode === null && !failure) {
      const exited = new Promise(resolve => child.once("exit", resolve));
      child.kill();
      await exited;
    }
    log.end();
  };
  const deadline = Date.now() + 120_000;
  while (!(await fetch(origin + "/health/ready").then(response => response.ok, () => false))) {
    if (failure || child.exitCode !== null || Date.now() > deadline) {
      await stop();
      throw new Error(`synthetic server ${name} unavailable: ${failure ?? "see logs"}`);
    }
    await delay(250);
  }
  const people = (await (await fetch(origin + "/internal/platform/dev-identities")).json()).items;
  return { origin, stop, people, identity: key => {
    const found = people.find(row => row.key === key);
    if (!found) throw new Error("identity not offered: " + key);
    return found;
  } };
}

/** One case at one width. A case passes only when it reaches its end and every check passed. */
class Case {
  constructor(browser, id, width) {
    this.browser = browser;
    this.width = width;
    this.key = `${width}-${id}`;
    this.row = { id, width, status: "fail", checks: [], screenshots: [], observations: {} };
    this.errors = [];
  }
  check(name, pass, actual = null) { this.row.checks.push({ name, pass: Boolean(pass), actual }); }
  equal(name, actual, expected) {
    this.check(name, JSON.stringify(actual) === JSON.stringify(expected), { actual, expected });
  }
  async open(url, scale = 1) {
    this.page = await this.browser.newPage({ locale: "zh-TW", viewport: { width: this.width, height: HEIGHT }, deviceScaleFactor: scale });
    this.page.setDefaultTimeout(15_000);
    this.page.on("pageerror", error => this.errors.push(String(error)));
    if (url) await this.page.goto(url);
    return this.page;
  }
  async keep(name, kind, png) {
    const file = `${this.key}-${name}.png`;
    await writeFile(path.join(out, file), png);
    this.row.screenshots.push({ name, kind, file, sha256: sha256(png) });
  }
  async shot(name) { await this.keep(name, "viewport", await this.page.screenshot({ scale: "css" })); }
  async overflow(name, within) {
    const found = await this.page.evaluate(selector => ({
      page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      cut: selector ? [...document.querySelectorAll(`${selector}, ${selector} *`)].filter(element =>
        element.getBoundingClientRect().right > element.closest(".panel").getBoundingClientRect().right + 0.5)
        .map(element => element.tagName) : [],
    }), within);
    this.check("no-overflow:" + name, found.page === 0 && !found.cut.length, found);
  }
  focus() {
    return this.page.evaluate(() => {
      const element = document.activeElement;
      const label = element.getAttribute("aria-label");
      return element.tagName + (label ? `[${label}]` : "");
    });
  }
  /** Reach the control the way a keyboard user does. Never falls back to a scripted focus. */
  async tabTo(locator) {
    for (let press = 0; press < 90; press++) {
      await this.page.keyboard.press("Tab");
      if (await locator.evaluate(element => element === document.activeElement)) return;
    }
    throw new Error("not reachable by Tab: " + locator);
  }
  /** Tab to a control, then measure its size and the painted ring on all four sides. */
  async control(slug, locator) {
    await this.tabTo(locator);
    const style = await locator.evaluate(element => {
      const computed = getComputedStyle(element);
      const box = element.getBoundingClientRect();
      const seen = { height: +box.height.toFixed(2), radius: computed.borderRadius, inView: box.top >= 0 && box.bottom <= innerHeight,
        ring: `${computed.outlineWidth} ${computed.outlineStyle} ${computed.outlineColor} offset ${computed.outlineOffset}` };
      // Only so the screenshot can include the ring. The view position was already recorded.
      if (Math.min(box.top, innerHeight - box.bottom) < 12) scrollBy(0, box.top < 12 ? -40 : 40);
      return seen;
    });
    const painted = await paintedRing(this, locator, "ring-" + slug);
    this.check("control:" + slug, style.height === 36 && style.radius === "6px" && style.inView && style.ring === RING
      && painted.every(side => side >= 98), { ...style, paintedPercent: painted });
  }
  /** Put the original defect back for one moment: the measurement must notice the covered side. */
  async detectorCheck(slug, first, second) {
    await second.evaluate(element => element.style.setProperty("margin-left", "0", "important"));
    const painted = await paintedRing(this, first, "covered-" + slug);
    await second.evaluate(element => element.style.removeProperty("margin-left"));
    this.check("detector:" + slug, painted[1] < 98, { paintedPercent: painted });
  }
}

let decoder;
/** Percentage of the 2px ring that is really painted: left, right, top, bottom. Needs device scale 2. */
async function paintedRing(test, locator, name) {
  const box = await locator.boundingBox();
  const margin = 7;
  const clip = { x: Math.floor(box.x - margin), y: Math.floor(box.y - margin),
    width: Math.ceil(box.width + 2 * margin + 1), height: Math.ceil(box.height + 2 * margin + 1) };
  if (clip.x < 0 || clip.y < 0 || clip.x + clip.width > test.width || clip.y + clip.height > HEIGHT) {
    throw new Error(`${name} is outside the viewport: ${JSON.stringify(clip)}`);
  }
  const png = await test.page.screenshot({ clip });
  await test.keep(name, "clip", png);
  return decoder.evaluate(async ({ data, left, top, width, height }) => {
    const image = new Image();
    image.src = "data:image/png;base64," + data;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = image.width;
    canvas.height = image.height;
    const context = canvas.getContext("2d");
    context.drawImage(image, 0, 0);
    const blue = (x, y) => {
      const [r, g, b] = context.getImageData(Math.round(x * 2), Math.round(y * 2), 1, 1).data;
      return Math.abs(r - 20) < 30 && Math.abs(g - 93) < 30 && Math.abs(b - 171) < 30;
    };
    const side = (length, at) => {
      let hits = 0, points = 0;
      for (let along = 5; along < length - 5; along++) {
        points++;
        if ([2.5, 3, 3.5].some(away => blue(...at(along, away)))) hits++;
      }
      return Math.round(100 * hits / points);
    };
    return [side(height, (t, o) => [left - o, top + t]), side(height, (t, o) => [left + width + o, top + t]),
      side(width, (t, o) => [left + t, top - o]), side(width, (t, o) => [left + t, top + height + o])];
  }, { data: png.toString("base64"), left: box.x - clip.x, top: box.y - clip.y, width: box.width, height: box.height });
}

// S00.1 take-over and transfer. mode: ok | race | lost-applied | lost-unsent
async function assignment(test, { scenario, as, action, mode = "ok", rival, winner }) {
  const server = await startServer(test.key, scenarioServer, scenario, target);
  try {
    const page = await test.open(null, 2);
    const posts = [];
    let fault = mode;
    await page.route(/\/(assignment|actions|claim)$/, async route => {
      const request = route.request();
      if (request.method() !== "POST") return route.continue();
      posts.push({ key: request.headers()["idempotency-key"], version: request.headers()["if-match"], body: request.postData() });
      if (fault === "lost-applied") {
        fault = "";
        await route.fetch();
        return route.fulfill({ status: 504, body: "" });
      }
      if (fault === "lost-unsent") {
        fault = "";
        return route.abort("connectionreset");
      }
      return route.continue();
    });
    await page.goto(`${server.origin}/admin/?as=${as}#/work`);
    const panel = page.getByRole("region", { name: "責任指派" });
    await panel.waitFor();
    await panel.getByText("正在核對原件").waitFor({ state: "detached" });
    test.row.observations.panel = oneLine(await panel.innerText());
    await test.overflow("panel", '[aria-label="責任指派"]');
    await test.shot("panel");

    const start = panel.getByRole("button", { name: action, exact: true });
    if (scenario === "investment") {
      const transfer = panel.getByRole("button", { name: "轉派", exact: true });
      await test.control("take-over-beside-transfer", start);
      await test.detectorCheck("take-over-beside-transfer", start, transfer);
      await test.control("transfer-beside-take-over", transfer);
      await test.shot("pair");
      await page.evaluate(() => document.activeElement.blur());
    }
    await test.control("start", start);
    await page.keyboard.press("Enter");
    const form = panel.getByRole("form", { name: "確認" + action });
    await form.waitFor();
    test.check("form-heading-has-focus", await form.getByRole("heading").evaluate(element => element === document.activeElement));
    const summary = oneLine(await form.innerText());
    test.check("form-lists-holder-open-work-next-step",
      ["目前承辦人", "未完項目", "下一步"].every(text => summary.includes(text)), summary);
    await test.overflow("form", '[aria-label="責任指派"]');
    await test.control("cancel", form.getByRole("button", { name: "取消" }));
    await page.keyboard.press("Enter");
    await form.waitFor({ state: "detached" });
    test.equal("focus-after-cancel", await test.focus(), LANDING);
    test.equal("nothing-sent-before-confirm", posts.length, 0);

    await test.tabTo(start);
    await page.keyboard.press("Enter");
    await form.waitFor();
    let expectedHolder = server.identity(as).actor_id;
    if (action === "轉派") {
      const choice = form.getByLabel("轉派對象");
      await test.control("transfer-target", choice);
      await page.keyboard.press("ArrowDown");
      test.row.observations.targetChosenByKeyboard = Boolean(await choice.inputValue());
      if (!test.row.observations.targetChosenByKeyboard) await choice.selectOption({ index: 1 });
      expectedHolder = await choice.inputValue();
    }
    const reason = form.getByLabel(action + "理由");
    if (await reason.count()) {
      await test.control("reason", reason);
      await page.keyboard.type("合成瀏覽器驗收改派");
    }
    const evidence = form.getByLabel("證據 ID");
    if (await evidence.count()) {
      const create = form.getByRole("button", { name: "建立合成證據" });
      await test.control("evidence-id", evidence);
      await test.detectorCheck("evidence-id", evidence, create);
      await test.shot("evidence-id");
      await test.control("create-evidence", create);
      await page.keyboard.press("Enter");
      await page.waitForFunction(() => document.querySelector('input[name="evidence"]')?.value);
    }
    const due = form.getByLabel(/首次聯絡期限/);
    if (await due.count()) {
      await test.control("due", due);
      await due.fill("2027-01-20T10:30");
    }
    if (mode === "race") expectedHolder = await rivalWins(server, scenario, rival, winner);
    await test.control("confirm", form.getByRole("button", { name: "確認" + action }));
    await test.shot("form");
    await page.keyboard.press("Enter");

    const notice = page.locator("[data-assignment]:not([data-assignment=sending])");
    await notice.waitFor();
    if (mode.startsWith("lost")) {
      test.equal("result-is-unknown", await notice.getAttribute("data-assignment"), "unknown");
      test.equal("no-second-command-while-unknown", await start.count(), 0);
      await test.overflow("unknown", '[aria-label="責任指派"]');
      await test.shot("unknown");
      const query = notice.getByRole("button", { name: "查詢原筆" });
      await test.control("query", query);
      await page.keyboard.press("Enter");
      if (mode === "lost-unsent") {
        const resend = notice.getByRole("button", { name: "以原請求重送" });
        await resend.waitFor();
        test.equal("query-does-not-resend", posts.length, 1);
        await test.control("query-beside-resend", query);
        await test.detectorCheck("query-beside-resend", query, resend);
        await test.shot("pair");
        await test.control("resend-beside-query", resend);
        await page.keyboard.press("Enter");
      }
      await page.locator('[data-assignment="done"]').waitFor();
      await delay(200);
      test.equal(mode === "lost-unsent" ? "focus-after-resend" : "focus-after-query", await test.focus(), LANDING);
    }
    await delay(600);
    const result = oneLine(await notice.innerText());
    test.equal("result", await notice.getAttribute("data-assignment"), mode === "race" ? "conflict" : "done");
    test.equal("focus-after-result", await test.focus(), LANDING);
    if (mode === "race") test.check("conflict-names-current-holder", result.includes(expectedHolder), result);
    // One command, or the same command twice when the user resent it.
    test.check("commands", posts.length === (mode === "lost-unsent" ? 2 : 1)
      && new Set(posts.map(post => JSON.stringify(post))).size === 1, posts.length);
    const card = page.locator(".work-item").first();
    test.equal("list-shows-holder", await card.locator("dl div", { hasText: "負責人" }).locator("dd").innerText(), expectedHolder);
    if (scenario === "complaint") {
      test.check("taken-by-other-is-stated", (await page.locator(".work-context").textContent()).includes("被他人接手"));
      test.equal("taken-by-other-action", await page.locator(".work-actions button").allInnerTexts(), ["查看權責狀態"]);
    }
    await test.overflow("result", '[aria-label="責任指派"]');
    await test.shot("result");

    await test.control("dismiss", notice.getByRole("button", { name: "知道了" }));
    await page.keyboard.press("Enter");
    await notice.waitFor({ state: "detached" });
    await delay(200);
    test.equal("focus-after-dismiss", await test.focus(), LANDING);
    await test.shot("dismissed");
    await page.keyboard.press("Tab");
    test.check("next-tab-stays-in-workbench",
      await page.evaluate(() => Boolean(document.activeElement.closest(".workbench"))), await test.focus());
  } finally {
    await server.stop();
  }
}

/** Someone else completes the same work first, through the module's own command. */
async function rivalWins(server, scenario, rival, winner) {
  const call = async (url, init = {}) => {
    const response = await fetch(server.origin + "/api/v1" + url, { ...init, headers: {
      Authorization: server.identity(rival).authorization, "Content-Type": "application/json", ...init.headers } });
    if (!response.ok) throw new Error(`rival ${response.status} ${await response.text()}`);
    return response.json();
  };
  const holder = server.identity(winner).actor_id;
  const objectId = (await call("/work-items")).items[0].work_item_id;
  const pool = scenario === "pool" && (await call("/ownership/company-pool")).items[0].id;
  const [url, body] = pool
    ? [`/ownership/pool-entries/${pool}/claim`, { salesperson_id: holder, first_contact_due_at: "2027-01-20T10:30:00+08:00", reason_code: "pool_claim" }]
    : [`/service-cases/${objectId.slice("support:".length)}/assignment`, { assignee_id: holder, reason_code: "queue" }];
  await call(url, { method: "POST", body: JSON.stringify(body),
    headers: { "If-Match": '"1"', "Idempotency-Key": "synthetic-rival-command-0001" } });
  return holder;
}

const CASES = {
  "take-general": test => assignment(test, { scenario: "general", as: "qa-service-lead", action: "接手" }),
  "transfer-signing": test => assignment(test, { scenario: "signing", as: "research-supervisor", action: "轉派" }),
  "lost-unsent": test => assignment(test, { scenario: "general", as: "qa-service-lead", action: "接手", mode: "lost-unsent" }),
  "pair-investment": test => assignment(test, { scenario: "investment", as: "service-supervisor", action: "接手" }),
};

async function runCase(browser, id, width) {
  const test = new Case(browser, id, width);
  try {
    await CASES[id](test);
    test.equal("no-page-errors", test.errors, []);
    test.check("completed", true);
  } catch (error) {
    test.check("completed", false, String(error?.stack ?? error).slice(0, 1500));
    if (test.page) await test.shot("error").catch(() => {});
  } finally {
    await test.page?.close().catch(() => {});
  }
  test.row.status = test.row.checks.every(row => row.pass) ? "pass" : "fail";
  console.log(test.row.status.toUpperCase(), options.channel, width, id);
  for (const row of test.row.checks) if (!row.pass) console.log("  ", row.name, JSON.stringify(row.actual));
  return test.row;
}

async function browserIdentity(browser, origin) {
  const page = await browser.newPage();
  await page.goto(origin);
  const seen = await page.evaluate(async () => ({
    userAgent: navigator.userAgent,
    brands: (await navigator.userAgentData.getHighEntropyValues(["fullVersionList"])).fullVersionList,
    screen: { width: screen.width, height: screen.height },
  }));
  await page.close();
  return { name: BRANDS[options.channel], version: seen.brands.find(row => row.brand === BRANDS[options.channel])?.version ?? null,
    launched: browser.version(), headed: LAUNCH.headless === false, user_agent: seen.userAgent };
}

await mkdir(path.join(out, "logs"), { recursive: true });
const receipt = {
  schema: 1, card: "UX5-FOUNDATION-DEV-5", accepts: "UX5-FOUNDATION", channel: options.channel,
  product_sha: git("rev-parse", "HEAD"), product_changes: git("status", "--porcelain", "--untracked-files=no"),
  tool_sha: options["tool-sha"], run_id: options["run-id"], run_attempt: options.attempt,
  os: { platform: process.platform, release: release(), version: osVersion(), runner: process.env.RUNNER_ENVIRONMENT ?? null,
    image: process.env.ImageOS ?? null, image_version: process.env.ImageVersion ?? null },
  node: process.version, browser: null, widths: WIDTHS, height: HEIGHT, started_at: new Date().toISOString(),
  cases: [], fatal: null,
};
let browser;
try {
  const { chromium } = createRequire(path.join(admin, "package.json"))("playwright");
  browser = await chromium.launch(LAUNCH);
  decoder = await browser.newPage();
  const probe = await startServer("browser-identity", scenarioServer, "general", target);
  try { receipt.browser = await browserIdentity(browser, probe.origin + "/admin/"); } finally { await probe.stop(); }
  const queue = WIDTHS.flatMap(width => Object.keys(CASES).map(id => [id, width]));
  await Promise.all(Array.from({ length: WORKERS }, async () => {
    for (let next; (next = queue.shift());) receipt.cases.push(await runCase(browser, ...next));
  }));
} catch (error) {
  receipt.fatal = String(error?.stack ?? error).slice(0, 2000);
  console.error(receipt.fatal);
} finally {
  await browser?.close().catch(() => {});
  await rm(scratch, { recursive: true, force: true }).catch(() => {});
}
receipt.finished_at = new Date().toISOString();
receipt.cases.sort((a, b) => a.width - b.width || a.id.localeCompare(b.id));
await writeFile(path.join(out, "receipt.json"), JSON.stringify(receipt, null, 1) + "\n", "utf8");
const passed = receipt.cases.filter(row => row.status === "pass").length;
console.log(options.channel, receipt.browser?.version, `${passed}/${receipt.cases.length} cases passed`);
process.exitCode = !receipt.fatal && receipt.cases.length && passed === receipt.cases.length ? 0 : 1;
