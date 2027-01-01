// Hosted UC-03 / S03.1 / S03.2 real-browser collector for Windows Chrome and Edge.
// Every staff action goes through the product UI. Only upstream synthetic fixtures
// (assessment, catalog, website correction, clock, timeout, reviewer revocation) use /__harness/*.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { release } from "node:os";
import { join, resolve } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";

const VIEWPORT = { width: 1440, height: 900 };
const BRANDS = { chrome: "Google Chrome", msedge: "Microsoft Edge" };
const REVIEWER = "suitability-reviewer";
const SALES = "sales";
const PHASE_ORDER = [
  "phase_1_eligible",
  "phase_2_missing_data",
  "phase_3_no_match",
  "phase_4_source_failure",
  "phase_5_impact",
  "phase_6_upgrade_denied",
  "phase_7_overdue",
  "phase_8_recovery_unknown",
];

const sha256 = data => createHash("sha256").update(data).digest("hex");
const button = (root, name) => root.getByRole("button", { name, exact: true });
const exactText = (root, text) => root.getByText(text, { exact: true });

export function checkTarget(target, expected, width = VIEWPORT.width, height = VIEWPORT.height, { drawerOpen = false } = {}) {
  assert.deepEqual(target.viewport, [width, height], "unexpected viewport");
  assert.equal(target.horizontal_overflow, false, `horizontal overflow while checking ${expected}`);
  assert.ok(String(target.actual ?? "").includes(expected), `missing text '${expected}' in '${target.actual}'`);
  assert.equal(target.visible, true, `target obscured: ${expected}`);
  const { x, y, width: w, height: h } = target.box ?? {};
  assert.ok(
    Number.isFinite(x) && Number.isFinite(y) && Number.isFinite(w) && Number.isFinite(h)
      && x >= -1 && y >= -1 && w > 0 && h > 0 && x + w <= width + 1 && y + h <= height + 1,
    `target outside ${width}x${height} viewport: ${JSON.stringify(target.box)}`,
  );
  if (drawerOpen) {
    assert.equal(target.drawer_open, true, `drawer expected open for ${expected}`);
    assert.equal(target.root_inert, true, `root must be inert while drawer is open for ${expected}`);
  }
}

export function inspectTarget(el) {
  const { x, y, width, height } = el.getBoundingClientRect();
  const insideInert = Boolean(el.closest?.("[inert]"));
  const visible = el.checkVisibility({ opacityProperty: true, visibilityProperty: true })
    && width > 0 && height > 0
    && [0.05, 0.5, 0.95].every(dx => [0.1, 0.5, 0.9].every(dy => {
      const hit = document.elementFromPoint(x + dx * width, y + dy * height);
      return hit !== null && (el.contains(hit) || (insideInert && hit.contains(el)));
    }));
  const root = document.getElementById("root");
  const drawer = document.querySelector("dialog.matching-clarification[open]");
  const actual = el.tagName === "SELECT" ? el.selectedOptions[0]?.text ?? "" : (el.innerText ?? el.textContent ?? "");
  return {
    actual,
    box: { x, y, width, height },
    visible,
    viewport: [innerWidth, innerHeight],
    horizontal_overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth + 1,
    lang: document.documentElement.lang,
    drawer_open: Boolean(drawer),
    root_inert: Boolean(root?.hasAttribute("inert")),
  };
}

const requestRows = new WeakMap();
const recorded = response => requestRows.get(response.request());
const projection = ({ version, evaluation_version, assessment_ref, state, stale }) =>
  ({ version, evaluation_version, assessment_ref, state, stale });

export function recordWrites(page, writes, requests = null) {
  const inFlight = new Set();
  const waiters = new Set();
  const notify = () => {
    if (inFlight.size === 0) {
      for (const fn of waiters) fn();
      waiters.clear();
    }
  };
  page.on("request", req => {
    const url = req.url();
    if (!url.includes("/api/v1/")) return;
    const headers = req.headers();
    const method = req.method();
    const row = {
      method,
      url,
      ...(method === "GET" ? {} : {
        body: req.postData() ?? "",
        match: headers["if-match"] ?? null,
        key: headers["idempotency-key"] ?? null,
      }),
    };
    requestRows.set(req, row);
    inFlight.add(req);
    if (requests) requests.push(row);
    if (method !== "GET") writes.push(row);
  });
  page.on("response", async res => {
    const req = res.request();
    const row = requestRows.get(req);
    if (!row) return;
    row.status = res.status();
    row.replayed = res.headers()["idempotency-replayed"] ?? null;
    row.etag = res.headers().etag ?? null;
    row.correlation_id = res.headers()["x-correlation-id"] ?? null;
    if (row.method === "GET" && row.status === 200 && res.json
      && new URL(row.url).pathname.endsWith("/portfolio-matching")) {
      const body = await res.json().catch(() => null);
      if (body) Object.assign(row, projection(body));
    }
    inFlight.delete(req);
    notify();
  });
  page.on("requestfailed", req => {
    const row = requestRows.get(req);
    if (row) {
      row.failure = req.failure()?.errorText ?? "failed";
      inFlight.delete(req);
      notify();
    }
  });
  return {
    waitSettled(timeoutMs = 5000) {
      if (inFlight.size === 0) return Promise.resolve();
      return new Promise(resolve => {
        const done = () => {
          clearTimeout(timer);
          waiters.delete(done);
          resolve();
        };
        const timer = setTimeout(done, timeoutMs);
        waiters.add(done);
      });
    },
  };
}

export function verifyReplayContract(replayCheck, writes = null) {
  assert.ok(replayCheck && typeof replayCheck === "object", "missing replayCheck");
  assert.equal(replayCheck.auth_revoked_post_count, 0, "must not POST while reviewer permission is revoked");
  const { lost, replay } = replayCheck;
  assert.ok(lost && replay, "missing lost or replay write");
  assert.ok(lost.failure, "lost write must record network failure");
  assert.equal(lost.upstream_status, 200, "lost write must have committed upstream with 200");
  assert.equal(lost.upstream_replayed, "false", "lost write must be fresh upstream commit (Idempotency-Replayed: false)");
  assert.equal(replay.status, 200, "replay must return 200");
  assert.equal(replay.replayed, "true", "replay must include Idempotency-Replayed: true");
  for (const field of ["url", "match", "key", "body"]) {
    assert.ok(lost[field], `lost.${field} required`);
    assert.equal(replay[field], lost[field], `replay.${field} must match lost.${field}`);
  }
  if (writes !== null) {
    assert.equal(writes.length, 2, `each command requires one original POST and one replay, got ${writes.length}`);
    const [wLost, wReplay] = writes;
    assert.equal(wLost.status, undefined, "writes[0] lost request must not have HTTP status");
    for (const field of ["url", "match", "key", "body", "failure"]) {
      assert.equal(wLost[field], lost[field], `writes[0].${field} must match lost.${field}`);
    }
    for (const field of ["url", "match", "key", "body", "status", "replayed"]) {
      assert.equal(wReplay[field], replay[field], `writes[1].${field} must match replay.${field}`);
    }
  }
}

async function harnessCall(origin, token, action, payload) {
  const res = await fetch(`${origin}/__harness/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Harness-Token": token },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(120000),
  });
  const text = await res.text();
  assert.equal(res.status, 200, `harness ${action} failed (${res.status}): ${text}`);
  return JSON.parse(text);
}

export async function waitReady(origin, binding, fetchImpl = fetch, { maxAttempts = 20, intervalMs = 250 } = {}) {
  assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d{3,4}$/);
  let lastStatus = "unreachable";
  for (let i = 0; i < maxAttempts; i++) {
    const res = await fetchImpl(`${origin}/health/ready`, { signal: AbortSignal.timeout(5000) }).catch(err => {
      lastStatus = String(err?.message ?? err);
      return null;
    });
    if (res) {
      lastStatus = `HTTP ${res.status}`;
      if (res.status === 200) {
        const body = await res.json();
        assert.equal(body.status, "ready");
        assert.equal(body.environment, "test");
        assert.equal(body.provider_mode, "synthetic");
        assert.equal(body.loaded_modules, 14);
        const idsRes = await fetchImpl(`${origin}/internal/platform/dev-identities`, { signal: AbortSignal.timeout(5000) });
        assert.equal(idsRes.status, 200, `dev-identities returned ${idsRes.status}`);
        const ids = await idsRes.json();
        assert.equal(ids.tenant_id, binding.tenant_id);
        return;
      }
    }
    if (i + 1 < maxAttempts) await delay(intervalMs);
  }
  throw new Error(`fixture did not become ready (${lastStatus})`);
}

async function waitPaint(page) {
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
}

async function capture(page, output, phase, rowId, locator, expected, { drawerOpen = false, preserveScroll = false } = {}) {
  phase.stage = `${rowId}:capture:${expected.slice(0, 24)}`;
  await locator.waitFor({ state: "visible" });
  if (!preserveScroll) await locator.evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
  await waitPaint(page);
  const target = await locator.evaluate(inspectTarget);
  checkTarget(target, expected, VIEWPORT.width, VIEWPORT.height, { drawerOpen });
  const file = `${phase.id}-${rowId}-${phase.shots.length}.png`;
  const bytes = await page.screenshot({ path: join(output, file), animations: "disabled", timeout: 15000 });
  const after = await locator.evaluate(inspectTarget);
  assert.deepEqual(after, target, `target moved during screenshot for ${rowId}: ${expected}`);
  phase.shots.push({ row_id: rowId, file, sha256: sha256(bytes), expected, ...target });
}

const mismatch = "目前匹配結果與原案評估不符，無法送出。";
const wrongCustomer = "客戶 ID 與原案不符。";
const panelOf = page => page.getByRole("region", { name: "投資屬性與模型組合匹配" });
const staffPath = (origin, subject) => origin + "/api/v1/customers/" + subject.customer_id + "/portfolio-matching";
const getOK = (page, url) => page.waitForResponse(r => r.url() === url && r.request().method() === "GET" && r.status() === 200);
export function checkEntry(subject, detail, view, entry) {
  for (const field of ["id", "customer_id", "application_id", "tenant_id", "version", "rule_version", "questionnaire_version"]) {
    assert.ok(subject[field]);
    assert.equal(detail[field], subject[field], "assessment " + field);
  }
  assert.equal(entry.route, "#/suitability/assessments/" + subject.id);
  assert.equal(entry.input, subject.customer_id);
  assert.equal(entry.etag, '"' + subject.version + '"');
  assert.equal(view.assessment_ref, subject.id);
  assert.ok(Number.isSafeInteger(view.evaluation_version) && view.evaluation_version > 0);
  assert.ok(Number.isSafeInteger(view.version) && view.version > 0);
}

async function enter(page, origin, phase, subject, output, { source = "360", row, back, previous } = {}) {
  phase.stage = "entry:" + source + ":" + subject.id;
  const panel = panelOf(page);
  const url = staffPath(origin, subject);
  const index = response => phase.requests.indexOf(recorded(response));
  const entry = { source, id: subject.id };
  let open;
  if (source === "reload") {
    assert.equal(new URL(page.url()).hash, "#/suitability/assessments/" + subject.id);
    open = () => page.reload({ waitUntil: "domcontentloaded" });
  } else {
    const app = source === "application";
    const path = app ? "/applications/" + subject.application_id : "/customers/" + subject.customer_id;
    const [list] = await Promise.all([
      getOK(page, origin + "/api/v1" + path + (app ? "/suitability-assessments" : "/360")),
      back ? panel.getByRole("link", { name: "回客戶 360 核對評估" }).click()
        : page.goto(origin + "/admin/?as=" + REVIEWER + "#" + path, { waitUntil: "domcontentloaded" }),
    ]);
    assert.equal(new URL(page.url()).hash, "#" + path);
    const data = await list.json();
    let target;
    const label = app ? "查看評估" : "開啟適合度評估";
    if (app) {
      // SuitabilityHistory renders the API list in order, without a visible ID.
      const ids = data.items.map(item => item.id);
      const position = ids.indexOf(subject.id);
      assert.ok(position >= 0 && position === ids.lastIndexOf(subject.id));
      assert.equal(data.items[position].customer_id, subject.customer_id);
      await button(page, "處理公司承接決定").click();
      target = button(page.getByRole("dialog"), label).nth(position);
      recorded(list).assessment_ids = ids;
      entry.position = position;
    } else {
      assert.equal(data.customer.id, subject.customer_id);
      const profile = data.sources.find(s => s.source === "profile" && s.source_status === "available");
      const ids = profile.items.map(item => item.assessment_id).filter(Boolean);
      assert.ok(ids.includes(subject.id));
      recorded(list).assessment_ids = ids;
      await page.getByRole("article", { name: "投資 Profile" }).getByRole("button").click();
      target = button(page.locator(".m01-source-detail tbody tr").filter({ has: exactText(page, subject.id) }), label);
    }
    entry.list = index(list);
    if (row) await capture(page, output, phase, row, target, label);
    open = () => target.click();
  }
  // Install both listeners before the click. No manual lookup can satisfy this pair.
  const [detail, staff] = await Promise.all([
    getOK(page, origin + "/api/v1/suitability-assessments/" + subject.id), getOK(page, url), open(),
  ]);
  const [data, body] = await Promise.all([detail.json(), staff.json()]);
  const input = panel.getByLabel("客戶 ID");
  await input.waitFor();
  assert.equal(await page.locator(".identity select").inputValue(), REVIEWER);
  Object.assign(entry, { route: new URL(page.url()).hash, input: await input.inputValue(),
    detail: index(detail), staff: index(staff), etag: detail.headers().etag });
  Object.assign(recorded(detail), Object.fromEntries(Object.keys(subject).map(k => [k, data[k]])));
  checkEntry(subject, data, previous ?? body, entry);
  if (source === "reload") {
    entry.navigation = await page.evaluate(() => performance.getEntriesByType("navigation")[0]?.type);
    assert.equal(entry.navigation, "reload");
  }
  if (previous) {
    assert.notEqual(body.assessment_ref, subject.id);
    assert.ok(body.evaluation_version > previous.evaluation_version);
    await button(panel, "以原鍵重播").waitFor();
  } else {
    await panel.getByRole("heading", { level: 4 }).first().waitFor();
    await panel.locator("#evaluation-facts-title").waitFor();
    await panel.getByRole("region", { name: "該次評估使用的客戶答案與模型要求" }).locator("dl, p").filter({
      hasNotText: "載入中",
    }).first().waitFor();
  }
  if (row) {
    const text = "原案客戶 " + subject.customer_id + " · 適合度評估 " + subject.id + "（版本 " + subject.version + "）";
    await capture(page, output, phase, row, exactText(panel, text), "原案客戶");
  }
  phase.entries.push(entry);
  return { panel, body, entry };
}

async function assertNoActions(panel) {
  assert.equal(await panel.locator("h4, table, button").filter({
    hasNotText: /^(查詢|帶回原案客戶)$/,
  }).count(), 0, "old matching controls survived a change of subject");
}

// #756 conceals the host's SuitabilityDetail as well as the matching form.
// Keep only the result of the DOM check, never a copy of the rejected case.
async function recordDenial(page, phase, extra = []) {
  const { customer_id, id, application_id, questionnaire_version, rule_version } = phase.subject;
  phase.denial = await page.evaluate(values => {
    const panel = document.querySelector('[aria-labelledby="matching-title"]');
    const content = [document.body.textContent];
    for (const element of document.body.querySelectorAll("*")) {
      for (const attr of element.attributes) content.push(attr.value);
      if (element.matches("input, textarea, select")) content.push(element.value);
    }
    return {
      detail: !!document.querySelector(".m03-stack, #conditions, #evaluation-facts-title"),
      case_controls: !!panel?.querySelector("form, input, textarea, select, a"),
      case_data: values.some(value => content.some(text => text.includes(value))),
    };
  }, [customer_id, id, application_id, questionnaire_version, rule_version, "原案客戶", ...extra]);
  assert.deepEqual(phase.denial, { detail: false, case_controls: false, case_data: false });
}

async function checkSwitch(page, phase, output, entry, other) {
  const panel = panelOf(page);
  const input = panel.getByLabel("客戶 ID");
  const query = button(panel, "查詢");
  assert.ok(other && other !== phase.subject.customer_id);
  await button(panel, "重新評估").waitFor();
  await input.fill(other);
  assert.ok(await query.isDisabled());
  await input.press("Enter");
  await assertNoActions(panel);
  await capture(page, output, phase, "S03.1-eligible", panel.getByRole("alert").filter({ hasText: wrongCustomer }), wrongCustomer);
  await button(panel, "帶回原案客戶").click();
  assert.equal(await input.inputValue(), phase.subject.customer_id);
  assert.ok(await query.isEnabled());
  await assertNoActions(panel);
  assert.equal(phase.writes.length, 0);
  assert.ok(!phase.requests.some(r => r.url.includes("/customers/" + other + "/")));
  entry.switch = { other, disabled: true, old_actions: 0, returned: await input.inputValue(), end: phase.requests.length };
}

async function replaceAndEvaluate(page, origin, token, output, phase, row, action, expected) {
  const panel = panelOf(page);
  const writes = phase.writes.length;
  const { replacement } = await harnessCall(origin, token, "transition", { action });
  assert.notEqual(replacement.id, phase.subject.id);
  assert.equal(replacement.customer_id, phase.subject.customer_id);
  assert.ok(replacement.version > phase.subject.version);
  const blocked = await refreshMatching(page, panel, staffPath(origin, phase.subject));
  assert.equal(blocked.assessment_ref, replacement.id);
  await capture(page, output, phase, row, panel.getByRole("alert").filter({ hasText: mismatch }), mismatch);
  await assertNoActions(panel);
  assert.equal(phase.writes.length, writes);
  phase.blocked = { ...projection(blocked), end: phase.requests.length, writes, old_actions: 0 };
  const { body } = await enter(page, origin, phase, replacement, output, { row, back: true });
  assert.deepEqual(projection(body), projection(blocked));
  assert.equal(body.stale, true);
  const result = await clickAndWaitPost(page, () => button(panel, "重新評估").click(), "/evaluations");
  assert.equal(result.res.request().headers()["if-match"], '"' + body.version + '"');
  assert.equal(result.body.state, expected);
  assert.equal(result.body.stale, false);
  assert.equal(result.body.assessment_ref, replacement.id);
  assert.equal(result.body.evaluation_version, body.evaluation_version + 1);
  assert.equal(result.body.version, body.version + 1);
  Object.assign(recorded(result.res), projection(result.body));
  return result;
}

async function refreshMatching(page, panel, staffUrl) {
  const [res] = await Promise.all([
    page.waitForResponse(r => r.url() === staffUrl && r.request().method() === "GET"),
    button(panel, "重新整理").click(),
  ]);
  assert.equal(res.status(), 200, `refresh GET expected 200, got ${res.status()}`);
  return res.json();
}

async function clickAndWaitPost(page, trigger, urlSuffix, expectedStatus = 200) {
  const [res] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith(urlSuffix) && r.request().method() === "POST"),
    trigger(),
  ]);
  assert.equal(res.status(), expectedStatus, `POST ${urlSuffix} expected ${expectedStatus}, got ${res.status()}`);
  const body = await res.json().catch(() => ({}));
  return { res, body };
}

async function openDrawer(page, panel) {
  const reviewBtn = panel.locator("button").filter({ hasText: /^檢視(需釐清事項|評估依據)$/ }).first();
  await reviewBtn.waitFor({ state: "visible" });
  await reviewBtn.click();
  const dialog = page.getByRole("dialog", { name: "適合度釐清與重大變動處理" });
  await dialog.waitFor({ state: "visible" });
  await waitPaint(page);
  return dialog;
}

async function closeDrawer(dialog) {
  await button(dialog, "關閉").click();
  await dialog.waitFor({ state: "detached" });
}

async function submitJudgement(page, dialog, action, reason) {
  const select = dialog.getByLabel("判斷結論");
  await select.waitFor({ state: "visible" });
  await select.selectOption(action);
  await dialog.getByLabel("理由與依據").fill(reason);
  const submit = dialog.locator('form button[type="submit"]');
  await submit.waitFor({ state: "visible" });
  return clickAndWaitPost(page, () => submit.click(), "/clarification", 200);
}

const noChange = "尚無新資料、新規則或核定重評事件，暫不需重新評估。";
const drawerTitle = "適合度釐清與重大變動處理";

export function checkSale(view, names, paused) {
  assert.equal(view.stale, false);
  assert.equal(view.state, "eligible");
  const eligible = view.candidates.filter(row => row.state === "eligible");
  assert.deepEqual(eligible.map(row => row.portfolio_ref).sort(), ["model-a", "model-b"]);
  for (const row of eligible) {
    assert.equal(row.sale_status, paused && row.portfolio_ref === "model-a" ? "unavailable" : "available");
  }
  const visible = eligible.filter(row => row.sale_status === "available");
  assert.deepEqual(names, visible.map(row => row.name));
  return visible.map(row => row.portfolio_ref).sort();
}

async function history(page, panel, staffUrl, version) {
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url() === staffUrl + "?evaluation_version=" + version && r.request().method() === "GET"),
    panel.locator("ul li button", { hasText: "第 " + version + " 次" }).click(),
  ]);
  assert.equal(response.status(), 200);
  const body = await response.json();
  assert.equal(body.evaluation_version, version);
  assert.ok(body.candidates.length && body.candidates.every(row => !("sale_status" in row)));
  await panel.getByRole("heading", { name: "歷史評估 · 唯讀", exact: true }).waitFor();
  return body;
}

async function scrollDrawer(page, dialog, phase, output) {
  const measure = el => {
    const header = el.querySelector("header");
    return { scroll: el.scrollTop, gap: header.getBoundingClientRect().top - el.getBoundingClientRect().top - el.clientTop };
  };
  await dialog.evaluate(el => { el.scrollTop = 0; });
  await waitPaint(page);
  const start = await dialog.evaluate(measure);
  await dialog.evaluate(el => { el.scrollTop = el.scrollHeight; });
  await waitPaint(page);
  const end = await dialog.evaluate(measure);
  phase.drawer_scroll = { start, end };
  await capture(page, output, phase, "UC-03-A-N01", dialog.locator("header"), drawerTitle,
    { drawerOpen: true, preserveScroll: true });
  assert.ok(start.scroll === 0 && end.scroll > 0 && Math.abs(start.gap) <= 1 && Math.abs(end.gap) <= 1);
}

async function runPhase(page, origin, token, output, phase, scope, reset) {
  const { subject } = reset;
  phase.subject = subject;
  phase.entries = [];
  const staffUrl = `${origin}/api/v1/customers/${subject.customer_id}/portfolio-matching`;

  if (phase.id === "phase_1_eligible") {
    phase.stage = "S03.1-eligible:open";
    const row = "S03.1-eligible";
    const { panel, entry } = await enter(page, origin, phase, subject, output, { row });
    await checkSwitch(page, phase, output, entry, reset.extra.other_customer_id);
    const app = await enter(page, origin, phase, subject, output, { row, source: "application" });
    await checkSwitch(page, phase, output, app.entry, reset.extra.other_customer_id);
    const [again] = await Promise.all([getOK(page, staffUrl), button(panel, "查詢").click()]);
    assert.deepEqual(projection(await again.json()), projection(app.body));
    phase.stage = "S03.1-eligible:evaluate";
    const evalRes = await clickAndWaitPost(page, () => button(panel, "重新評估").click(), "/evaluations", 200);
    assert.equal(evalRes.body.state, "eligible");
    assert.equal(evalRes.body.assessment_ref, subject.id);
    Object.assign(recorded(evalRes.res), projection(evalRes.body));
    const heading = panel.getByRole("heading", { name: "符合資格", exact: true });
    await heading.waitFor({ state: "visible" });
    await capture(page, output, phase, "S03.1-eligible", heading, "符合資格");
    const table = panel.getByRole("table", { name: "模型組合比較", exact: true });
    await capture(page, output, phase, "S03.1-eligible", table.locator("caption"), "模型組合比較");
    await capture(page, output, phase, "S03.1-eligible", exactText(panel, noChange), noChange);
    assert.ok(await button(panel, "重新評估").isDisabled());
    phase.unchanged_disabled = true;
    if (scope === "pilot") return;

    phase.stage = "UC-03-A-N01:filter";
    await button(panel, "查看可申辦服務").click();
    const filterNote = exactText(panel, "僅列出符合資格且目前可訂閱的組合。最終選擇由會員在網站決定，選擇時會再次驗證。");
    await capture(page, output, phase, "UC-03-A-N01", filterNote, "僅列出符合資格且目前可訂閱的組合。最終選擇由會員在網站決定，選擇時會再次驗證。");

    const names = () => table.locator("tbody tr td:first-child strong").allTextContents();
    phase.filtered = checkSale(evalRes.body, await names(), false);
    phase.stage = "UC-03-A-N01:drawer";
    const dialog = await openDrawer(page, panel);
    const eligibleCell = dialog.getByRole("table", { name: "逐項評估依據" }).locator("tbody td", { hasText: "符合資格 · 符合該次評估規則" }).first();
    await capture(page, output, phase, "UC-03-A-N01", eligibleCell, "符合資格 · 符合該次評估規則", { drawerOpen: true });
    await scrollDrawer(page, dialog, phase, output);
    await closeDrawer(dialog);

    // Member selects model-a so we later verify old choice is invalidated on pause.
    phase.stage = "UC-03-A-N01:member_select";
    await harnessCall(origin, token, "transition", { action: "member_select", portfolio_refs: ["model-a"] });

    const original = await history(page, panel, staffUrl, evalRes.body.evaluation_version);
    phase.stage = "UC-03-A-N01:sales_view";
    await page.goto(`${origin}/admin/?as=${SALES}#/customers/${subject.customer_id}`, { waitUntil: "domcontentloaded" });
    const servicesRegion = page.getByRole("region", { name: "可申辦服務" });
    await servicesRegion.waitFor({ state: "visible" });
    await button(servicesRegion, "查詢可申辦服務").click();
    const availStatus = servicesRegion.getByRole("status").filter({ hasText: "有可申辦的既有組合" });
    await availStatus.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-A-N01", availStatus, "有可申辦的既有組合");
    const salesNote = servicesRegion.getByText("最終選擇由會員在網站決定，業務不能解除限制。", { exact: false });
    await capture(page, output, phase, "UC-03-A-N01", salesNote, "最終選擇由會員在網站決定，業務不能解除限制。");
    assert.equal(await servicesRegion.locator("text=meets_versioned_rules").count(), 0, "sales view must not leak reasons");

    phase.stage = "AUTH-DENIED:switch_sales";
    await enter(page, origin, phase, subject, output);
    await page.getByRole("region", { name: "投資屬性與模型組合匹配" }).waitFor({ state: "visible" });
    const [deniedRes] = await Promise.all([
      page.waitForResponse(r => r.url().includes(`/api/v1/suitability-assessments/${subject.id}`) && r.status() === 403),
      page.locator(".identity select").selectOption(SALES),
    ]);
    assert.equal(deniedRes.status(), 403);
    const deniedText = exactText(page, "此評估不存在或不在你的授權範圍。");
    await deniedText.waitFor({ state: "visible" });
    await capture(page, output, phase, "AUTH-DENIED", deniedText, "此評估不存在或不在你的授權範圍。");
    assert.equal(await page.locator("#matching-title").count(), 0, "matching region must disappear on 403");
    await recordDenial(page, phase);

    phase.stage = "UC-03-A-E01:pause";
    await harnessCall(origin, token, "transition", { action: "pause_model_a" });
    // Changing the hash alone retains the selected sales identity.
    await page.goto("about:blank");
    const paused = await enter(page, origin, phase, subject, output);
    assert.equal(paused.body.evaluation_version, original.evaluation_version);
    assert.ok(await button(panel, "重新評估").isDisabled());
    const modelA = table.locator("tbody tr").filter({ has: exactText(page, "低風險模型") });
    await capture(page, output, phase, "UC-03-A-E01", exactText(modelA, "目前不可訂閱"), "目前不可訂閱");
    await button(panel, "查看可申辦服務").click();
    await capture(page, output, phase, "UC-03-A-E01", exactText(table, "平衡模型"), "平衡模型");
    const filtered = checkSale(paused.body, await names(), true);
    const pausedDialog = await openDrawer(page, panel);
    const basisRows = pausedDialog.getByRole("table", { name: "逐項評估依據" }).locator("tbody tr");
    const modelBRow = basisRows.filter({ has: exactText(page, "model-b") }).first();
    const modelBRef = modelBRow.locator("th div", { hasText: /^model-b$/ }).first();
    await capture(page, output, phase, "UC-03-A-E01", modelBRef, "model-b", { drawerOpen: true });
    const modelBStatus = modelBRow.locator("td", { hasText: "符合資格 · 符合該次評估規則" }).first();
    await capture(page, output, phase, "UC-03-A-E01", modelBStatus, "符合資格 · 符合該次評估規則", { drawerOpen: true });
    await closeDrawer(pausedDialog);
    const reread = await history(page, panel, staffUrl, original.evaluation_version);
    assert.deepEqual(reread, original);
    phase.pause = { stale: paused.body.stale, filtered, version: original.evaluation_version,
      before: sha256(JSON.stringify(original)), after: sha256(JSON.stringify(reread)) };

    phase.stage = "UC-03-A-E01:verify_old_handoff_invalidated";
    const handoffCheck = await harnessCall(origin, token, "transition", {
      action: "verify_old_handoff_invalidated",
      check_select_paused: true,
    });
    assert.ok(handoffCheck.old_handoff_id, "old_handoff_id required");
    assert.equal(handoffCheck.member_handoff_id, null, "old member handoff must be cleared after pause");
    assert.deepEqual(handoffCheck.member_candidates, ["model-b"], "only model-b may remain selectable");
    assert.equal(handoffCheck.checkout_status, 409, "checkout with old handoff must return 409");
    assert.equal(handoffCheck.checkout_code, "match_handoff_unavailable");
    assert.equal(handoffCheck.select_paused_status, 409, "re-selecting paused model-a must return 409");
    assert.equal(handoffCheck.select_paused_code, "matching_selection_ineligible");
    const selected = await harnessCall(origin, token, "transition", { action: "member_select", portfolio_refs: ["model-b"] });
    assert.ok(selected.handoff_id && selected.handoff_id !== handoffCheck.old_handoff_id);
    assert.equal(selected.status, 200);
    return;
  }

  if (phase.id === "phase_2_missing_data") {
    phase.stage = "S03.2-clarifiable:open";
    const { panel } = await enter(page, origin, phase, subject, output);
    const dialog = await openDrawer(page, panel);
    const clarifiable = dialog.getByRole("status").filter({ hasText: "可釐清" }).first();
    await clarifiable.waitFor({ state: "visible" });
    await capture(page, output, phase, "S03.2-clarifiable", clarifiable, "可釐清", { drawerOpen: true });
    const reqPair = dialog.getByRole("table", { name: "逐項評估依據" }).getByText("投資期限：要求 至少 12 個月／客戶 尚未回答", { exact: false }).first();
    await capture(page, output, phase, "S03.2-clarifiable", reqPair, "投資期限：要求 至少 12 個月／客戶 尚未回答", { drawerOpen: true });
    const missingReason = dialog.getByRole("table", { name: "逐項評估依據" }).locator("tbody td", { hasText: "需釐清 · 客戶尚未提供投資期限" }).first();
    await capture(page, output, phase, "UC-03-A-E02", missingReason, "需釐清 · 客戶尚未提供投資期限", { drawerOpen: true });
    await closeDrawer(dialog);

    phase.stage = "UC-03-A-E02:request_clarification";
    await clickAndWaitPost(page, () => button(panel, "請求釐清").click(), "/evaluations", 200);
    const clarNote = exactText(panel, "已登記釐清。");
    await capture(page, output, phase, "UC-03-A-E02", clarNote, "已登記釐清。");

    phase.stage = "UC-03-A-E02:provide_and_re_evaluate";
    await replaceAndEvaluate(page, origin, token, output, phase, "UC-03-A-E02", "provide_horizon", "eligible");
    const eligHeading = panel.getByRole("heading", { name: "符合資格", exact: true });
    await capture(page, output, phase, "UC-03-A-E02", eligHeading, "符合資格");
    return;
  }

  if (phase.id === "phase_3_no_match") {
    phase.stage = "S03.1-no_match:open";
    const { panel } = await enter(page, origin, phase, subject, output);
    const nmHeading = panel.getByRole("heading", { name: "目前無可提供的合適組合", exact: true });
    await nmHeading.waitFor({ state: "visible" });
    await capture(page, output, phase, "S03.1-no_match", nmHeading, "目前無可提供的合適組合");
    const reasonDist = panel.getByText("無匹配原因 投資期限短於模型要求 1 人", { exact: false });
    await reasonDist.waitFor({ state: "visible" });
    await capture(page, output, phase, "S03.1-no_match", reasonDist, "無匹配原因 投資期限短於模型要求 1 人");

    phase.stage = "S03.2-rule_conflict:explain";
    let dialog = await openDrawer(page, panel);
    await submitJudgement(page, dialog, "explain", "合成說明不可覆蓋硬性限制");
    await dialog.waitFor({ state: "detached" });
    dialog = await openDrawer(page, panel);
    const conflictNote = dialog.getByRole("status").filter({ hasText: "判斷與規則衝突" }).first();
    await conflictNote.waitFor({ state: "visible" });
    await capture(page, output, phase, "S03.2-rule_conflict", conflictNote, "判斷與規則衝突", { drawerOpen: true });

    phase.stage = "UC-03-B-E01:propose_rule_review";
    await submitJudgement(page, dialog, "propose_rule_review", "合成規則檢討需求");
    const savedRuleReview = panel.getByRole("status").filter({ hasText: "已保存：提出產品或規則檢討。規則結果與契約不變。" }).first();
    await savedRuleReview.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-B-E01", savedRuleReview, "已保存：提出產品或規則檢討。規則結果與契約不變。");

    phase.stage = "S03.2-waiting_customer:open_correction";
    await harnessCall(origin, token, "transition", { action: "open_website_correction" });
    await refreshMatching(page, panel, staffUrl);
    dialog = await openDrawer(page, panel);
    const waiting = dialog.getByRole("status").filter({ hasText: "等待客戶" }).first();
    await waiting.waitFor({ state: "visible" });
    await capture(page, output, phase, "S03.2-waiting_customer", waiting, "等待客戶", { drawerOpen: true });
    const corrItem = dialog.getByText("項目 answers_version · 客戶尚未回覆", { exact: false }).first();
    await capture(page, output, phase, "S03.2-waiting_customer", corrItem, "項目 answers_version · 客戶尚未回覆", { drawerOpen: true });
    await closeDrawer(dialog);

    phase.stage = "UC-03-B-N01:customer_reply";
    await harnessCall(origin, token, "transition", { action: "customer_reply_correction" });
    await refreshMatching(page, panel, staffUrl);
    dialog = await openDrawer(page, panel);
    const replied = dialog.getByRole("status").filter({ hasText: "已回覆待重評" }).first();
    await replied.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-B-N01", replied, "已回覆待重評", { drawerOpen: true });
    await closeDrawer(dialog);

    phase.stage = "UC-03-B-N01:re_evaluate_confirm_no_match";
    await replaceAndEvaluate(page, origin, token, output, phase, "UC-03-B-N01", "assess_still_short", "no_match");
    await capture(page, output, phase, "UC-03-B-N01", nmHeading, "目前無可提供的合適組合");
    dialog = await openDrawer(page, panel);
    await submitJudgement(page, dialog, "confirm_no_match", "確認新資料後仍無合適組合");
    await dialog.waitFor({ state: "detached" });
    dialog = await openDrawer(page, panel);
    const confirmed = dialog.getByRole("status").filter({ hasText: "已確認無可提供方案" }).first();
    await confirmed.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-B-N01", confirmed, "已確認無可提供方案", { drawerOpen: true });
    await closeDrawer(dialog);
    return;
  }

  if (phase.id === "phase_4_source_failure") {
    phase.stage = "UC-03-B-E02:report_source_failure";
    const { panel } = await enter(page, origin, phase, subject, output);
    await panel.getByRole("heading", { name: "目前無可提供的合適組合", exact: true }).waitFor({ state: "visible" });
    const dialog = await openDrawer(page, panel);
    await submitJudgement(page, dialog, "report_source_failure", "合成空型錄同步失敗");
    const unavailHeading = panel.getByRole("heading", { name: "暫時無法評估 · 型錄或固定方案來源暫不可用", exact: true });
    await unavailHeading.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-B-E02", unavailHeading, "暫時無法評估 · 型錄或固定方案來源暫不可用");
    const zeroDenom = panel.getByText("0／0", { exact: false }).first();
    await zeroDenom.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-B-E02", zeroDenom, "0／0");

    phase.stage = "S03.1-source_unavailable:timeout";
    await harnessCall(origin, token, "transition", { action: "set_source_timeout", enabled: true });
    const [failRes] = await Promise.all([
      page.waitForResponse(r => r.url() === staffUrl && r.request().method() === "GET"),
      button(panel, "重新整理").click(),
    ]);
    assert.equal(failRes.status(), 503);
    const failedPanel = panel.locator('[data-state="failed"]');
    await failedPanel.waitFor({ state: "visible" });
    await capture(page, output, phase, "S03.1-source_unavailable", failedPanel.getByRole("heading", { name: "暫時無法評估", exact: true }), "暫時無法評估");
    await capture(page, output, phase, "S03.1-source_unavailable", failedPanel.getByText("此區資料無法取得", { exact: false }), "此區資料無法取得");
    await capture(page, output, phase, "S03.1-source_unavailable", failedPanel.getByText("舊結果已過期，不可供新申辦", { exact: false }), "舊結果已過期，不可供新申辦");

    phase.stage = "UC-03-B-E02:restore_and_evaluate";
    await harnessCall(origin, token, "transition", { action: "restore_catalog" });
    const [reloadRes] = await Promise.all([
      page.waitForResponse(r => r.url() === staffUrl && r.request().method() === "GET"),
      button(panel, "重新載入").click(),
    ]);
    assert.equal(reloadRes.status(), 200);
    await clickAndWaitPost(page, () => button(panel, "重新評估").click(), "/evaluations", 200);
    const recoveredRate = panel.getByText("100%（1／1）", { exact: false }).first();
    await recoveredRate.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-B-E02", recoveredRate, "100%（1／1）");
    return;
  }

  if (phase.id === "phase_5_impact") {
    phase.stage = "S03.2-existing_service_pending:raise_risk";
    const { panel, body: beforeImpact } = await enter(page, origin, phase, subject, output);
    await harnessCall(origin, token, "transition", { action: "raise_model_b_risk" });
    await waitPaint(page);
    phase.before_refresh = { writes: phase.writes.length, disabled: await button(panel, "重新評估").isDisabled(),
      request_index: phase.requests.length };
    assert.equal(phase.before_refresh.writes, 0);
    assert.equal(phase.before_refresh.disabled, true);
    const changed = await refreshMatching(page, panel, staffUrl);
    assert.equal(changed.stale, true);
    const staleHeading = panel.getByRole("heading", { name: "結果已過期", exact: true });
    await capture(page, output, phase, "S03.1-stale", staleHeading, "結果已過期");
    const staleNote = "此結果不可供新申辦，請先核對目前評估。";
    await capture(page, output, phase, "S03.1-stale", exactText(panel, staleNote), staleNote);
    assert.ok(await button(panel, "重新評估").isEnabled());
    const ev2 = await clickAndWaitPost(page, () => button(panel, "重新評估").click(), "/evaluations", 200);
    assert.equal(ev2.body.evaluation_version, beforeImpact.evaluation_version + 1);
    const impactBtn = button(panel, "查詢受影響契約");
    await impactBtn.waitFor({ state: "visible" });
    const [impactRes] = await Promise.all([
      page.waitForResponse(r => r.url().includes("/contract-impact") && r.request().method() === "GET"),
      impactBtn.click(),
    ]);
    assert.equal(impactRes.status(), 200);
    const pendingLine = panel.getByRole("status").filter({ hasText: "既有服務待決" }).first();
    await pendingLine.waitFor({ state: "visible" });
    await capture(page, output, phase, "S03.2-existing_service_pending", pendingLine, "既有服務待決");
    await capture(page, output, phase, "S03.2-existing_service_pending", pendingLine, "受影響契約 1 件");

    phase.stage = "UC-03-C-N01:propose_handling";
    const beforeSnap = await harnessCall(origin, token, "transition", { action: "snapshot_contracts", label: "before_proposal" });
    const form = panel.getByRole("form", { name: "既有服務處理建議" });
    await form.waitFor({ state: "visible" });
    const impactData = await impactRes.json();
    const affectedId = impactData.affected_contracts.items[0].id;
    await form.getByLabel(/^契約/).selectOption(affectedId);
    await form.getByLabel(/^建議處理/).selectOption("continue");
    await form.getByLabel("建議理由").fill("合成續行原服務建議");
    await clickAndWaitPost(page, () => button(form, "提出處理建議").click(), "/clarification", 200);
    const savedHandling = panel.getByRole("status").filter({ hasText: "已保存：既有服務處理建議。規則結果與契約不變。" }).first();
    await savedHandling.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-N01", savedHandling, "已保存：既有服務處理建議。規則結果與契約不變。");

    phase.stage = "UC-03-C-N01:history";
    const prior = await history(page, panel, staffUrl, beforeImpact.evaluation_version);
    const basis = beforeImpact.candidates.map(({ sale_status, ...row }) => row);
    assert.deepEqual(prior.candidates, basis);
    phase.history = { version: prior.evaluation_version, before: sha256(JSON.stringify(basis)),
      after: sha256(JSON.stringify(prior.candidates)) };
    const histHeading = panel.getByRole("heading", { name: "歷史評估 · 唯讀", exact: true });
    await histHeading.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-N01", histHeading, "歷史評估 · 唯讀");

    phase.stage = "UC-03-C-N01:contract_operator_work_item";
    const [workRes] = await Promise.all([
      page.waitForResponse(r => r.url().includes("/api/v1/work-items") && r.request().method() === "GET"),
      page.goto(`${origin}/admin/?as=contract-operator#/work`, { waitUntil: "domcontentloaded" }),
    ]);
    assert.equal(workRes.status(), 200, `work-items GET expected 200, got ${workRes.status()}`);
    const workArticle = page.locator(`article.work-item[id="matching-handling:${affectedId}"]`);
    await workArticle.waitFor({ state: "visible" });
    const workTitle = workArticle.getByRole("heading", { level: 3 }).locator("button", { hasText: "契約處理建議・續行原服務" }).first();
    await capture(page, output, phase, "UC-03-C-N01", workTitle, "契約處理建議・續行原服務");
    const workReason = workArticle.locator("dd", { hasText: "合成續行原服務建議" }).first();
    await capture(page, output, phase, "UC-03-C-N01", workReason, "合成續行原服務建議");

    phase.stage = "UC-03-C-N01:verify_unchanged_contracts";
    const afterSnap = await harnessCall(origin, token, "transition", { action: "snapshot_contracts", label: "after_proposal" });
    assert.ok(beforeSnap.contracts.length > 0, "expected contracts before proposal");
    assert.ok(beforeSnap.entitlements.length > 0, "expected entitlements before proposal");
    assert.deepEqual(afterSnap.contracts, beforeSnap.contracts, "contracts must not change after handling proposal");
    assert.deepEqual(afterSnap.entitlements, beforeSnap.entitlements, "entitlements must not change after handling proposal");
    assert.ok(
      afterSnap.contract_work_items.some(
        item => item.work_item_id === `matching-handling:${affectedId}`
          && item.title.includes("續行原服務")
          && item.reason.includes("合成續行原服務建議"),
      ),
      "contract-operator must receive matching-handling work item",
    );
    assert.deepEqual(afterSnap.non_contract_operator_handling_items, [], "handling item must not leak to other roles");
    return;
  }

  if (phase.id === "phase_6_upgrade_denied") {
    phase.stage = "UC-03-C-E02:open";
    const { panel } = await enter(page, origin, phase, subject, output);
    const dialog = await openDrawer(page, panel);
    const deniedSummary = dialog.getByText("無匹配 · 適合度未通過，停止推薦", { exact: false }).first();
    await deniedSummary.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-E02", deniedSummary, "無匹配 · 適合度未通過，停止推薦", { drawerOpen: true });
    const deniedServices = dialog.locator("dt", { hasText: "不合適的服務" }).first();
    await deniedServices.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-E02", deniedServices, "不合適的服務", { drawerOpen: true });
    const deniedServiceValue = dialog.locator("dl div").filter({ has: page.locator("dt", { hasText: "不合適的服務" }) }).locator("dd").first();
    await deniedServiceValue.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-E02", deniedServiceValue, "leveraged_fx", { drawerOpen: true });
    await closeDrawer(dialog);

    phase.stage = "UC-03-C-E02:contract_impact";
    const impactBtn = button(panel, "查詢受影響契約");
    await impactBtn.waitFor({ state: "visible" });
    const [impactRes] = await Promise.all([
      page.waitForResponse(r => r.url().includes("/contract-impact") && r.request().method() === "GET"),
      impactBtn.click(),
    ]);
    assert.equal(impactRes.status(), 200, `contract-impact GET expected 200, got ${impactRes.status()}`);
    const impactData = await impactRes.json();
    assert.equal(impactData.status, "known");
    assert.equal(impactData.other_contracts.count, 1);
    assert.equal(impactData.other_contracts.items[0].status, "effective");
    assert.ok(impactData.other_contracts.items[0].service_codes.includes("RESEARCH_ACCESS"));
    assert.equal(impactData.upgrade_requests.count, 1);
    assert.equal(impactData.upgrade_requests.items[0].portfolios[0].follow_up, "upgrade_not_supported");

    const upgradeFollowUp = panel.getByRole("table", { name: /^升級申辦/ }).locator("tbody td", { hasText: "升級申辦不符合，原契約另行判斷" }).first();
    await upgradeFollowUp.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-E02", upgradeFollowUp, "升級申辦不符合，原契約另行判斷");
    const otherContractNote = panel.getByText("未使用模型的契約 1 件，依原契約條件另行判斷。", { exact: true }).first();
    await otherContractNote.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-E02", otherContractNote, "未使用模型的契約 1 件，依原契約條件另行判斷。");
    const otherContractItem = panel.locator("li", { hasText: "生效中 · RESEARCH_ACCESS" }).first();
    await otherContractItem.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-E02", otherContractItem, "生效中 · RESEARCH_ACCESS");
    return;
  }

  if (phase.id === "phase_7_overdue") {
    phase.stage = "UC-03-C-E01:advance_and_tick";
    const { panel } = await enter(page, origin, phase, subject, output);
    await harnessCall(origin, token, "transition", { action: "advance_overdue" });
    const overdueTick = await harnessCall(origin, token, "transition", { action: "run_overdue_tick" });
    assert.equal(overdueTick.overdue_notices_status, 200);
    assert.equal(overdueTick.member_overdue_notices_status, 200);
    assert.equal(overdueTick.overdue_notice_count, 1);
    assert.equal(overdueTick.notice_state, "sent");
    assert.equal(overdueTick.suspended_scope, "new_matching_recommendations");
    assert.ok(overdueTick.continuing_services.includes("RESEARCH_ACCESS"));
    assert.equal(overdueTick.policy_status, "TBD");
    assert.equal(overdueTick.member_handoff_id, null);
    assert.equal(overdueTick.old_handoff_checkout_status, 409);
    assert.equal(overdueTick.old_handoff_checkout_code, "match_handoff_unavailable");

    const [ovRes] = await Promise.all([
      page.waitForResponse(r => r.url() === staffUrl && r.request().method() === "GET"),
      button(panel, "重新整理").click(),
    ]);
    assert.equal(ovRes.status(), 200);
    const dialog = await openDrawer(page, panel);
    const ovReason = dialog.getByText("需釐清 · 投資屬性已到期或資料不足", { exact: false }).first();
    await ovReason.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-E01", ovReason, "需釐清 · 投資屬性已到期或資料不足", { drawerOpen: true });
    await closeDrawer(dialog);
    const ovMetric = panel.getByText("逾期未重評 1", { exact: false }).first();
    await ovMetric.waitFor({ state: "visible" });
    await capture(page, output, phase, "UC-03-C-E01", ovMetric, "逾期未重評 1");

    phase.stage = "UC-03-C-E01:renew_and_re_evaluate";
    const renewed = await replaceAndEvaluate(page, origin, token, output, phase, "UC-03-C-E01", "renew_overdue_profile", "eligible");
    const sortedHistory = [...renewed.body.history].sort((a, b) => a.evaluation_version - b.evaluation_version);
    for (let i = 1; i < sortedHistory.length; i++) {
      assert.ok(
        Date.parse(sortedHistory[i].evaluated_at) >= Date.parse(sortedHistory[i - 1].evaluated_at),
        `history timestamps must be monotonic: ${JSON.stringify(sortedHistory)}`,
      );
    }
    const eligHeading = panel.getByRole("heading", { name: "符合資格", exact: true });
    await capture(page, output, phase, "UC-03-C-E01", eligHeading, "符合資格");
    const postRenewal = await harnessCall(origin, token, "transition", {
      action: "verify_old_handoff_invalidated",
      target: "post_renewal_handoff_check",
    });
    assert.equal(postRenewal.member_handoff_id, null, "renewal must not resurrect old handoff");
    assert.equal(postRenewal.checkout_status, 409);
    assert.equal(postRenewal.checkout_code, "match_handoff_unavailable");
    return;
  }

  if (phase.id === "phase_8_recovery_unknown") {
    await recoverBoth(page, origin, token, output, phase);
  }
}

const replayHint = "目前資料無法確認原請求結果。若原請求未送達，重播將執行原操作。";
const historicalHint = "以送出時的版本核對收據，不會套用到新評估。";
const confirmedReceipt = "已核對原命令收據（確認無可提供方案），未再次執行。";
const savedJudgement = "已保存：確認無可提供方案。規則結果與契約不變。";

async function recoverBoth(page, origin, token, output, phase) {
  const { subject, writes } = phase;
  const staff = staffPath(origin, subject);
  const url = staff + "/clarification";
  const panel = panelOf(page);
  const transition = (action, extra = {}) => harnessCall(origin, token, "transition", { action, ...extra });
  const shot = (locator, text) => capture(page, output, phase, "RECOVERY-UNKNOWN", locator, text);
  const replayButton = button(panel, "以原鍵重播");
  const stored = () => page.evaluate(() => Object.keys(sessionStorage)
    .filter(k => k.includes("portfolio-matching:v1")).map(k => JSON.parse(sessionStorage.getItem(k)).key).sort());
  const pending = async (key, other) => {
    await replayButton.waitFor();
    const content = await panel.innerText();
    assert.ok(content.includes(key));
    if (other) assert.ok(!content.includes(other));
  };

  async function lose(target, reason) {
    const { body } = await enter(page, origin, phase, target, output);
    assert.equal(body.state, "no_match");
    assert.equal(await replayButton.count(), 0);
    assert.equal(await panel.locator('[data-state="unknown"]').count(), 0);
    const dialog = await openDrawer(page, panel);
    await dialog.getByLabel("判斷結論").selectOption("confirm_no_match");
    await dialog.getByLabel("理由與依據").fill(reason);
    await transition("checkpoint");
    let lost;
    await page.route(url, async route => {
      const req = route.request();
      if (req.method() !== "POST") return route.continue();
      const fetched = await route.fetch({ maxRedirects: 0 });
      const receipt = await fetched.json();
      lost = {
        url: req.url(), match: req.headers()["if-match"], key: req.headers()["idempotency-key"], body: req.postData(),
        upstream_status: fetched.status(), upstream_replayed: fetched.headers()["idempotency-replayed"],
        evaluation_version: receipt.evaluation_version, version: receipt.version,
      };
      await route.abort("failed");
    }, { times: 1 });
    const [failed] = await Promise.all([
      page.waitForEvent("requestfailed", { predicate: r => r.url() === url && r.method() === "POST" }),
      dialog.locator('form button[type="submit"]').click(),
    ]);
    lost.failure = failed.failure().errorText;
    assert.equal(lost.match, '"' + body.version + '"');
    assert.equal(lost.version, body.version + 1);
    assert.equal(lost.evaluation_version, body.evaluation_version);
    await shot(panel.locator('[data-state="unknown"]').getByRole("heading", { name: "結果未知", exact: true }), "結果未知");
    await transition("checkpoint");
    const [read] = await Promise.all([getOK(page, staff), button(panel, "查詢原筆").click()]);
    const current = await read.json();
    assert.equal(current.assessment_ref, target.id);
    assert.equal(current.version, lost.version);
    await pending(lost.key, writes.length > 1 ? writes[0].key : null);
    await shot(panel.getByText(replayHint, { exact: false }), replayHint);
    return { lost, current, originalPost: writes.at(-1) };
  }

  async function replay(item, count, notice) {
    const { res, body } = await clickAndWaitPost(page, () => replayButton.click(), "/clarification");
    const req = res.request();
    const check = {
      auth_revoked_post_count: count, lost: item.lost,
      replay: { url: req.url(), match: req.headers()["if-match"], key: req.headers()["idempotency-key"],
        body: req.postData(), status: res.status(), replayed: res.headers()["idempotency-replayed"],
        evaluation_version: body.evaluation_version, version: body.version },
    };
    assert.equal(body.customer_id, subject.customer_id);
    assert.equal(body.evaluation_version, item.lost.evaluation_version);
    assert.equal(body.version, item.lost.version);
    verifyReplayContract(check, [item.originalPost, writes.at(-1)]);
    await shot(panel.getByRole("status").filter({ hasText: notice }), notice);
    return check;
  }

  const original = await lose(subject, "合成未知結果原鍵重播");
  const { replacement } = await transition("second_no_match");
  const newer = await lose(replacement, "合成新版未知結果原鍵重播");
  const keys = [original.lost.key, newer.lost.key].sort();
  assert.notEqual(keys[0], keys[1]);
  assert.deepEqual(await stored(), keys);

  await transition("set_revoke_reviewer", { revoked: true });
  const before = writes.length;
  const [denied] = await Promise.all([
    page.waitForResponse(r => r.url() === staff && r.request().method() === "GET"), replayButton.click(),
  ]);
  assert.equal(denied.status(), 403);
  const refusal = panel.locator('[data-state="denied"]');
  const reference = denied.headers()["x-correlation-id"];
  assert.ok(reference);
  await shot(refusal.getByRole("heading"), "無權限或找不到評估");
  await shot(refusal.locator("p"), "參考代碼：");
  assert.equal(phase.shots.at(-1).actual, `請洽授權人員接手。參考代碼：${reference}`);
  await assertNoActions(panel);
  assert.equal(await panel.locator('[data-state="unknown"], textarea, #evaluation-facts-title').count(), 0);
  assert.equal(await page.locator("dialog.matching-clarification[open]").count(), 0);
  await recordDenial(page, phase, [replacement.id, ...keys, "合成未知結果原鍵重播", "合成新版未知結果原鍵重播"]);
  const hidden = await panel.innerText();
  for (const value of [...keys, "合成未知結果原鍵重播", "合成新版未知結果原鍵重播", "以原鍵重播", "歷次評估"]) {
    assert.ok(!hidden.includes(value));
  }
  await transition("set_revoke_reviewer", { revoked: false });
  const count = writes.length - before;
  assert.equal(count, 0);
  await enter(page, origin, phase, replacement, output, { source: "reload" });
  await pending(newer.lost.key, original.lost.key);
  phase.pending_keys = [await stored()];
  phase.replay_check = await replay(newer, count, savedJudgement);
  phase.pending_keys.push(await stored());
  assert.deepEqual(phase.pending_keys[1], [original.lost.key]);

  // A now resolves to B's current workspace. Only the authorized A history permits recovery.
  await enter(page, origin, phase, subject, output, { previous: original.current });
  await enter(page, origin, phase, subject, output, { source: "reload", previous: original.current });
  await pending(original.lost.key, newer.lost.key);
  await shot(panel.getByText(historicalHint, { exact: false }), historicalHint);
  phase.original_replay = await replay(original, count, confirmedReceipt);
  phase.pending_keys.push(await stored());
  assert.deepEqual(phase.pending_keys, [keys, [original.lost.key], []]);
  assert.equal(await page.evaluate(() => sessionStorage.length), 0);
  assert.equal(writes.length, 4);
  await transition("checkpoint");
}

export function checkBinding(binding) {
  assert.equal(binding.product_sha, "ec5beb8e535639738e1f5df523523993758eb2ae");
  assert.match(binding.tool_sha, /^[a-f0-9]{40}$/);
  assert.notEqual(binding.product_sha, binding.tool_sha);
  assert.match(binding.run_id, /^ci-[1-9][0-9]*-[1-9][0-9]*$/);
  assert.equal(binding.run_id.split("-")[2], binding.attempt);
  assert.ok(Object.hasOwn(BRANDS, binding.channel));
  assert.ok(["full", "pilot"].includes(binding.scope));
}

export function checkShots(manifest, phase, scope, read) {
  assert.equal(Object.keys(manifest).length, 19);
  const rows = Object.entries(manifest).filter(([row, spec]) =>
    spec.phase === phase.id && (scope !== "pilot" || row === "S03.1-eligible"));
  assert.ok(rows.length, "unexpected phase " + phase.id);
  assert.equal(phase.shots.length, rows.reduce((n, [, spec]) => n + spec.assertions.length, 0));
  for (const [index, shot] of phase.shots.entries()) {
    assert.equal(shot.file, `${phase.id}-${shot.row_id}-${index}.png`, "wrong screenshot sequence");
  }
  for (const [row, spec] of rows) {
    const shots = phase.shots.filter(s => s.row_id === row);
    assert.deepEqual(shots.map(s => s.expected), spec.assertions, row + " screenshot order");
    for (const shot of shots) {
      const drawerOpen = spec.drawer_assertions.includes(shot.expected);
      assert.equal(shot.drawer_open, drawerOpen, shot.file);
      assert.equal(shot.root_inert, drawerOpen, shot.file);
      checkTarget(shot, shot.expected, 1440, 900, { drawerOpen });
      assert.equal(shot.lang, "zh-Hant");
      assert.equal(sha256(read(shot.file)), shot.sha256);
    }
  }
}

async function main() {
  const [origin, output] = process.argv.slice(2);
  const { binding, token, manifest } = JSON.parse(readFileSync(0, "utf8"));
  checkBinding(binding);
  const { chromium } = createRequire(resolve("apps/admin/package.json"))("playwright");
  const browser = await chromium.launch({
    channel: binding.channel,
    headless: false,
    args: ["--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"],
  });
  const trace = {
    binding,
    platform: process.platform,
    os_version: release(),
    headed: true,
    browser: {},
    phases: [],
  };
  const phaseIds = binding.scope === "pilot" ? ["phase_1_eligible"] : PHASE_ORDER;
  try {
    for (const phaseId of phaseIds) {
      const context = await browser.newContext({
        viewport: VIEWPORT,
        locale: "zh-TW",
        timezoneId: "Asia/Taipei",
        serviceWorkers: "block",
        acceptDownloads: false,
      });
      const page = await context.newPage();
      page.setDefaultTimeout(20000);
      const phase = {
        id: phaseId,
        result: "failed",
        stage: "init",
        readiness_checked: false,
        writes: [],
        requests: [],
        shots: [],
        errors: [],
      };
      trace.phases.push(phase);
      const recorder = recordWrites(page, phase.writes, phase.requests);
      page.on("pageerror", err => phase.errors.push(String(err)));
      await page.route("**/*", route => {
        const url = new URL(route.request().url());
        if (url.origin !== origin) return route.abort();
        if (url.pathname.startsWith("/__harness/")) return route.abort();
        if (
          url.pathname.startsWith("/admin/")
          || url.pathname.startsWith("/api/v1/")
          || url.pathname.startsWith("/health/")
          || url.pathname === "/internal/platform/dev-identities"
        ) {
          return route.continue();
        }
        return route.abort();
      });
      try {
        phase.stage = "reset";
        const reset = await harnessCall(origin, token, "reset", { phase_id: phaseId });
        phase.stage = "wait_ready";
        await waitReady(origin, binding);
        phase.readiness_checked = true;
        await runPhase(page, origin, token, output, phase, binding.scope, reset);
        await page.waitForLoadState("networkidle", { timeout: 5000 }).catch(() => {});
        await recorder.waitSettled(5000);
        if (!trace.browser.version) {
          const info = await page.evaluate(async brand => ({
            brand,
            version: (await Reflect.get(navigator, "userAgentData")?.getHighEntropyValues(["fullVersionList"]))
              ?.fullVersionList?.find(item => item.brand === brand)?.version ?? "",
            viewport: [innerWidth, innerHeight],
            locale: navigator.language,
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
            lang: document.documentElement.lang,
          }), BRANDS[binding.channel]);
          trace.browser = info;
        }
        assert.equal(phase.errors.length, 0, `page errors: ${phase.errors.join("; ")}`);
        checkShots(manifest, phase, binding.scope, file => readFileSync(join(output, file)));
        phase.result = "passed";
        delete phase.stage;
      } catch (err) {
        phase.result = "failed";
        phase.first_failed_step = phase.stage;
        phase.error = String(err?.message ?? err);
        const failFile = `${phaseId}-failure.png`;
        try {
          const bytes = await page.screenshot({ path: join(output, failFile), animations: "disabled" });
          phase.failure_screenshot = { file: failFile, sha256: sha256(bytes) };
        } catch {
          // Best-effort failure capture.
        }
        console.error(`[FAIL] ${phaseId} @ ${phase.first_failed_step}: ${phase.error}`);
        process.exitCode = 1;
      } finally {
        await recorder.waitSettled(2000);
        await context.close();
        writeFileSync(join(output, "receipt.json"), JSON.stringify(trace, null, 2));
      }
    }
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  await main().catch(err => {
    console.error(`S03 collector fatal: ${err?.stack ?? err}`);
    process.exitCode = 2;
  });
}
