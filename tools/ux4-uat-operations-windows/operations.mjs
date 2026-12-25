// Hosted Windows Edge UI operations collector for UX4-UAT-DEV-7.
// Pure helpers are exported for offline node:test on Linux without Playwright.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, renameSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

export const SCHEMA = "UX4-UAT-Operations-Windows/1";
export const EXPECTED_PRODUCT_SHA = "7253c90065bbc2c5591360c4e25bb14255fe3efa";
export const EXPECTED_TOOL_SHA = "6d0f8743eeb086827dec7559f3f8f829a19edeec";
export const EXPECTED_UAT_PR = 120;

const STATES = ["entry", "normal", "exception", "return", "recovered"];
export const SCOPES = {
  uc01: STATES.map(state => `UC-01.${state}`),
  "uc01-uc07": Array.from({ length: 7 }, (_, i) =>
    STATES.map(state => `UC-${String(i + 1).padStart(2, "0")}.${state}`),
  ).flat(),
};

export const VALID_STATUSES = new Set(["passed", "failed", "not_run"]);
export const VALID_INTERACTION_TYPES = new Set([
  "click",
  "fill",
  "select",
  "keyboard",
  "file_upload",
  "dialog",
]);
export const VALID_DEFECT_CLASSES = new Set(["product", "operation", "environment"]);

export class ProductDefectError extends Error {
  constructor(message, { productCard, productFile, devFixCommit = null, expected = null, actual = null } = {}) {
    super(message);
    this.name = "ProductDefectError";
    this.defectClassification = "product";
    this.productCard = productCard;
    this.productFile = productFile;
    this.devFixCommit = devFixCommit;
    this.expected = expected;
    this.actual = actual;
  }
}

export function normalizeText(text) {
  return String(text ?? "").replace(/\s+/g, " ").trim();
}

export function sanitizeHttpPath(rawUrl) {
  const url = new URL(rawUrl);
  return url.pathname;
}

function sha256Hex(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

function nonEmptyString(value) {
  return typeof value === "string" && value.trim().length > 0;
}

export function validateItemRecord(item, expectedIds, images) {
  const errors = [];
  if (!item || typeof item !== "object") return ["item must be an object"];
  if (!nonEmptyString(item.id) || !expectedIds.has(item.id)) {
    errors.push(`unexpected or missing item id: ${String(item.id)}`);
    return errors;
  }
  const id = item.id;
  if (!VALID_STATUSES.has(item.status)) {
    errors.push(`${id}: invalid status ${String(item.status)}`);
  }
  for (const field of ["frame", "role", "action", "expected", "start_ref"]) {
    if (!nonEmptyString(item[field])) errors.push(`${id}: missing ${field}`);
  }
  if (!Array.isArray(item.ui_interactions)) {
    errors.push(`${id}: ui_interactions must be array`);
  } else {
    for (const [i, step] of item.ui_interactions.entries()) {
      if (!step || !VALID_INTERACTION_TYPES.has(step.type) || !nonEmptyString(step.target)) {
        errors.push(`${id}: invalid ui_interactions[${i}]`);
      }
    }
  }
  if (!Array.isArray(item.assertions)) {
    errors.push(`${id}: assertions must be array`);
  }
  if (!Array.isArray(item.http_responses)) {
    errors.push(`${id}: http_responses must be array`);
  }
  if (!item.original_ids || typeof item.original_ids !== "object" || Array.isArray(item.original_ids)) {
    errors.push(`${id}: original_ids must be object`);
  }
  if (!Array.isArray(item.roles_used)) {
    errors.push(`${id}: roles_used must be array`);
  }
  const shots = item.screenshots || {};
  const checkShot = (ref, slot) => {
    if (!ref || !nonEmptyString(ref.file) || !/^[0-9a-f]{64}$/.test(ref.sha256)) {
      errors.push(`${id}: invalid screenshot ${slot}`);
      return;
    }
    if (images[ref.file] !== ref.sha256) {
      errors.push(`${id}: screenshot ${slot} digest not in images map`);
    }
  };
  if (shots.before != null) checkShot(shots.before, "before");
  if (shots.after != null) checkShot(shots.after, "after");
  if (shots.failure != null) checkShot(shots.failure, "failure");
  for (const [i, extra] of (shots.extra || []).entries()) checkShot(extra, `extra[${i}]`);

  if (item.status === "passed") {
    if (!item.ui_interactions?.length) errors.push(`${id}: passed requires UI interaction`);
    if (!item.assertions?.length || item.assertions.some(a => a?.passed !== true)) {
      errors.push(`${id}: passed requires passing assertions`);
    }
    if (!item.http_responses?.length) errors.push(`${id}: passed requires HTTP response`);
    if (!Object.keys(item.original_ids || {}).length) errors.push(`${id}: passed requires original_ids`);
    if (!item.roles_used?.length) errors.push(`${id}: passed requires roles_used`);
    if (!shots.before || !shots.after) errors.push(`${id}: passed requires before and after screenshots`);
  } else if (item.status === "failed") {
    if (!nonEmptyString(item.first_failure_assertion)) {
      errors.push(`${id}: failed requires first_failure_assertion`);
    }
    if (!VALID_DEFECT_CLASSES.has(item.defect_classification)) {
      errors.push(`${id}: invalid defect_classification`);
    }
    if (item.defect_classification === "product" && !nonEmptyString(item.product_card)) {
      errors.push(`${id}: product defect requires product_card`);
    }
    if (!shots.before && !shots.after && !shots.failure) {
      errors.push(`${id}: failed requires at least one screenshot`);
    }
  } else if (item.status === "not_run") {
    if (!nonEmptyString(item.not_run_reason)) errors.push(`${id}: not_run requires not_run_reason`);
    if (!Array.isArray(item.missing_prerequisites) || !item.missing_prerequisites.length) {
      errors.push(`${id}: not_run requires missing_prerequisites`);
    }
  }
  return errors;
}

export function validateEvidenceBundle(bundle, scope) {
  const errors = [];
  const expected = SCOPES[scope];
  if (!expected) return [`unknown scope: ${scope}`];
  if (bundle?.schema !== SCHEMA) errors.push(`unexpected schema: ${String(bundle?.schema)}`);
  if (bundle?.product_sha !== EXPECTED_PRODUCT_SHA) errors.push("wrong product_sha");
  if (bundle?.tool_sha !== EXPECTED_TOOL_SHA) errors.push("wrong tool_sha");
  if (bundle?.uat_pr !== EXPECTED_UAT_PR) errors.push("wrong uat_pr");
  const expectedSet = new Set(expected);
  const seen = new Set();
  for (const item of bundle?.items || []) {
    if (seen.has(item?.id)) errors.push(`duplicate id: ${item.id}`);
    seen.add(item?.id);
    errors.push(...validateItemRecord(item, expectedSet, bundle?.images || {}));
  }
  for (const id of expected) {
    if (!seen.has(id)) errors.push(`missing id: ${id}`);
  }
  return errors;
}

function resolveRef(records, ref) {
  let value = records;
  for (const part of ref.split(".")) {
    if (value == null) return undefined;
    value = Array.isArray(value) ? value[Number(part)] : value[part];
  }
  return value;
}

function parseCliArgs(argv) {
  const parsed = {};
  for (let i = 0; i < argv.length; i += 2) {
    const key = argv[i];
    const value = argv[i + 1];
    assert.ok(key?.startsWith("--") && value !== undefined, `invalid arg: ${key}`);
    parsed[key.slice(2)] = value;
  }
  return parsed;
}

export async function runBrowserOperations(args) {
  const origin = args.origin;
  const output = resolve(args.output);
  const toolDir = resolve(args["tool-dir"]);
  const repoDir = resolve(args["repo-dir"]);
  const scope = args.scope;
  const candidateSha = args["candidate-sha"];
  const productSha = args["product-sha"];
  const uatPr = Number(args["uat-pr"]);
  const recordsSha256 = args["records-sha256"];

  assert.equal(process.platform, "win32", "Windows runner required");
  assert.equal(candidateSha, EXPECTED_TOOL_SHA, "tool SHA mismatch");
  assert.equal(productSha, EXPECTED_PRODUCT_SHA, "product SHA mismatch");
  assert.equal(uatPr, EXPECTED_UAT_PR, "UAT PR mismatch");
  assert.ok(Object.hasOwn(SCOPES, scope), `unknown scope: ${scope}`);

  const { localOrigin, manualTarget, handoffs } = await import(
    pathToFileURL(join(toolDir, "browser.mjs")).href
  );
  localOrigin(origin);

  const records = JSON.parse(readFileSync(join(repoDir, "records.json"), "utf8"));
  const guide = JSON.parse(readFileSync(join(repoDir, "instructions.json"), "utf8"));
  const _handoffMap = handoffs(records);
  assert.ok(_handoffMap instanceof Map, "handoffs() must return a Map");

  const { chromium } = createRequire(resolve(repoDir, "apps/admin/package.json"))("playwright");

  const evidence = {
    schema: SCHEMA,
    origin,
    platform: process.platform,
    channel: "msedge",
    edge: null,
    viewport: [1440, 900],
    ready: null,
    product_sha: productSha,
    tool_sha: candidateSha,
    uat_pr: uatPr,
    scope,
    records_sha256: recordsSha256,
    outcome: "running",
    images: {},
    items: [],
  };
  const save = () => {
    const dest = join(output, "operations.json");
    writeFileSync(dest + ".tmp", JSON.stringify(evidence, null, 2));
    renameSync(dest + ".tmp", dest);
  };

  let browser;
  let unhealthy = false;
  let currentHttp = null;

  try {
    const readyRes = await fetch(origin + "/health/ready", {
      redirect: "manual",
      signal: AbortSignal.timeout(5000),
    });
    assert.equal(readyRes.status, 200);
    const { status, environment, provider_mode, loaded_modules } = await readyRes.json();
    assert.equal(status, "ready");
    evidence.ready = { environment, provider_mode, loaded_modules };
    assert.deepEqual(evidence.ready, {
      environment: "test",
      provider_mode: "synthetic",
      loaded_modules: 14,
    });

    browser = await chromium.launch({
      channel: "msedge",
      headless: false,
      args: ["--no-proxy-server"],
    });
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      locale: "zh-TW",
      serviceWorkers: "block",
      acceptDownloads: true,
    });
    await context.route("**/*", async route => {
      try {
        const url = new URL(route.request().url());
        assert.ok(url.origin === origin && !url.username && !url.password);
        const response = await route.fetch({ maxRedirects: 0 });
        assert.ok(response.status() < 300 || response.status() >= 400);
        await route.fulfill({ response });
      } catch {
        unhealthy = true;
        await route.abort().catch(() => {});
      }
    });
    await context.routeWebSocket("**/*", socket => socket.close());
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    assert.match(await page.evaluate(() => navigator.userAgent), / Edg\/\d+/);
    await page.goto(origin + "/health/ready");
    evidence.edge = await page.evaluate(async () => {
      const hints = await navigator.userAgentData.getHighEntropyValues(["fullVersionList"]);
      return hints.fullVersionList?.find(entry => entry.brand === "Microsoft Edge")?.version;
    });
    assert.match(evidence.edge, /^\d+\.\d+\.\d+\.\d+$/);
    page.on("pageerror", () => { unhealthy = true; });
    page.on("crash", () => { unhealthy = true; });
    page.on("response", response => {
      if (!currentHttp) return;
      try {
        const url = new URL(response.url());
        if (url.origin === origin && url.pathname.startsWith("/api/")) {
          currentHttp.push({
            method: response.request().method(),
            path: sanitizeHttpPath(response.url()),
            status: response.status(),
          });
        }
      } catch {
        // Ignore unparseable URLs.
      }
    });
    save();

    const captureScreenshot = async filename => {
      assert.ok(!unhealthy && new URL(page.url()).origin === origin, "browser unhealthy or off-origin");
      const png = await page.screenshot({
        mask: [
          page.locator('input[type="password"], input[autocomplete="one-time-code"]'),
          page.getByLabel("資格憑證 ID"),
          page.locator(".m07-panel dl, .m07-panel section, .recovery-detail small"),
          page.locator(".recovery-facts dd:nth-of-type(n+3):nth-of-type(-n+6)"),
          page.locator(".recovery-facts dd:nth-of-type(8), .recovery-facts dd:nth-of-type(9)"),
        ],
      });
      writeFileSync(join(output, filename), png, { flag: "wx" });
      const digest = sha256Hex(png);
      evidence.images[filename] = digest;
      console.log(`Captured ${filename} ${digest}`);
      return { file: filename, sha256: digest };
    };

    const visit = async (role, hashPath) => {
      await page.goto(`${origin}/admin/?as=${encodeURIComponent(role)}#${hashPath}`);
      await page.locator(".identity select").waitFor();
      assert.equal(await page.locator(".identity select").inputValue(), role);
    };

    const runItem = async (id, fn) => {
      const task = guide[id];
      assert.ok(task, `missing guide entry for ${id}`);
      const item = {
        id,
        frame: task.frame,
        role: task.role,
        roles_used: [],
        action: task.action,
        expected: task.expected,
        start_ref: task.start_ref,
        start_value: resolveRef(records, task.start_ref),
        status: "not_run",
        ui_interactions: [],
        assertions: [],
        http_responses: [],
        original_ids: {},
        screenshots: { before: null, after: null, failure: null, extra: [] },
        not_run_reason: null,
        missing_prerequisites: [],
        first_failure_assertion: null,
        defect_classification: null,
        product_card: null,
        product_file: null,
        dev_fix_commit: null,
      };
      const ctx = {
        item,
        page,
        records,
        task,
        handoffMap: _handoffMap,
        target(param) {
          const resolved = manualTarget(task, records, param);
          assert.ok(resolved, `manualTarget returned null for ${id}`);
          return resolved;
        },
        async visit(role, hashPath) {
          if (!item.roles_used.includes(role)) item.roles_used.push(role);
          await visit(role, hashPath);
        },
        interact(type, target, detail = undefined) {
          const step = { type, target };
          if (detail !== undefined) step.detail = detail;
          item.ui_interactions.push(step);
        },
        check(name, condition, expected, actual) {
          const passed = Boolean(condition);
          item.assertions.push({ check: name, passed, expected, actual });
          if (!passed) {
            throw new Error(`Assertion failed [${name}]: expected=${JSON.stringify(expected)} actual=${JSON.stringify(actual)}`);
          }
        },
        async before() {
          item.screenshots.before = await captureScreenshot(`${id}-before.png`);
        },
        async after() {
          item.screenshots.after = await captureScreenshot(`${id}-after.png`);
        },
        async extra(suffix) {
          item.screenshots.extra.push(await captureScreenshot(`${id}-${suffix}.png`));
        },
        setNotRun(reason, prerequisites) {
          item.status = "not_run";
          item.not_run_reason = reason;
          item.missing_prerequisites = prerequisites;
        },
      };

      currentHttp = item.http_responses;
      console.log(`=== START ${id} ===`);
      try {
        await fn(ctx);
        if (item.status !== "not_run") {
          item.status = "passed";
        }
      } catch (err) {
        item.status = "failed";
        const message = err instanceof Error ? err.message : String(err);
        item.first_failure_assertion = message;
        if (err instanceof ProductDefectError) {
          item.defect_classification = "product";
          item.product_card = err.productCard;
          item.product_file = err.productFile;
          item.dev_fix_commit = err.devFixCommit;
          item.assertions.push({
            check: "product_requirement",
            passed: false,
            expected: err.expected ?? task.expected,
            actual: err.actual ?? message,
          });
        } else {
          item.defect_classification = "operation";
        }
        if (!item.screenshots.after && !item.screenshots.failure) {
          item.screenshots.failure = await captureScreenshot(`${id}-fail.png`).catch(() => null);
        }
        console.error(`=== FAILED ${id} (${item.defect_classification}): ${message} ===`);
      } finally {
        currentHttp = null;
        if (!item.roles_used.length && item.status === "not_run") {
          item.roles_used.push(task.role);
        }
        evidence.items.push(item);
        save();
        console.log(`=== END ${id} -> ${item.status} ===`);
      }
    };

    const readDefinitionList = async container => {
      return container.evaluate(el => {
        const result = {};
        const dts = el.querySelectorAll("dt");
        for (const dt of dts) {
          const dd = dt.nextElementSibling;
          if (dd && dd.tagName === "DD") {
            result[dt.textContent.trim()] = dd.textContent.trim();
          }
        }
        return result;
      });
    };

    // ------------------------------------------------------------------ UC-01
    const reg0 = records.registration[0];
    const reg1 = records.registration[1];

    const openCustomerAndRegistration = async (ctx, customerId, registrationId) => {
      await ctx.visit("cms-operator", "/customers");
      await ctx.page.getByRole("heading", { name: "客戶搜尋", exact: true }).waitFor();
      await ctx.page.locator("table caption").filter({ hasText: "授權範圍內的客戶" }).waitFor();
      return { customerId, registrationId };
    };

    const searchAndOpenCustomer = async (ctx, customerId) => {
      const searchInput = ctx.page.getByLabel("客戶編號");
      await searchInput.fill(customerId);
      ctx.interact("fill", "客戶編號", customerId);
      await ctx.page.getByRole("button", { name: "搜尋", exact: true }).click();
      ctx.interact("click", "搜尋");
      const row = ctx.page.locator("tbody tr").filter({ hasText: customerId });
      await row.first().waitFor();
      const rowCount = await row.count();
      await row.first().getByRole("button", { name: "開啟", exact: true }).click();
      ctx.interact("click", "開啟");
      await ctx.page.waitForURL(url => url.hash === `#/customers/${customerId}`);
      await ctx.page.locator(".m01-eyebrow").filter({ hasText: "Customer 360" }).waitFor();
      return rowCount;
    };

    const openRegistrationReceipt = async (ctx, registrationId) => {
      const regInput = ctx.page.getByLabel("LegendFlow 註冊收件 ID");
      await regInput.fill(registrationId);
      ctx.interact("fill", "LegendFlow 註冊收件 ID", registrationId);
      const [regRes] = await Promise.all([
        ctx.page.waitForResponse(res =>
          new URL(res.url()).pathname === `/api/v1/legendflow/registrations/${registrationId}` &&
          res.request().method() === "GET",
        ),
        ctx.page.getByRole("button", { name: "開啟收件", exact: true }).click(),
      ]);
      ctx.interact("click", "開啟收件");
      await ctx.page.locator("#legendflow-receipt-title").waitFor();
      await ctx.page.locator(".m01-detail-list").waitFor();
      return { status: regRes.status(), body: await regRes.json() };
    };

    await runItem("UC-01.entry", async ctx => {
      await openCustomerAndRegistration(ctx, reg0.customer, reg0.registration);
      await ctx.before();
      await searchAndOpenCustomer(ctx, reg0.customer);
      const { status, body } = await openRegistrationReceipt(ctx, reg0.registration);
      ctx.check("registration_get_200", status === 200, 200, status);
      const section = ctx.page.locator('section[aria-labelledby="legendflow-receipt-title"]');
      const headerText = normalizeText(await section.locator("p").first().innerText());
      ctx.check("state_and_version_visible",
        headerText.includes("附件無法讀取") && headerText.includes("來源版次 2"),
        "附件無法讀取 · 來源版次 2", headerText);
      const dl = await readDefinitionList(section.locator(".m01-detail-list"));
      ctx.check("receipt_id_matches", dl["收件 ID"] === reg0.registration, reg0.registration, dl["收件 ID"]);
      ctx.check("customer_id_matches", dl["客戶"] === reg0.customer, reg0.customer, dl["客戶"]);
      ctx.check("questionnaire_version_submitted",
        Boolean(dl["問卷版本"]) && dl["問卷版本"] !== "尚未提交",
        "non-empty version", dl["問卷版本"]);
      ctx.check("questionnaire_hash_sha256",
        /^[0-9a-f]{64}$/.test(dl["問卷雜湊"] || ""),
        "64-hex sha256", dl["問卷雜湊"]);
      const attRow = section.locator("tbody tr").first();
      const attText = normalizeText(await attRow.innerText());
      ctx.check("attachment_unreadable_and_sha256",
        attText.includes("unreadable") && /[0-9a-f]{64}/.test(attText),
        "unreadable + 64-hex sha256", attText);
      ctx.item.original_ids = {
        customer_id: reg0.customer,
        registration_id: reg0.registration,
        event_version: body.event_version,
        answers_version: body.answers_version,
        answer_sha256: body.answer_sha256,
        attachment_sha256: body.attachments?.[0]?.sha256 ?? null,
      };
      await ctx.after();
    });

    await runItem("UC-01.normal", async ctx => {
      await openCustomerAndRegistration(ctx, reg0.customer, reg0.registration);
      await ctx.before();
      const rowCount = await searchAndOpenCustomer(ctx, reg0.customer);
      ctx.check("single_customer_row", rowCount === 1, 1, rowCount);
      const headerLine = normalizeText(await ctx.page.locator("header.m01-panel p").nth(1).innerText());
      ctx.check("customer_active",
        headerLine.includes(reg0.customer) && headerLine.includes("active"),
        `${reg0.customer} · active`, headerLine);
      const profileBtn = ctx.page.locator('article[aria-label="投資 Profile"] button');
      if ((await profileBtn.count()) > 0) {
        await profileBtn.first().click();
        ctx.interact("click", "投資 Profile 查看實際摘要");
      }
      const { status, body } = await openRegistrationReceipt(ctx, reg0.registration);
      ctx.check("registration_get_200", status === 200, 200, status);
      const dl = await readDefinitionList(ctx.page.locator(".m01-detail-list"));
      ctx.check("receipt_customer_consolidation", dl["客戶"] === reg0.customer, reg0.customer, dl["客戶"]);
      ctx.item.original_ids = {
        customer_id: reg0.customer,
        registration_id: reg0.registration,
        customer_rows_found: rowCount,
        event_version: body.event_version,
      };
      await ctx.after();
    });

    await runItem("UC-01.exception", async ctx => {
      await openCustomerAndRegistration(ctx, reg1.customer, reg1.registration);
      await ctx.before();
      const bothVisible =
        (await ctx.page.locator("tbody tr").filter({ hasText: reg0.customer }).count()) === 1 &&
        (await ctx.page.locator("tbody tr").filter({ hasText: reg1.customer }).count()) === 1;
      ctx.check("distinct_customers_not_auto_merged", bothVisible, true, bothVisible);
      await searchAndOpenCustomer(ctx, reg1.customer);
      const { status, body } = await openRegistrationReceipt(ctx, reg1.registration);
      ctx.check("registration_get_200", status === 200, 200, status);
      const callout = ctx.page.locator("aside.m01-callout");
      await callout.waitFor();
      const calloutText = normalizeText(await callout.innerText());
      ctx.check("duplicate_callout_visible",
        calloutText.includes("疑似重複資料") && calloutText.includes("不會自動合併客戶"),
        "疑似重複資料 / 不會自動合併客戶", calloutText);
      const mergeBtn = callout.getByRole("button", { name: /^開啟合併覆核 / });
      const mergeBtnText = normalizeText(await mergeBtn.innerText());
      const mergeCaseId = mergeBtnText.replace(/^開啟合併覆核\s+/, "").trim();
      const [mergeRes] = await Promise.all([
        ctx.page.waitForResponse(res =>
          new URL(res.url()).pathname === `/api/v1/customer-merges/${mergeCaseId}` &&
          res.request().method() === "GET",
        ),
        mergeBtn.click(),
      ]);
      ctx.interact("click", "開啟合併覆核", mergeCaseId);
      ctx.check("merge_get_200", mergeRes.status() === 200, 200, mergeRes.status());
      const mergePanel = ctx.page.locator('section[aria-labelledby="merge-title"]');
      await mergePanel.waitFor();
      const mergeDl = await readDefinitionList(mergePanel.locator("dl"));
      ctx.check("merge_distinct_customers",
        mergeDl["來源客戶"] !== mergeDl["保留客戶"],
        "distinct source/target", mergeDl);
      ctx.check("merge_proposed", mergeDl["狀態"] === "proposed", "proposed", mergeDl["狀態"]);
      const approveDisabled = await mergePanel.getByRole("button", { name: "核准合併", exact: true }).isDisabled();
      ctx.check("approve_disabled_for_cms_operator", approveDisabled, true, approveDisabled);
      ctx.item.original_ids = {
        customer_id: reg1.customer,
        other_customer_id: reg0.customer,
        registration_id: reg1.registration,
        merge_case_id: mergeCaseId,
        source_customer_id: mergeDl["來源客戶"],
        target_customer_id: mergeDl["保留客戶"],
        event_version: body.event_version,
      };
      await ctx.after();
    });

    await runItem("UC-01.return", async ctx => {
      await ctx.visit("cms-operator", `/customers/${reg0.customer}`);
      await ctx.page.locator(".m01-eyebrow").filter({ hasText: "Customer 360" }).waitFor();
      const { body: beforeReg } = await openRegistrationReceipt(ctx, reg0.registration);
      const section = ctx.page.locator('section[aria-labelledby="legendflow-receipt-title"]');
      const beforeDl = await readDefinitionList(section.locator(".m01-detail-list"));
      await ctx.before();

      const fieldsInput = section.getByLabel("欄位代碼（以逗號分隔）");
      const reasonInput = section.getByLabel("原因代碼");
      await fieldsInput.fill("risk_tolerance");
      ctx.interact("fill", "欄位代碼（以逗號分隔）", "risk_tolerance");
      await reasonInput.fill("source_data_inconsistent");
      ctx.interact("fill", "原因代碼", "source_data_inconsistent");

      let postSeen = false;
      const postPromise = ctx.page.waitForResponse(res => {
        const hit = new URL(res.url()).pathname === `/api/v1/legendflow/registrations/${reg0.registration}/correction-requests` &&
          res.request().method() === "POST";
        if (hit) postSeen = true;
        return hit;
      });
      const reloadPromise = ctx.page.waitForResponse(res =>
        postSeen &&
        new URL(res.url()).pathname === `/api/v1/legendflow/registrations/${reg0.registration}` &&
        res.request().method() === "GET",
      );
      await section.getByRole("button", { name: "送出更正要求", exact: true }).click();
      ctx.interact("click", "送出更正要求");
      const postRes = await postPromise;
      ctx.check("correction_post_202", postRes.status() === 202, 202, postRes.status());
      const correctionBody = await postRes.json();
      const correctionId = correctionBody.id;
      const reloadRes = await reloadPromise;
      ctx.check("reload_get_200", reloadRes.status() === 200, 200, reloadRes.status());
      await ctx.page.waitForTimeout(300);

      const afterDl = await readDefinitionList(section.locator(".m01-detail-list"));
      ctx.check("original_answers_preserved",
        afterDl["問卷版本"] === beforeDl["問卷版本"] && afterDl["問卷雜湊"] === beforeDl["問卷雜湊"],
        { version: beforeDl["問卷版本"], sha256: beforeDl["問卷雜湊"] },
        { version: afterDl["問卷版本"], sha256: afterDl["問卷雜湊"] });
      ctx.item.original_ids = {
        customer_id: reg0.customer,
        registration_id: reg0.registration,
        correction_request_id: correctionId,
        original_answers_version: beforeReg.answers_version,
        original_answer_sha256: beforeReg.answer_sha256,
      };
      await ctx.after();

      const visibleText = await section.innerText();
      if (!visibleText.includes(correctionId)) {
        throw new ProductDefectError(
          `更正要求已送出（POST 202，correction_request_id=${correctionId}），但畫面未顯示任何更正回執或 ID（LegendFlowRegistrationReceipt 捨棄 POST 202 回應）。`,
          {
            productCard: "UX4-PROFILE",
            productFile: "apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx",
            devFixCommit: "2dadb61e / b2431440 (UX5-PROFILE-DEV / UX5-PROFILE-DEV-2)",
            expected: `畫面應顯示更正要求回執 ${correctionId}`,
            actual: "畫面與送出前相同，無更正回執文字或 ID",
          },
        );
      }
      ctx.check("correction_receipt_visible", visibleText.includes(correctionId), correctionId, "visible");
    });

    await runItem("UC-01.recovered", async ctx => {
      ctx.item.original_ids = {
        customer_id: reg0.customer,
        registration_id: reg0.registration,
      };
      ctx.setNotRun(
        "管理端 F13 畫面未提供 LegendFlow 註冊事件重送（webhook replay）操作介面；POST /api/v1/webhooks/legendflow/registrations 為外部 legendflow-adapter 入口，依規不得僅由 API 冒充畫面通過。",
        [
          "網站端授權之重送觸發入口或測試介面（gap: 重送及重複聯絡由 profile API 驗，網站待授權）",
          "不直接改寫儲存狀態或以 API 重送折抵畫面操作",
        ],
      );
    });

    assert.ok(!unhealthy && !page.isClosed(), "browser page became unhealthy");
    evidence.outcome = "finished";
  } catch (err) {
    evidence.outcome = "failed";
    console.error("Operations runner aborted:", err instanceof Error ? err.message : String(err));
    throw err;
  } finally {
    try {
      save();
    } finally {
      await browser?.close();
    }
  }

  const hasFailures = evidence.items.some(item => item.status === "failed");
  if (hasFailures) {
    process.exitCode = 1;
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  runBrowserOperations(parseCliArgs(process.argv.slice(2))).catch(() => {
    process.exitCode ||= 1;
  });
}
