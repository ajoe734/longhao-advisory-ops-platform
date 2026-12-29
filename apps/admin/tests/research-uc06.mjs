// From apps/admin run node --test tests/research-uc06.mjs. No server or browser.
import assert from "node:assert/strict";
import { mkdtemp, rm } from "node:fs/promises";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import { JSDOM } from "jsdom";
import { act, createElement } from "react";
import { createRoot } from "react-dom/client";
import { build } from "vite";

test("UC-06 review queue and freeze requests", async (t) => {
  const root = fileURLToPath(new URL("../", import.meta.url));
  const outDir = await mkdtemp(root + ".uc06-");
  t.after(() => rm(outDir, { recursive: true, force: true }));
  await build({
    root, configFile: false, logLevel: "error",
    build: {
      outDir, lib: { entry: "src/screens/research.tsx", formats: ["es"], fileName: () => "screen.js" },
      rolldownOptions: { external: ["react", "react/jsx-runtime", "react-dom"] },
    },
  });
  const { window } = new JSDOM("<main></main>", { url: "https://admin.invalid/" });
  Object.assign(globalThis, { window, document: window.document, IS_REACT_ACT_ENVIRONMENT: true });
  const { ReviewQueueScreen, ReportVersionsScreen } = await import(pathToFileURL(join(outDir, "screen.js")).href);
  const app = createRoot(document.querySelector("main"));
  t.after(() => { act(() => app.unmount()); window.close(); });

  for (const [roles, expected] of [[["analyst", "analyst_signer"], "true"], [["analyst_reviewer"], null]]) {
    await t.test(roles.join(", "), async () => {
      const calls = [];
      const fetcher = async (url) => {
        calls.push(new URL(url, window.location.href));
        return Response.json({ items: [] });
      };
      await act(() => app.render(createElement(ReviewQueueScreen, { fetcher, identity: { roles } })));
      assert.equal(calls.length, 1);
      assert.equal(calls[0].pathname, "/api/v1/review-cases");
      assert.equal(calls[0].searchParams.get("assigned_to_me"), expected);
    });
  }

  const uid = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
  const report = { id: uid(1), title: "合成報告", current_version_id: uid(2) };
  const version = {
    id: uid(2), report_id: report.id, version: 7, version_number: 2, state: "in_review",
    report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64),
    allowed_actions: ["freeze_report_version"], required_review_ids: [], channel_texts: [],
  };
  const pro = { id: uid(3), review_type: "professional", decision: "approve" };
  const comp = { id: uid(4), review_type: "compliance", decision: "approve" };
  const base = "/api/v1/report-versions/" + version.id;
  const cases = [
    ["latest approvals", { reviews: [{ ...pro, id: uid(5), decision: "request_changes" }, pro, comp] }],
    ["no approval", { reviews: [pro, { ...pro, id: uid(6), decision: "request_changes" }], missing_reviews: ["professional"] }, /覆核/],
  ];
  for (const [name, overrides, error] of cases) {
    await t.test(name, async () => {
      const posts = [];
      const fetcher = async (url, init) => {
        const path = url.split("?")[0];
        if (init.method === "POST") posts.push({ path, headers: init.headers, body: JSON.parse(init.body) });
        const data = {
          ["/api/v1/reports/" + report.id]: report,
          ["/api/v1/reports/" + report.id + "/versions"]: { items: [version] },
          [base]: version,
          [base + "/signing-package"]: { report_version_id: version.id, version: 7, missing_reviews: [], ...overrides },
          [base + "/freeze"]: { ...version, state: "ready_to_sign" },
        };
        return Response.json(data[path], { headers: { ETag: '"7"' } });
      };
      await act(() => app.render(createElement(ReportVersionsScreen, {
        key: name, fetcher, template: "/reports/:id/versions", path: "/reports/" + report.id + "/versions",
      })));
      const freeze = [...document.querySelectorAll("button")].find((b) => b.textContent === "凍結此版本");
      assert.ok(freeze && !freeze.disabled, document.body.textContent);
      await act(() => freeze.click());
      if (error) {
        assert.equal(posts.length, 0);
        assert.match(document.querySelector('[role="alert"]')?.textContent ?? "", error);
        return;
      }
      assert.equal(posts.length, 1, document.body.textContent);
      assert.equal(posts[0].path, base + "/freeze");
      assert.equal(posts[0].headers["If-Match"], '"7"');
      assert.ok(posts[0].headers["Idempotency-Key"]);
      assert.deepEqual(posts[0].body, {
        required_review_ids: [pro.id, comp.id], canonicalization: "RFC8785",
        report_content_sha256: version.report_content_sha256, bundle_manifest_sha256: version.bundle_manifest_sha256,
      });
    });
  }
});
