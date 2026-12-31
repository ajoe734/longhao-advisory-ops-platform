import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { exercise } from "../../apps/admin/tests/ux5/UX5-OPS/journeys.mjs";

export const INVENTORY = {
  denied: { resource: null, steps: 3, actions: [] },
  delivery: { resource: "recovery", steps: 3, actions: ["query_original", "close"] },
  vendor: { resource: "vendor-engagements", steps: 4, actions: ["submit", "approve", "begin_exit", "check_exit"] },
  incident: { resource: "security-incidents", steps: 2, actions: ["assess", "contain", "preserve"] },
  privacy: { resource: "privacy-requests", steps: 2, actions: ["receive", "refresh"] },
  returned: { resource: "recovery-drills", steps: 2, actions: ["request", "return"] },
  drill: { resource: "recovery-drills", steps: 9, actions: ["request", "approve", "run", "request", "approve", "run", "verify"] },
};

export class ProductViolationError extends Error {
  constructor(message) {
    super(message);
    this.name = "ProductViolationError";
  }
}

const INFRA_TIMEOUT_PATTERN = /Target page, context or browser has been closed|net::ERR_CONNECTION|ECONNREFUSED|Browser closed/i;
const TOOL_TIMEOUT_PATTERN = /\b(?:browser\.newContext|browserContext\.newPage|context\.newPage|page\.goto|frame\.goto|page\.screenshot|locator\.screenshot|elementHandle\.screenshot|locator\.evaluate|locator\.boundingBox)\b/i;
const JOURNEY_WAIT_TIMEOUT_PATTERN = /^(?:page\.waitForResponse|page\.waitForSelector|page\.waitForFunction|locator\.(?:waitFor|click|check|selectOption|fill|inputValue|innerText)):.*Timeout/i;

export function classifyError(err, { browserConnected = true, phase = "exercise" } = {}) {
  if (phase !== "exercise") return "tool_error";
  if (err instanceof ProductViolationError) return "product_failure";
  if (err?.code === "ERR_ASSERTION" || err?.name === "AssertionError") return "product_failure";
  const message = String(err?.message ?? err ?? "");
  if (
    err?.name === "TimeoutError" &&
    browserConnected === true &&
    !INFRA_TIMEOUT_PATTERN.test(message) &&
    !TOOL_TIMEOUT_PATTERN.test(message) &&
    JOURNEY_WAIT_TIMEOUT_PATTERN.test(message)
  ) {
    return "journey_timeout";
  }
  return "tool_error";
}

export function checkWrite(name, index, url, headers, body) {
  const entry = INVENTORY[name];
  assert.ok(entry && entry.resource && entry.actions[index]);
  assert.equal(body.action, entry.actions[index]);
  const parts = url.pathname.split("/");
  assert.equal(parts.slice(0, 5).join("/"), "/api/v1/operations/" + entry.resource);
  assert.match(parts[5], /^[a-f0-9-]{36}$/);
  assert.deepEqual(parts.slice(6), ["actions"]);
  assert.equal(url.search, name === "delivery" ? "?kind=delivery" : "");
  assert.match(headers["if-match"], /^"\d+"$/);
  assert.ok(headers["idempotency-key"] && headers.authorization);
  return { action: body.action, version: headers["if-match"], id: parts[5] };
}

function writeJson(filePath, value) {
  writeFileSync(filePath, JSON.stringify(value, null, 2) + "\n", "utf8");
}

function serializeError(err, kind, stepIndex) {
  const defaultName =
    kind === "product_failure" ? "AssertionError"
    : kind === "journey_timeout" ? "TimeoutError"
    : "Error";
  return {
    kind,
    name: String(err?.name || defaultName),
    message: String(err?.message ?? err),
    step_index: stepIndex,
  };
}

export async function runCases({
  cases,
  output,
  meta,
  createContext,
  exerciseCase,
  captureFailure,
  isBrowserConnected = () => true,
}) {
  const receiptPath = resolve(output, "receipt.json");
  const toolErrors = Array.isArray(meta.tool_errors) ? [...meta.tool_errors] : [];
  const receipt = { ...meta, cases, tool_errors: toolErrors };
  for (const [name, row] of Object.entries(receipt.cases)) {
    row.status = "not_run";
    row.steps = [];
    row.writes = [];
    row.blocked_reasons = [];
    row.failure = null;
    row.failure_screenshot = null;
    row.tool_error = null;
    let handle = null;
    let phase = "create_context";
    try {
      handle = await createContext(name, row);
      phase = "exercise";
      await exerciseCase(name, row, handle);
      if (!INVENTORY[name]) {
        throw new Error(`Unknown case in inventory: ${name}`);
      }
      assert.deepEqual(row.writes.map(w => w.action), INVENTORY[name].actions);
      if (row.blocked_reasons.length > 0) {
        throw new ProductViolationError(`Blocked runtime events: ${row.blocked_reasons.join("; ")}`);
      }
      row.status = "passed";
    } catch (err) {
      let connected = true;
      try {
        connected = Boolean(isBrowserConnected());
      } catch {
        connected = false;
      }
      const kind = classifyError(err, { browserConnected: connected, phase });
      if (kind === "product_failure" || kind === "journey_timeout") {
        row.status = "failed";
        row.failure = serializeError(err, kind, row.steps.length);
        if (handle && captureFailure) {
          try {
            row.failure_screenshot = await captureFailure(name, row, handle);
          } catch (shotErr) {
            row.tool_error = serializeError(shotErr, "tool_error", row.steps.length);
            toolErrors.push(`case ${name} failure screenshot: ${row.tool_error.message}`);
          }
        }
      } else {
        row.status = "not_run";
        row.tool_error = serializeError(err, "tool_error", row.steps.length);
        toolErrors.push(`case ${name}: ${row.tool_error.message}`);
      }
    } finally {
      if (handle?.close) {
        try {
          await handle.close();
        } catch (closeErr) {
          toolErrors.push(`case ${name} context close: ${String(closeErr?.message ?? closeErr)}`);
        }
      }
      const trace = {
        case: name,
        product: receipt.product,
        tool: receipt.tool,
        run: receipt.run,
        attempt: receipt.attempt,
        status: row.status,
        steps: row.steps,
        writes: row.writes,
        blocked_reasons: row.blocked_reasons,
        failure: row.failure,
        failure_screenshot: row.failure_screenshot,
        tool_error: row.tool_error,
      };
      writeJson(resolve(output, `${name}.json`), trace);
      writeJson(receiptPath, receipt);
    }
  }
  return receipt;
}

async function run(origin, output, deliveryFile) {
  assert.equal(process.platform, "win32");
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d{4,5}$/);
  assert.ok(deliveryFile, "delivery file path is required");
  const ready = await (await fetch(origin + "/health/ready", { redirect: "error" })).json();
  assert.deepEqual([ready.status, ready.environment, ready.provider_mode, ready.loaded_modules],
    ["ready", "test", "synthetic", 14]);
  const delivery = readFileSync(deliveryFile, "ascii").trim();
  assert.match(delivery, /^[a-f0-9-]{36}$/);
  const path = resolve(output, "receipt.json");
  const receipt = JSON.parse(readFileSync(path, "utf8"));
  const { chromium } = createRequire(resolve("apps/admin/package.json"))("playwright");
  const browser = await chromium.launch({ channel: "msedge", headless: false, args: ["--no-proxy-server"] });
  const browserInfo = {
    product: receipt.product,
    tool: receipt.tool,
    run: receipt.run,
    attempt: receipt.attempt,
    os: process.platform,
    channel: "msedge",
    viewport: [1440, 900],
    locale: "zh-TW",
    timezone: "Asia/Taipei",
    version: browser.version(),
  };
  writeJson(resolve(output, "browser.json"), browserInfo);
  try {
    await runCases({
      cases: receipt.cases,
      output,
      meta: { ...receipt, browser: browserInfo },
      isBrowserConnected: () => browser.isConnected(),
      async createContext(name, row) {
        const context = await browser.newContext({
          viewport: { width: 1440, height: 900 },
          locale: "zh-TW",
          timezoneId: "Asia/Taipei",
          serviceWorkers: "block",
          acceptDownloads: false,
        });
        await context.routeWebSocket("**/*", socket => {
          row.blocked_reasons.push(`unexpected websocket: ${socket.url()}`);
          socket.close();
        });
        await context.route("**/*", route => {
          const request = route.request();
          try {
            const url = new URL(request.url());
            assert.equal(url.origin, origin);
            if (request.method() !== "GET") {
              assert.equal(request.method(), "POST");
              let payload;
              try {
                payload = request.postDataJSON();
              } catch {
                throw new Error(`invalid JSON body for ${request.method()} ${url.pathname}`);
              }
              row.writes.push(checkWrite(name, row.writes.length, url, request.headers(), payload));
            }
          } catch (routeErr) {
            row.blocked_reasons.push(`blocked ${request.method()} ${request.url()}: ${String(routeErr?.message ?? routeErr)}`);
            return route.abort();
          }
          return route.continue();
        });
        const page = await context.newPage();
        page.on("pageerror", err => {
          row.blocked_reasons.push(`pageerror: ${String(err?.message ?? err)}`);
        });
        page.on("dialog", dialog => dialog.type() === "confirm" ? dialog.accept() : dialog.dismiss());
        return {
          page,
          close: () => context.close(),
        };
      },
      async exerciseCase(name, row, { page }) {
        await exercise(name, page, origin, delivery, async (target, label) => {
          await target.evaluate(async node => {
            await document.fonts.ready;
            node.scrollIntoView({ block: "center", behavior: "instant" });
          });
          const box = await target.boundingBox();
          assert.ok(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= 1440 && box.y + box.height <= 900,
            `target out of 1440x900 viewport for label "${label}"`);
          const image = await page.screenshot({
            path: resolve(output, `${name}-${row.steps.length}.png`),
            mask: [page.locator(".identity")],
            animations: "disabled",
          });
          row.steps.push({ label, sha256: createHash("sha256").update(image).digest("hex") });
        });
      },
      async captureFailure(name, _row, { page }) {
        const file = `${name}-failure.png`;
        const image = await page.screenshot({
          path: resolve(output, file),
          mask: [page.locator(".identity")],
          animations: "disabled",
        });
        return { file, sha256: createHash("sha256").update(image).digest("hex") };
      },
    });
  } finally {
    await browser.close();
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await run(...process.argv.slice(2));
