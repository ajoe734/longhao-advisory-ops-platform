import { expect, test } from "playwright/test";

// This suite deliberately drives the built UI served by the merged target.  The
// one API fixture per test is only the upstream M14 control event that makes a
// scoped audit sample available; all UC-20 commands under test are submitted
// through the rendered UI using the synthetic identities supplied by the target.
const BASE_URL = process.env.TARGET_URL ?? "http://127.0.0.1:8080";
const auditApi = "/api/v1/audit";

test.describe.configure({ mode: "serial" });
test.setTimeout(120_000);
// ubuntu-latest is now Ubuntu 26.04. Playwright 1.59.1 cannot download its
// bundled Chromium for that image, so run the same Chromium protocol tests
// against the Google Chrome channel preinstalled on GitHub-hosted runners.
test.use({ browserName: "chromium", channel: "chrome" });

function unique(label) {
  return `${label}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function dateIn(days) {
  return new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
}

function auth(key) {
  return `Bearer synthetic-${key}`;
}

async function api(page, key, path, { method = "GET", data, expected = 200 } = {}) {
  const response = await page.request.fetch(`${BASE_URL}${path}`, {
    method,
    data,
    headers: {
      Accept: "application/json",
      Authorization: auth(key),
      ...(data === undefined ? {} : { "Content-Type": "application/json" }),
      ...(method === "POST" ? { "Idempotency-Key": unique("browser-fixture") } : {}),
    },
  });
  if (response.status() !== expected) {
    expect(response.status(), `${method} ${path}: ${await response.text()}`).toBe(expected);
  }
  return response.json();
}

async function identity(page, key) {
  const identities = await api(page, "internal-auditor", "/internal/platform/dev-identities");
  const result = identities.items.find((row) => row.key === key);
  expect(result, `synthetic identity ${key} is present`).toBeTruthy();
  return result;
}

async function sourceFixture(page, label) {
  const owner = await identity(page, "audit-finance-owner");
  const asset = await api(page, "internal-auditor", "/internal/platform/world/assets", {
    method: "POST",
    expected: 201,
    data: { label: `${label} source evidence`, classification: "internal" },
  });
  const exception = await api(page, "internal-auditor", `${auditApi}/control-exceptions`, {
    method: "POST",
    expected: 201,
    data: {
      control_code: "SYNTHETIC-UX4-AUDIT",
      description: `${label} scoped source event`,
      severity: "medium",
      evidence_asset_ids: [asset.asset_id],
      remediation_owner_id: owner.actor_id,
      due_at: new Date(Date.now() + 7 * 86_400_000).toISOString(),
    },
  });
  const events = await api(page, "internal-auditor", `${auditApi}/events?limit=200`);
  const source = events.items.find((row) => row.aggregate_id === exception.id && row.outcome === "success");
  expect(source, "fixture control exception has an auditable source event").toBeTruthy();
  return { exception, source };
}

async function visitAuditWorkspace(page, key = "internal-auditor") {
  await page.goto(`${BASE_URL}/admin/?as=${key}#/audit/evidence`, { waitUntil: "domcontentloaded" });
  await expect(page.getByLabel("目前身分（開發環境）")).toHaveValue(key);
  const plans = page.getByRole("button", { name: "稽核計畫與改善", exact: true });
  await expect(plans).toBeVisible();
  if (await plans.getAttribute("aria-pressed") !== "true") await plans.click();
  await expect(page.getByRole("heading", { name: "年度／專案稽核", exact: true })).toBeVisible();
}

async function switchIdentity(page, key) {
  await page.getByLabel("目前身分（開發環境）").selectOption(key);
  await expect(page.getByLabel("目前身分（開發環境）")).toHaveValue(key);
  const plans = page.getByRole("button", { name: "稽核計畫與改善", exact: true });
  await expect(plans).toBeVisible();
  if (await plans.getAttribute("aria-pressed") !== "true") await plans.click();
  await expect(page.getByRole("heading", { name: "年度／專案稽核", exact: true })).toBeVisible();
}

function formFor(page, submitName) {
  return page.locator("form").filter({ has: page.getByRole("button", { name: submitName, exact: true }) });
}

function workbenchNotice(page, text) {
  return page.locator('p[role="status"]').filter({ hasText: text });
}

async function openPlan(page, title) {
  await page.getByRole("button", { name: new RegExp(title), exact: false }).click();
  await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
}

async function createApprovedSampledPlan(page, prefix) {
  const { exception, source } = await sourceFixture(page, prefix);
  const title = unique(prefix);

  await visitAuditWorkspace(page);
  await page.getByRole("button", { name: "新增稽核計畫", exact: true }).click();
  const create = formFor(page, "建立計畫並送核定");
  await create.getByLabel("計畫名稱").fill(title);
  await create.getByLabel("查核目的").fill(`${prefix} browser acceptance`);
  await create.getByLabel("來源期間起日（UTC，含）").fill(dateIn(-3));
  await create.getByLabel("來源期間迄日（UTC，不含）").fill(dateIn(3));
  await create.locator('select[name="reviewer"]').selectOption({ label: "內稽複查員" });
  await create.locator('select[name="type-1"]').selectOption("control_exception");
  await create.locator('input[name="id-1"]').fill(exception.id);
  await create.getByRole("button", { name: "建立計畫並送核定", exact: true }).click();
  await expect(workbenchNotice(page, `已保存 ${title}`)).toBeVisible();

  await switchIdentity(page, "audit-reviewer");
  await openPlan(page, title);
  const approval = formFor(page, "核定期間與主體");
  await approval.getByLabel("核定依據").fill(`${prefix} independent scope approval`);
  await approval.getByRole("button", { name: "核定期間與主體", exact: true }).click();
  await expect(workbenchNotice(page, `已保存 ${title}`)).toBeVisible();

  await switchIdentity(page, "internal-auditor");
  await openPlan(page, title);
  await expect(page.getByRole("heading", { name: "核定範圍內的來源事件", exact: true })).toBeVisible();
  const sample = formFor(page, "選樣並保存取證工時");
  await sample.getByLabel("選取原始事件").selectOption(source.id);
  await sample.getByLabel("選樣依據").fill(`${prefix} selected source event`);
  await sample.getByLabel("實際取證工時（分鐘）").fill("32");
  await sample.getByRole("button", { name: "選樣並保存取證工時", exact: true }).click();
  await expect(workbenchNotice(page, `已保存 ${title}`)).toBeVisible();
  return { title, source };
}

async function addWorkpaper(page, prefix) {
  const title = unique(`${prefix} 底稿`);
  const form = formFor(page, "新增底稿");
  await form.getByLabel("底稿名稱").fill(title);
  await form.getByLabel("查核程序").fill(`${prefix} procedure`);
  await form.getByLabel("查核結論").fill(`${prefix} conclusion`);
  await form.locator('select[name="sample"]').selectOption({ index: 0 });
  await form.getByRole("button", { name: "新增底稿", exact: true }).click();
  await expect(page.locator('details[id^="audit-paper-"] summary').filter({ hasText: title })).toBeVisible();
  return title;
}

async function addFinding(page, prefix, workpaperTitle) {
  const title = unique(`${prefix} 缺失`);
  const form = formFor(page, "指派分級缺失");
  await form.getByLabel("缺失名稱").fill(title);
  await form.getByLabel("缺失與改善要求").fill(`${prefix} remediation evidence required`);
  await form.getByLabel("缺失分級").selectOption("high");
  await form.getByLabel("改善期限（UTC）").fill(dateIn(10));
  const paper = form.locator('select[name="paper"]');
  await paper.selectOption({ label: workpaperTitle });
  const owner = form.locator('select[name="owner"]');
  const ownerId = await owner.locator("option").filter({ hasText: "財會改善責任人" }).getAttribute("value");
  expect(ownerId, "finance remediation owner is available for assignment").toBeTruthy();
  await owner.selectOption(ownerId);
  await form.getByRole("button", { name: "指派分級缺失", exact: true }).click();
  await expect(page.getByText(title, { exact: false })).toBeVisible();
  return title;
}

function findingDetails(page, title) {
  return page.locator("details").filter({ hasText: title }).filter({ has: page.locator("summary") });
}

test("UAT-UX4-AUDIT-01: approved scope is sampled and rendered as exact read-only evidence", async ({ page }) => {
  const { source } = await createApprovedSampledPlan(page, "UAT-UX4-AUDIT-01");

  const evidence = page.locator('details[id^="audit-sample-"]');
  await expect(evidence).toHaveCount(1);
  await evidence.locator("summary").click();
  await evidence.getByRole("button", { name: "唯讀查看原始證據", exact: true }).click();
  await expect(evidence.getByText("原始主體／動作", { exact: true })).toBeVisible();
  await expect(evidence).toContainText(source.id);
  await expect(evidence.getByRole("button", { name: "唯讀查看原始證據", exact: true })).toBeVisible();
  await expect(evidence.locator("input, textarea, select, form")).toHaveCount(0);
});

test("UAT-UX4-AUDIT-02: assigned remediation is returned, resubmitted, and independently closed", async ({ page }) => {
  const { title } = await createApprovedSampledPlan(page, "UAT-UX4-AUDIT-02");
  const workpaperTitle = await addWorkpaper(page, "UAT-UX4-AUDIT-02");
  const findingTitle = await addFinding(page, "UAT-UX4-AUDIT-02", workpaperTitle);

  await switchIdentity(page, "audit-finance-owner");
  const ownerFinding = findingDetails(page, findingTitle);
  await ownerFinding.locator("summary").click();
  const remediation = formFor(page, "提交改善證據");
  await remediation.getByLabel("改善說明").fill("first browser remediation submission");
  await remediation.getByLabel("合成改善證據").fill("first browser evidence");
  await remediation.getByRole("button", { name: "提交改善證據", exact: true }).click();
  await expect(workbenchNotice(page, "已提交改善證據")).toBeVisible();

  await switchIdentity(page, "audit-reviewer");
  await openPlan(page, title);
  const reviewerFinding = findingDetails(page, findingTitle);
  await reviewerFinding.locator("summary").click();
  const returnReview = formFor(page, "提交獨立複查");
  await returnReview.getByLabel("複查結果").selectOption("return");
  await returnReview.getByLabel("複查依據或補正要求").fill("browser asks for an independent correction");
  await returnReview.getByRole("button", { name: "提交獨立複查", exact: true }).click();
  await expect(reviewerFinding).toContainText("退回補正");

  await switchIdentity(page, "audit-finance-owner");
  const returnedFinding = findingDetails(page, findingTitle);
  await returnedFinding.locator("summary").click();
  const resubmit = formFor(page, "重新提送補正");
  await resubmit.getByLabel("改善說明").fill("second browser remediation submission");
  await resubmit.getByLabel("合成改善證據").fill("independent correction evidence");
  await resubmit.getByRole("button", { name: "重新提送補正", exact: true }).click();
  await expect(workbenchNotice(page, "已提交改善證據")).toBeVisible();

  await switchIdentity(page, "audit-reviewer");
  await openPlan(page, title);
  const closingFinding = findingDetails(page, findingTitle);
  await closingFinding.locator("summary").click();
  const closeReview = formFor(page, "提交獨立複查");
  await closeReview.getByLabel("複查結果").selectOption("close");
  await closeReview.getByLabel("複查依據或補正要求").fill("independent browser review confirms closure");
  await closeReview.getByRole("button", { name: "提交獨立複查", exact: true }).click();
  await expect(closingFinding).toContainText("已結案");
  await expect(closingFinding).toContainText("複查結案");
});

test("UAT-UX4-AUDIT-03: sealed evidence hours and board report trace back to sample and workpaper", async ({ page }) => {
  const { title } = await createApprovedSampledPlan(page, "UAT-UX4-AUDIT-03");
  const seal = formFor(page, "封存證據包");
  await seal.getByLabel("證據完整性說明").fill("browser-verified evidence pack");
  await seal.getByRole("button", { name: "封存證據包", exact: true }).click();
  await expect(page.getByText(/32 分鐘／/)).toBeVisible();
  await expect(page.getByText("證據包封存", { exact: true })).toBeVisible();

  await addWorkpaper(page, "UAT-UX4-AUDIT-03");
  const report = formFor(page, "留存董事會報告");
  await report.getByLabel("查核摘要").fill("browser board report trace");
  await report.getByRole("button", { name: "留存董事會報告", exact: true }).click();
  // The report hash label and hash value share one <p>, so exact text matching
  // the label alone is intentionally not valid after the UI renders the hash.
  const boardReport = page.locator("section").filter({
    has: page.locator("p").filter({ hasText: /^報告 SHA-256 / }),
  }).last();
  await expect(boardReport.locator("p").filter({ hasText: /^報告 SHA-256 / })).toBeVisible();
  await expect(boardReport.getByText(/工時 32 分鐘/)).toBeVisible();

  const traceLinks = boardReport.getByRole("button");
  await expect(traceLinks).toHaveCount(2);
  const sample = page.locator('details[id^="audit-sample-"]');
  const workpaper = page.locator('details[id^="audit-paper-"]');
  await traceLinks.nth(0).click();
  await expect(sample).toHaveAttribute("open", "");
  await traceLinks.nth(1).click();
  await expect(workpaper).toHaveAttribute("open", "");
  await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
});
