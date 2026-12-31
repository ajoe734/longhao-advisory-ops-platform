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

  for (const [roles, expected] of [
    [["analyst", "analyst_signer"], "true"],
    [["analyst", "research_supervisor"], "true"],
    [["analyst", "compliance_reviewer"], "true"],
    [["analyst", "analyst_reviewer"], null],
    [["analyst_reviewer"], null],
  ]) {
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
  await t.test("assignment, snapshot and cursor survive paging but reset on search or actor change", async () => {
    const queries = [];
    const snapshot = "2026-12-12T02:00:00Z";
    const fetcher = async url => {
      const query = new URL(url, window.location.href).searchParams;
      queries.push(query);
      const next = query.has("cursor");
      return Response.json({
        items: [{ id: uid(next ? 12 : 11), candidate_id: uid(13), updated_at: snapshot, state: "assigned" }],
        next_cursor: next ? null : "opaque+cursor", as_of: snapshot,
      });
    };
    const show = actor => act(async () => app.render(createElement(ReviewQueueScreen, {
      fetcher, identity: { actor_id: uid(actor), roles: ["analyst"] },
    })));
    const click = async label => {
      const button = [...document.querySelectorAll("button")].find(row => row.textContent === label);
      assert.ok(button && !button.disabled, label);
      await act(async () => button.click());
    };
    await show(14);
    await click("下一頁");
    assert.equal(queries.at(-1).get("cursor"), "opaque+cursor");
    assert.equal(queries.at(-1).get("as_of"), snapshot);
    assert.ok(document.querySelector("tbody").textContent.includes(uid(12)));
    await click("上一頁");
    assert.equal(queries.at(-1).get("cursor"), null);
    assert.equal(queries.at(-1).get("as_of"), snapshot);
    await click("下一頁");
    await click("查詢");
    assert.equal(queries.at(-1).get("cursor"), null);
    assert.equal(queries.at(-1).get("as_of"), null);
    await click("下一頁");
    const previous = queries.length;
    await show(15);
    assert.equal(queries.length, previous + 1);
    assert.equal(queries.at(-1).get("cursor"), null);
    assert.equal(queries.at(-1).get("as_of"), null);
    assert.ok(queries.every(query => query.get("assigned_to_me") === "true"));
  });

  const report = { id: uid(1), tenant_id: uid(7), review_case_id: uid(8), title: "合成報告", current_version_id: uid(2) };
  const version = {
    id: uid(2), report_id: report.id, tenant_id: report.tenant_id, version: 7, version_number: 2, state: "in_review",
    report_content_sha256: "a".repeat(64), bundle_manifest_sha256: "b".repeat(64),
    allowed_actions: ["freeze_report_version"], required_review_ids: [], channel_texts: [],
  };
  const pro = { id: uid(3), review_type: "professional", decision: "approve" };
  const comp = { id: uid(4), review_type: "compliance", decision: "approve" };
  const base = "/api/v1/report-versions/" + version.id;
  const cases = [
    ["latest approvals", { reviews: [{ ...pro, id: uid(5), decision: "request_changes" }, pro, comp] }],
    ["no approval", { reviews: [pro, { ...pro, id: uid(6), decision: "request_changes" }], missing_reviews: ["professional"] }, /覆核/],
    ["partial approval", { reviews: [pro], missing_reviews: ["compliance"] }, /覆核/],
    ["missing ID", { reviews: [pro, { ...comp, id: undefined }] }, /覆核/],
    ["different version", { report_version_id: uid(9), reviews: [pro, comp] }, /版本/],
    ["changed version", { version: 8, reviews: [pro, comp] }, /版本/],
    ["ineligible professional", { missing_reviews: ["professional"] }, /專業/],
    ["unresolved return", { reviews: [pro, { ...comp, decision: "request_changes" }] }, /覆核/],
    ["duplicate ID", { reviews: [pro, { ...comp, id: pro.id }] }, /覆核/],
    ["contradictory prior IDs", {}, /版本/, { required_review_ids: [pro.id] }],
    ["other report", { report_id: uid(10) }, /版本/],
    ["other case", { review_case_id: uid(11) }, /版本/],
    ["other edition", { version_number: 3 }, /版本/],
    ["changed state", { state: "changes_requested" }, /版本/],
    ["changed source", { blockers: [{ code: "source_changed", detail: "來源已有新版。" }] }, /來源已有新版/],
    ["changed since viewing", { version: 8 }, /版本/, { version: 8 }],
    ["changed body", {}, /版本/, { report_content_sha256: "3".repeat(64) }],
    ["changed manifest", {}, /版本/, { bundle_manifest_sha256: "4".repeat(64) }],
    ["permission lost", {}, /權限|版本/, { allowed_actions: [] }],
    ["double click", {}],
    ["switch during version read", {}],
    ["switch during package read", {}],
  ];
  for (const [name, overrides, error, changes] of cases) {
    await t.test(name, async () => {
      const posts = [];
      const pauseAt = name === "switch during version read" ? base :
        name === "switch during package read" ? base + "/signing-package" : null;
      const gate = Promise.withResolvers();
      const reads = [];
      const fetcher = async (url, init) => {
        const path = url.split("?")[0];
        if (path === base || path === base + "/signing-package") reads.push(path);
        if (path === pauseAt) await gate.promise;
        if (init.method === "POST") posts.push({ path, headers: init.headers, body: JSON.parse(init.body) });
        const data = {
          ["/api/v1/reports/" + report.id]: report,
          ["/api/v1/reports/" + report.id + "/versions"]: { items: [version] },
          [base]: { ...version, ...changes },
          [base + "/signing-package"]: {
            report_version_id: version.id, report_id: report.id, review_case_id: report.review_case_id,
            version: 7, version_number: version.version_number, state: version.state,
            reviews: [pro, comp], missing_reviews: [], blockers: [{ code: "not_frozen" }], ...overrides,
          },
          [base + "/freeze"]: { ...version, state: "ready_to_sign" },
        };
        return Response.json(data[path], { headers: { ETag: `"${changes?.version ?? 7}"` } });
      };
      const show = actor => act(() => app.render(createElement(ReportVersionsScreen, {
        identity: { actor_id: uid(actor), roles: ["analyst"] },
        key: name, fetcher, template: "/reports/:id/versions", path: "/reports/" + report.id + "/versions",
      })));
      await show(14);
      const freeze = [...document.querySelectorAll("button")].find((b) => b.textContent === "凍結此版本");
      assert.ok(freeze && !freeze.disabled, document.body.textContent);
      await act(() => { freeze.click(); if (name === "double click") freeze.click(); });
      if (pauseAt) {
        assert.equal(reads.at(-1), pauseAt);
        await show(15);
        await act(async () => gate.resolve());
        assert.equal(posts.length, 0);
        assert.deepEqual(reads, pauseAt === base ? [base] : [base, pauseAt]);
        return;
      }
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
