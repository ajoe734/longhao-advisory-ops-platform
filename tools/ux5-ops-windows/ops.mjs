import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { exercise } from "../../apps/admin/tests/ux5/UX5-OPS/journeys.mjs";

const commands = {
  denied: [],
  delivery: ["recovery", "query_original", "close"],
  vendor: ["vendor-engagements", "submit", "approve", "begin_exit", "check_exit"],
  incident: ["security-incidents", "assess", "contain", "preserve"],
  privacy: ["privacy-requests", "receive", "refresh"],
  returned: ["recovery-drills", "request", "return"],
  drill: ["recovery-drills", "request", "approve", "run", "request", "approve", "run", "verify"],
};

export function checkWrite(name, index, url, headers, body) {
  const [resource, ...actions] = commands[name];
  assert.ok(resource && actions[index]);
  assert.equal(body.action, actions[index]);
  const parts = url.pathname.split("/");
  assert.equal(parts.slice(0, 5).join("/"), "/api/v1/operations/" + resource);
  assert.match(parts[5], /^[a-f0-9-]{36}$/);
  assert.deepEqual(parts.slice(6), ["actions"]);
  assert.equal(url.search, name === "delivery" ? "?kind=delivery" : "");
  assert.match(headers["if-match"], /^"\d+"$/);
  assert.ok(headers["idempotency-key"] && headers.authorization);
  return { action: body.action, version: headers["if-match"], id: parts[5] };
}

async function run(origin, output) {
  assert.equal(process.platform, "win32");
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d{4,5}$/);
  const ready = await (await fetch(origin + "/health/ready", { redirect: "error" })).json();
  assert.deepEqual([ready.status, ready.environment, ready.provider_mode, ready.loaded_modules],
    ["ready", "test", "synthetic", 14]);
  const delivery = readFileSync("delivery.txt", "ascii");
  const path = resolve(output, "receipt.json");
  const receipt = JSON.parse(readFileSync(path, "utf8"));
  const { chromium } = createRequire(resolve("apps/admin/package.json"))("playwright");
  const browser = await chromium.launch({ channel: "msedge", headless: false, args: ["--no-proxy-server"] });
  try {
    for (const [name, row] of Object.entries(receipt.cases)) {
      row.status = "failed";
      row.writes = [];
      const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-TW",
        timezoneId: "Asia/Taipei", serviceWorkers: "block", acceptDownloads: false });
      let blocked = false;
      await context.routeWebSocket("**/*", socket => { blocked = true; socket.close(); });
      await context.route("**/*", route => {
        const request = route.request();
        const url = new URL(request.url());
        try {
          assert.equal(url.origin, origin);
          if (request.method() !== "GET") {
            assert.equal(request.method(), "POST");
            row.writes.push(checkWrite(name, row.writes.length, url, request.headers(), request.postDataJSON()));
          }
        } catch {
          blocked = true;
          return route.abort();
        }
        return route.continue();
      });
      try {
        const page = await context.newPage();
        page.on("pageerror", () => { blocked = true; });
        page.on("dialog", dialog => dialog.type() === "confirm" ? dialog.accept() : dialog.dismiss());
        await exercise(name, page, origin, delivery, async (target, label) => {
          await target.evaluate(async node => {
            await document.fonts.ready;
            node.scrollIntoView({ block: "center", behavior: "instant" });
          });
          const box = await target.boundingBox();
          assert.ok(box && box.x >= 0 && box.y >= 0 && box.x + box.width <= 1440 && box.y + box.height <= 900);
          const image = await page.screenshot({ path: resolve(output, name + "-" + row.steps.length + ".png"),
            mask: [page.locator(".identity")], animations: "disabled" });
          row.steps.push({ label, sha256: createHash("sha256").update(image).digest("hex") });
        });
        assert.deepEqual(row.writes.map(w => w.action), commands[name].slice(1));
        assert.equal(blocked, false);
        row.status = "passed";
      } finally {
        await context.close();
        writeFileSync(path, JSON.stringify(receipt, null, 2));
      }
    }
  } finally {
    await browser.close();
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await run(...process.argv.slice(2));
