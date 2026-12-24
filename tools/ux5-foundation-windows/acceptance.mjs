// UX5-FOUNDATION browser acceptance: real ASGI server, synthetic data, keyboard, visible Chrome or Edge.
// Consolidates focus.mjs, measure.mjs, nav.mjs and assignment.mjs of the DEV-4 trial. See README.md.
import { execFileSync, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { createWriteStream } from "node:fs";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { release, tmpdir, version as osVersion } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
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

const WIDTHS = [1280, 1440, 1600];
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
  // Copied at once, so later steps cannot change what the receipt says was seen here.
  check(name, pass, actual = null) { this.row.checks.push({ name, pass: Boolean(pass), actual: structuredClone(actual) }); }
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
  const { png, painted } = await measureRing(test, await locator.boundingBox());
  if (!painted) throw new Error(name + " is outside the viewport");
  await test.keep(name, "clip", png);
  return painted;
}
async function measureRing(test, box) {
  const margin = 7;
  const clip = { x: Math.floor(box.x - margin), y: Math.floor(box.y - margin),
    width: Math.ceil(box.width + 2 * margin + 1), height: Math.ceil(box.height + 2 * margin + 1) };
  if (clip.x < 0 || clip.y < 0 || clip.x + clip.width > test.width || clip.y + clip.height > HEIGHT) {
    return {};
  }
  const png = await test.page.screenshot({ clip });
  const painted = await decoder.evaluate(async ({ data, left, top, width, height }) => {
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
  return { png, painted };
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

    const itemId = await page.locator(".work-item").first().getAttribute("id");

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
    const card = page.locator(`[id="${itemId}"]`);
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

/** No permission or not applicable: no button, and the condition is written out. */
async function viewOnly(test, { scenario, as, opens }) {
  const server = await startServer(test.key, scenarioServer, scenario, target);
  try {
    const page = await test.open(`${server.origin}/admin/?as=${as}#/work`);
    const panel = page.getByRole("region", { name: "責任指派" });
    await panel.waitFor();
    test.equal("no-assignment-button", await panel.getByRole("button", { name: /^(接手|轉派)$/ }).count(), 0);
    const text = oneLine(await panel.innerText());
    test.check("condition-is-stated", /不可|不提供/.test(text), text);
    const bar = page.locator(".work-actions");
    const seen = { buttons: await bar.getByRole("button").allInnerTexts(), text: oneLine(await bar.innerText()) };
    test.check("action-bar", opens ? seen.buttons.length === 1 : !seen.buttons.length && seen.text.includes("須具備"), seen);
    await test.shot("panel");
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

// docs/ux-v5/text/Index.txt section 2 at 440793a2: the 13 navigation entries and their screens.
const range = (group, last) => Array.from({ length: last }, (_, index) => `S${group}.${index + 1}`);
const DESIGN_NAVIGATION = [
  ["我的工作", ["S00.1"]],
  ["客戶與申辦", ["S00.2", ...range("01", 2), ...range("03", 2), ...range("04", 3)]],
  ["投資組合與訂閱", [...range("02", 2), ...range("09", 2), ...range("10", 2)]],
  ["研究與決策", [...range("05", 2), ...range("06", 2), ...range("07", 2)]],
  ["發布與交付", range("08", 2)],
  ["業務機會與績效", [...range("11", 3), ...range("12", 4), ...range("13", 3)]],
  ["服務與客服", range("14", 3)],
  ["財會與獎金", [...range("15", 5), ...range("16", 3)]],
  ["法遵與 AML", [...range("17", 3), ...range("18", 3)]],
  ["人員與權限", [...range("19", 3), "S21.1"]],
  ["內部稽核", range("20", 3)],
  ["系統與資安", ["S21.2", "S21.3"]],
  ["經營分析", ["S21.4"]],
];

let workbenchServer;
const shell = () => workbenchServer ??= startServer("workbench", path.join(admin, "tests", "serve-workbench.py"));

async function navigation(test) {
  const server = await shell();
  const page = await test.open(`${server.origin}/admin/?as=platform-admin#/work`);
  const picker = page.getByLabel("目前身分（開發環境）");
  await page.locator(".workspace-nav a").first().waitFor();
  const wrong = [];
  const seen = new Map();
  for (const person of server.people) {
    await picker.selectOption(person.key);
    await page.waitForFunction(key => document.querySelector(".identity select").value === key, person.key);
    const entries = await page.locator(".workspace-nav a, .workspace-nav .workspace-unavailable").evaluateAll(links => links.map(link =>
      [link.textContent.trim(), (link.getAttribute("data-frames") ?? "").split(" ").filter(Boolean)]));
    const order = entries.map(([label]) => DESIGN_NAVIGATION.findIndex(row => row[0] === label));
    if (order.includes(-1) || order.some((position, index) => index && position <= order[index - 1])) wrong.push([person.key, entries]);
    for (const [label, frames] of entries) seen.set(label, frames);
  }
  test.check("every-identity-sees-design-entries-in-order", server.people.length > 30 && !wrong.length, { identities: server.people.length, wrong });
  test.equal("thirteen-entries-with-screen-numbers",
    DESIGN_NAVIGATION.map(([label]) => [label, seen.get(label) ?? null]), DESIGN_NAVIGATION);
  test.equal("sixty-screens-once-each", new Set([...seen.values()].flat()).size, 60);
  await picker.selectOption("platform-admin");
  await test.shot("navigation");
}

async function legacyLinks(test) {
  const server = await shell();
  const page = await test.open(`${server.origin}/admin/?as=platform-admin#/work`);
  const summary = page.locator(".legacy-nav > summary");
  await test.tabTo(summary);
  await page.keyboard.press("Enter");
  const links = await page.locator(".legacy-nav a").evaluateAll(rows => rows.map(row => [row.getAttribute("href"), row.textContent.trim()]));
  await test.shot("legacy-menu");
  const registry = JSON.parse(await readFile(path.join(admin, "src", "registry.json"), "utf8"));
  const aml = server.identity("platform-admin").roles.some(role => role.startsWith("aml_"));
  test.equal("every-registered-route-is-listed", links.map(([href]) => href).sort(),
    registry.filter(row => aml || row.moduleId !== "M04").map(row => "#" + row.path.replace(":id", "synthetic-id")).sort());
  const broken = [];
  for (const [href, title] of links) {
    await page.evaluate(hash => { window.location.hash = hash; }, href);
    const opened = await page.waitForFunction(text => document.querySelector(".page-heading h2")?.textContent === text, title)
      .then(() => true, () => false);
    if (!opened || await page.getByText("畫面不存在", { exact: true }).count()) broken.push([href, title]);
  }
  test.check("every-listed-route-opens-its-screen", links.length > 30 && !broken.length, { opened: links.length, broken });
  const homes = [
    ["cms-operator", "/customers/synthetic-id", "客戶與申辦"], ["research-supervisor", "/catalog", "投資組合與訂閱"],
    ["analyst-reviewer", "/reviews", "研究與決策"], ["delivery-operator", "/publications/synthetic-id", "發布與交付"],
    ["sales", "/ownership/pool", "業務機會與績效"], ["service-agent", "/support/synthetic-id", "服務與客服"],
    ["finance-operator", "/finance/revenue", "財會與獎金"], ["aml-officer", "/aml/cases/synthetic-id", "法遵與 AML"],
    ["platform-admin", "/admin/access", "人員與權限"], ["internal-auditor", "/audit/evidence", "內部稽核"],
    ["platform-admin", "/operations/jobs", "系統與資安"], ["sales-supervisor", "/crm/funnel", "經營分析"],
  ];
  const placed = [];
  for (const [key, route, label] of homes) {
    await page.goto("about:blank");
    await page.goto(`${server.origin}/admin/?as=${key}#${route}`);
    const current = page.locator(".workspace-nav a[aria-current]");
    await current.first().waitFor().catch(() => {});
    placed.push([route, label, await current.allInnerTexts()]);
  }
  test.check("old-routes-light-up-their-new-entry",
    placed.every(([, label, current]) => current.length === 1 && current[0].trim() === label), placed);
  await test.shot("deep-link");
}

async function designTokens(test) {
  const server = await shell();
  const page = await test.open(`${server.origin}/admin/?as=service-agent#/work`);
  await page.locator(".workspace-nav a").first().waitFor();
  const design = JSON.parse(await readFile(path.join(target, "docs", "ux-v5", "source", "ds", "longhao", "tokens.json"), "utf8"));
  const tokens = [
    ...design.color.tokens.map(row => ["backgroundColor", row.name, row.value.light]),
    ...[design.spacing, design.radius, design.layout].flatMap(group => group.tokens.map(row => ["width", row.name, row.value])),
    ...design.shadow.tokens.map(row => ["boxShadow", row.name, row.value]),
  ];
  // Resolve both sides in the browser, so notation such as #FFF against #FFFFFF does not matter.
  const different = await page.evaluate(rows => {
    const probe = document.body.appendChild(document.createElement("div"));
    probe.style.position = "absolute";
    const resolve = (property, value) => {
      probe.style[property] = "";
      probe.style[property] = value;
      return getComputedStyle(probe)[property];
    };
    const found = rows.map(([property, name, value]) => [name, resolve(property, `var(--${name})`), resolve(property, value)])
      .filter(([, actual, expected]) => actual !== expected);
    probe.remove();
    return found;
  }, tokens);
  test.check("design-tokens-resolve-in-the-page", tokens.length >= 30 && !different.length, { tokens: tokens.length, different });
  const root = await page.evaluate(() => {
    const style = getComputedStyle(document.documentElement);
    return { font: style.fontFamily, size: style.fontSize, line: style.lineHeight, topbar: document.querySelector(".topbar").getBoundingClientRect().height };
  });
  const body = design.type.groups[0].styles.find(row => row.name === "body");
  test.equal("body-type", [root.font.replaceAll('"', ""), root.size, root.line],
    [design.type.families.sans.replaceAll('"', ""), body.fontSize, body.lineHeight]);
  test.row.observations.topbarHeight = { measured: root.topbar, designToken: "64px", note: "design token is applied as a minimum height" };
  await test.shot("tokens");
}

let fixture;
async function sharedStates(test) {
  fixture ??= import(pathToFileURL(path.join(admin, "tests", "state-bundle.mjs"))).then(module => module.stateBundle());
  const { css, script } = await fixture;
  const page = await test.open(null);
  await page.setContent('<html lang="zh-Hant"><body><div id="root"></div></body></html>');
  await page.addStyleTag({ content: css });
  await page.addScriptTag({ content: script });
  await page.locator('[data-state="terminal"]').waitFor();
  test.equal("eleven-states", await page.locator("[data-state]").evaluateAll(rows => rows.map(row => row.dataset.state)),
    ["loading", "empty", "failed", "invalid", "denied", "changed", "pending", "unknown", "returned", "recovered", "terminal"]);
  await test.shot("states-top");
  const expected = {
    loading: [/載入中/], empty: [/範圍：.*資料更新/, "clear"], failed: [/參考代碼：.*舊資料・最後成功載入/, "retry"],
    denied: [/需要授權角色/, "transfer"], pending: [/原請求.*送出.*負責.*下一次查詢.*勿重送/, "query"],
    unknown: [/結果未知.*尚未確定.*不可重送/, "query"], returned: [/問題：.*負責：.*修正方式：.*解除條件：.*僅回到原覆核點/],
    recovered: [/已恢復：.*仍停止：.*原失敗.*恢復/], terminal: [/已撤回.*有效時間.*影響.*引用/, "new"],
  };
  for (const [kind, [pattern, action]] of Object.entries(expected)) {
    const state = page.locator(`[data-state="${kind}"]`);
    const text = oneLine(await state.innerText());
    test.check("state-text:" + kind, pattern.test(text), text);
    if (!action) continue;
    await test.tabTo(state.getByRole("button"));
    await page.keyboard.press("Enter");
    test.equal("state-action:" + kind, await page.locator("body").getAttribute("data-action"), action);
  }
  test.equal("loading-is-busy", await page.locator('[data-state="loading"]').getAttribute("aria-busy"), "true");
  await test.tabTo(page.locator('[data-state="invalid"] button'));
  await page.keyboard.press("Enter");
  test.equal("invalid-moves-focus-to-the-field", await page.evaluate(() => document.activeElement.id), "reason");
  const changed = page.locator('[data-state="changed"]');
  test.equal("reapply-needs-comparison-first", await changed.getByRole("button").allInnerTexts(), ["比較差異"]);
  await test.tabTo(changed.getByRole("button", { name: "比較差異" }));
  await page.keyboard.press("Enter");
  test.equal("comparison-offers-reapply", await changed.getByRole("button").allInnerTexts(), ["比較差異", "重新套入仍有效內容"]);
  await test.shot("states-changed");

  const bars = page.locator(".work-actions");
  test.equal("unavailable-action-states-its-condition",
    [await bars.first().getByRole("button").count(), oneLine(await bars.first().innerText())], [0, "具備覆核權限後可送出"]);
  await test.shot("states-bottom");
}

/** A real dangerous action with its real command. The target's state fixture cannot show this, see README.md. */
async function dangerousAction(test) {
  const server = await startServer(test.key, scenarioServer, "review", target);
  try {
    const { authorization } = server.identity("analyst-reviewer");
    const read = async url => (await fetch(server.origin + "/api/v1/research-candidates" + url, { headers: { Authorization: authorization } })).json();
    const before = (await read("")).items[0];
    const page = await test.open(null);
    const messages = [], posts = [];
    let accept = false;
    page.on("dialog", dialog => {
      messages.push(dialog.message());
      return accept ? dialog.accept() : dialog.dismiss();
    });
    page.on("request", request => { if (request.method() === "POST") posts.push(new URL(request.url()).pathname); });
    await page.goto(`${server.origin}/admin/?as=analyst-reviewer#/research/candidates/${before.id}`);
    const reject = page.getByRole("button", { name: "拒絕", exact: true });
    await reject.waitFor();
    await test.shot("before");
    await test.tabTo(reject);
    await page.keyboard.press("Enter");
    await delay(500);
    test.check("dangerous-action-lists-its-impact", messages.length === 1
      && [`影響對象：研究候選 ${before.id}`, `版本：${before.version}`, "金額：", "有效日：", "後果："].every(text => messages[0].includes(text)), messages);
    test.equal("refusing-changes-nothing", [posts, await read("/" + before.id), await reject.count()], [[], before, 1]);
    accept = true;
    await test.tabTo(reject);
    await page.keyboard.press("Enter");
    await page.locator('[data-state="terminal"]').waitFor();
    test.equal("confirming-sends-one-command", [messages.length, posts, (await read("/" + before.id)).state],
      [2, [`/api/v1/research-candidates/${before.id}/rejection`], "rejected"]);
    test.equal("finished-action-is-no-longer-offered", await reject.count(), 0);
    await test.shot("after");
  } finally {
    await server.stop();
  }
}

async function roleWorklist(test) {
  const server = await shell();
  const page = await test.open(`${server.origin}/admin/?as=service-agent#/work`);
  const filter = page.getByRole("combobox", { name: "顯示狀態" });
  const search = page.getByRole("searchbox", { name: "搜尋工作" });
  const cards = page.getByRole("article");
  await filter.selectOption("completed");
  await cards.first().waitFor();
  const rows = await cards.evaluateAll(items => items.map(item => Object.fromEntries(
    [...item.querySelectorAll("dl div")].map(row => [row.querySelector("dt").textContent, row.querySelector("dd").textContent.trim()]))));
  const columns = ["來源", "對象", "原因", "負責人", "期限", "下一步"];
  test.check("every-row-states-source-reason-owner-due-next-step", rows.length >= 12
    && rows.every(row => columns.every(name => row[name])), { rows: rows.length, first: rows[0] });
  test.equal("one-primary-action", await page.locator(".work-actions button").allInnerTexts(), ["開啟工作"]);
  await test.shot("worklist");

  await search.fill("沒有這筆合成工作");
  const empty = page.locator('[data-state="empty"]');
  await empty.waitFor();
  test.check("empty-states-scope-and-time", /範圍：.*無待辦.*資料更新/.test(oneLine(await empty.innerText())), oneLine(await empty.innerText()));
  await test.shot("empty");
  await test.tabTo(empty.getByRole("button", { name: "清除篩選" }));
  await page.keyboard.press("Enter");
  await cards.first().waitFor();
  test.equal("clear-restores-the-list", [await filter.inputValue(), await search.inputValue()], ["all", ""]);

  // Synthetic fault: the next read of the real endpoint fails once.
  await page.route("**/api/v1/work-items", route => route.fulfill({
    status: 503, json: { code: "SYNTHETIC_WORKBENCH_FAULT", correlation_id: "windows-acceptance" } }), { times: 1 });
  await test.tabTo(page.getByRole("button", { name: "更新清單" }));
  await page.keyboard.press("Enter");
  const failed = page.locator('[data-state="failed"]');
  await failed.waitFor();
  const text = oneLine(await failed.innerText());
  test.check("failure-is-not-an-empty-list", text.includes("工作清單載入失敗") && text.includes("windows-acceptance")
    && text.includes("舊資料・最後成功載入") && !await empty.count(), text.slice(0, 300));
  await test.shot("failed");
  await test.tabTo(failed.getByRole("button", { name: "重新載入" }));
  await page.keyboard.press("Enter");
  await failed.waitFor({ state: "detached" });
  await cards.first().waitFor();
  test.check("failure-recovers", await cards.count() >= 12, await cards.count());

  await page.goto("about:blank");
  await page.goto(`${server.origin}/admin/?as=delivery-operator#/work`);
  await filter.selectOption("unknown_external_result");
  const unknown = page.locator('.work-detail [data-state="unknown"]');
  await unknown.waitFor();
  test.check("unknown-result-names-the-original", /原請求.*查|查.*原/.test(oneLine(await unknown.innerText())), oneLine(await unknown.innerText()));
  test.equal("unknown-result-action", await page.locator(".work-actions button").allInnerTexts(), ["查看原筆"]);
  await test.shot("unknown");

  // The seed has no delivery that is still queued, so only the status of the real response is changed here.
  await page.route("**/api/v1/work-items", async route => {
    const response = await route.fetch();
    const body = await response.json();
    for (const item of body.items) if (item.status === "unknown_external_result") item.status = "waiting_external";
    return route.fulfill({ response, json: body });
  });
  await page.reload();
  await filter.selectOption("waiting_external");
  const waiting = page.locator('.work-detail [data-state="pending"]');
  await waiting.waitFor();
  test.check("waiting-external-forbids-resending", /外部處理中.*原請求.*勿重送/.test(oneLine(await waiting.innerText())), oneLine(await waiting.innerText()));
  test.equal("waiting-external-action", await page.locator(".work-actions button").allInnerTexts(), ["查看原筆"]);
  await test.shot("waiting-external");
  await page.unroute("**/api/v1/work-items");
}

async function layout(test) {
  const server = await shell();
  const page = await test.open(`${server.origin}/admin/?as=service-agent#/work`);
  await page.getByRole("combobox", { name: "顯示狀態" }).selectOption("completed");
  await page.getByRole("article").first().waitFor();
  const measure = () => page.evaluate(() => {
    const box = selector => {
      const element = document.querySelector(selector);
      if (!element || !element.checkVisibility()) return null;
      const { x, width } = element.getBoundingClientRect();
      return { x: Math.round(x), width: Math.round(width) };
    };
    return { viewport: innerWidth, main: box("#main"), list: box(".work-items"), detail: box(".work-detail > section"),
      context: box(".work-context"), drawer: box(".work-drawer") };
  });
  const seen = await measure();
  test.row.observations.layout = seen;
  test.equal("viewport", seen.viewport, test.width);
  await test.overflow("page");
  await test.shot("layout");
  const after = (left, right) => Boolean(left && right && right.x >= left.x + left.width);
  if (test.width === 1280) {
    test.check("right-column-becomes-a-drawer", after(seen.list, seen.detail) && !seen.context && seen.drawer, seen);
    await test.tabTo(page.locator(".work-drawer summary"));
    await page.keyboard.press("Enter");
    const drawer = page.locator(".work-drawer aside");
    await drawer.waitFor();
    test.check("drawer-opens-by-keyboard", (await drawer.innerText()).includes("本案上下文"));
    await test.shot("drawer");
    await page.keyboard.press("Escape");
    test.check("drawer-closes-with-escape", await drawer.isHidden());
    return;
  }
  test.check("three-columns", after(seen.list, seen.detail) && after(seen.detail, seen.context) && !seen.drawer, seen);
  if (test.width === 1600) {
    await page.setViewportSize({ width: 1440, height: HEIGHT });
    const narrower = await measure();
    test.check("main-area-is-wider-than-at-1440", seen.main.width > narrower.main.width && seen.detail.width > narrower.detail.width,
      { at1600: seen, at1440: narrower });
  }
}

/** Walk the page with Tab: every stop must show the shared ring, uncovered and unclipped. */
async function focusRing(test) {
  const server = await shell();
  const page = await test.open(null, 2);
  for (const [key, route] of [["service-agent", "/work"], ["sales", "/crm/worklists"], ["sales-supervisor", "/crm/worklists"]]) {
    await page.goto("about:blank");
    await page.goto(`${server.origin}/admin/?as=${key}#${route}`);
    await page.locator(".workspace-nav a").first().waitFor();
    await page.waitForLoadState("networkidle");
    await delay(500);
    const wrong = [];
    let stops = 0, measured = 0, inMain = 0;
    while (stops < 70) {
      await page.keyboard.press("Tab");
      const stop = await page.evaluate(() => {
        const element = document.activeElement;
        if (!element || element === document.body) return null;
        const style = getComputedStyle(element);
        const { x, y, width, height } = element.getBoundingClientRect();
        return { label: `${element.tagName} ${(element.innerText || element.getAttribute("aria-label") || element.name || "").trim().slice(0, 30)}`,
          skip: element.className === "skip-link", main: Boolean(element.closest("#main")), box: { x, y, width, height },
          ring: `${style.outlineWidth} ${style.outlineStyle} ${style.outlineColor} offset ${style.outlineOffset}` };
      });
      if (!stop) break;
      stops++;
      if (stop.main) inMain++;
      if (stop.skip) await test.shot(key + "-skip-link");
      if (stop.main && inMain === 1) await test.shot(key + "-first-stop");
      const { painted } = stop.main || stop.skip ? await measureRing(test, stop.box) : {};
      if (painted) measured++;
      if (stop.ring !== RING || painted?.some(side => side < 95)) wrong.push({ ...stop, painted });
    }
    test.check("shared-ring:" + key, stops >= 10 && inMain >= 3 && measured >= 3 && !wrong.length, { stops, inMain, measured, wrong });
  }
}

const SUITE_SHOTS = ["states", "worklist-failed", "return-button", "restored-workbench", "workbench-Shift+Tab", "workbench-PageDown",
  "original-delivery", "long-list-return-focus", "return-refresh-never-focused-cancel", "return-refresh-genuinely-focused-survives-tab",
  "return-complete-then-return", "return-waiting-person-without-command", "return-waiting-person-before-return"];
/** The target's own workbench.e2e.mjs, assertions untouched. Only its browser and its width list are replaced. */
async function returnSuite(test) {
  const tests = path.join(admin, "tests");
  let source = await readFile(path.join(tests, "workbench.e2e.mjs"), "utf8");
  for (const [from, to] of [
    ['{ headless: true, channel: "chrome" }', JSON.stringify(LAUNCH)],
    ["for (const width of [1280, 1440, 1600]) {", `for (const width of [${test.width}]) {`],
  ]) {
    if (source.split(from).length !== 2) throw new Error("workbench.e2e.mjs changed, cannot replace: " + from);
    source = source.replace(from, () => to);
  }
  test.row.observations.suite = { source: "apps/admin/tests/workbench.e2e.mjs", launch: LAUNCH, width: test.width };
  const copy = path.join(tests, `ux5-foundation-windows-${test.width}.e2e.mjs`);
  const folder = path.join(scratch, test.key);
  await mkdir(folder);
  await writeFile(copy, source, "utf8");
  try {
    const child = spawn(process.execPath, [copy], { cwd: admin, windowsHide: true, env: { ...serverEnv,
      LONGHAO_ACCEPTANCE_EVIDENCE: folder, LONGHAO_ACCEPTANCE_PYTHON: options.python, LONGHAO_WORKBENCH_TEST_PORT: String(nextPort++) } });
    let output = "";
    child.stdout.on("data", data => { output += data; });
    child.stderr.on("data", data => { output += data; });
    const code = await new Promise((resolve, reject) => { child.on("error", reject); child.on("close", resolve); });
    await writeFile(path.join(out, "logs", test.key + ".log"), output, "utf8");
    test.check("suite-passes", code === 0 && output.includes("Workbench verified " + test.width), { code, output: output.slice(-1500) });
    const missing = [];
    for (const name of SUITE_SHOTS) {
      const png = await readFile(path.join(folder, `${test.width}-${name}.png`)).catch(() => null);
      if (png) await test.keep(name.replace("+", "-"), "page", png);
      else missing.push(name);
    }
    test.equal("suite-screenshots", missing, []);
  } finally {
    await rm(copy, { force: true });
  }
}

const CASES = {
  "take-general": test => assignment(test, { scenario: "general", as: "qa-service-lead", action: "接手" }),
  "take-pool": test => assignment(test, { scenario: "pool", as: "sales", action: "接手" }),
  "take-review": test => assignment(test, { scenario: "review", as: "qa-research-lead", action: "接手" }),
  "take-long-list": test => assignment(test, { scenario: "many", as: "qa-service-lead", action: "接手" }),
  "transfer-complaint": test => assignment(test, { scenario: "complaint", as: "service-supervisor", action: "轉派" }),
  "transfer-signing": test => assignment(test, { scenario: "signing", as: "research-supervisor", action: "轉派" }),
  "race-general": test => assignment(test, { scenario: "general", as: "qa-service-lead", action: "接手", mode: "race",
    rival: "service-supervisor", winner: "service-agent" }),
  "race-pool": test => assignment(test, { scenario: "pool", as: "sales", action: "接手", mode: "race", rival: "sales-2", winner: "sales-2" }),
  "lost-applied": test => assignment(test, { scenario: "general", as: "qa-service-lead", action: "接手", mode: "lost-applied" }),
  "lost-unsent": test => assignment(test, { scenario: "general", as: "qa-service-lead", action: "接手", mode: "lost-unsent" }),
  "pair-investment": test => assignment(test, { scenario: "investment", as: "service-supervisor", action: "接手" }),
  "view-service-agent": test => viewOnly(test, { scenario: "general", as: "service-agent", opens: true }),
  "view-service-supervisor": test => viewOnly(test, { scenario: "general", as: "service-supervisor", opens: true }),
  "view-sales-supervisor": test => viewOnly(test, { scenario: "pool", as: "sales-supervisor", opens: true }),
  "view-marketing": test => viewOnly(test, { scenario: "pool", as: "marketing", opens: false }),
  "navigation": navigation,
  "legacy-links": legacyLinks,
  "design-tokens": designTokens,
  "shared-states": sharedStates,
  "dangerous-action": dangerousAction,
  "role-worklist": roleWorklist,
  "layout": layout,
  "focus-ring": focusRing,
  "return-suite": returnSuite,
};
// Its races are timed against real rendering, so nothing else runs beside it.
const ALONE = ["return-suite"];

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
  const every = WIDTHS.flatMap(width => Object.keys(CASES).map(id => [id, width]));
  const queue = every.filter(([id]) => !ALONE.includes(id));
  await Promise.all(Array.from({ length: WORKERS }, async () => {
    for (let next; (next = queue.shift());) receipt.cases.push(await runCase(browser, ...next));
  }));
  for (const next of every.filter(([id]) => ALONE.includes(id))) receipt.cases.push(await runCase(browser, ...next));
} catch (error) {
  receipt.fatal = String(error?.stack ?? error).slice(0, 2000);
  console.error(receipt.fatal);
} finally {
  await browser?.close().catch(() => {});
  await workbenchServer?.then(server => server.stop(), () => {});
  await rm(scratch, { recursive: true, force: true }).catch(() => {});
}
receipt.finished_at = new Date().toISOString();
receipt.cases.sort((a, b) => a.width - b.width || a.id.localeCompare(b.id));
await writeFile(path.join(out, "receipt.json"), JSON.stringify(receipt, null, 1) + "\n", "utf8");
const passed = receipt.cases.filter(row => row.status === "pass").length;
console.log(options.channel, receipt.browser?.version, `${passed}/${receipt.cases.length} cases passed`);
process.exitCode = !receipt.fatal && receipt.cases.length && passed === receipt.cases.length ? 0 : 1;
