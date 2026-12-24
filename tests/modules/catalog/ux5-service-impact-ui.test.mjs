import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";

const admin = new URL("../../../apps/admin/", import.meta.url);
const require = createRequire(new URL("package.json", admin));
const { JSDOM } = require("jsdom");
const { build } = require("vite");
const [bundle] = await build({
  root: fileURLToPath(admin), logLevel: "error",
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: { write: false, lib: { entry: "src/main.tsx", formats: ["iife"], name: "Admin" } },
});
const app = bundle.output.find(item => item.type === "chunk").code;
const list = "/api/v1/catalog/portfolios";
const row = {
  id: "00000000-0000-0000-0000-000000000001", tenant_id: "00000000-0000-0000-0000-000000000010",
  version: 7, snapshot_version: 3, portfolio_ref: "model A&乙", portfolio_name: "合成模型甲",
  source_snapshot_sha256: "a".repeat(64), published_listing_version: 2,
  description_version: "copy-21", risk_disclosure_version: "risk-12", integrity_codes: [],
  listing_state: "pending_compliance", allowed_actions: ["compliance_approved", "request_changes"],
};
const service = "00000000-0000-0000-0000-000000000003";
const application = "00000000-0000-0000-0000-000000000004";
const digest = "d".repeat(64);
const empty = { count: 0, items: [] };

function known(record = row) {
  const { tenant_id, portfolio_ref, version, snapshot_version, source_snapshot_sha256, published_listing_version } = record;
  return {
    record_id: record.id, tenant_id, portfolio_ref, version, snapshot_version, source_snapshot_sha256, published_listing_version,
    status: "known", reason: null, preview_sha256: digest,
    pending_decisions: ["change_classification", "new_subscription_handling", "existing_service_handling", "pending_application_handling"],
    association_snapshot: { source_version: 9, complete: true,
      observed_at: new Date(Date.now() - 60000).toISOString(), valid_until: new Date(Date.now() + 60000).toISOString() },
    active_services: { count: 1, items: [{ id: service, version: 4 }] },
    pending_applications: { count: 1, items: [{ id: application, version: 2 }] },
    pending_deliveries: empty, non_resumable_services: empty,
  };
}

async function until(check) {
  for (let i = 0; i < 200; i++) {
    if (check()) return;
    await delay(10);
  }
  assert.fail(String(check));
}

// Exercise App → PortfolioCatalogScreen → CatalogWorkbench → FetchCatalogApi. Only HTTP is stubbed.
async function mount(t, respond, listResponse = () => Response.json({ items: [row] })) {
  const { window } = new JSDOM('<div id="root"></div>', {
    url: "https://example.invalid/admin/?as=first#/catalog", runScripts: "outside-only", pretendToBeVisual: true,
  });
  t.after(() => window.close());
  const identities = ["first", "second"].map(key => ({
    key, actor_type: "human", actor_id: key, roles: ["compliance_reviewer"], group: "合成",
    label: key, authorization: "synthetic-" + key,
  }));
  const calls = [];
  window.fetch = async (url, init) => {
    if (url === "/health/ready") return Response.json({ modules: [{ module_id: "M05", status: "loaded" }] });
    if (url === "/internal/platform/dev-identities") return Response.json({ items: identities });
    const call = { url: new URL(url, window.location.href), ...init, method: init.method ?? "GET" };
    calls.push(call);
    if (url === list) return listResponse();
    return respond(call);
  };
  const find = selector => window.document.querySelector(selector);
  const panel = () => find('[aria-labelledby="catalog-review-title"]');
  const button = label => [...window.document.querySelectorAll(".screen button")].find(b => b.textContent === label);
  const open = async () => {
    button("核定此版本").click();
    await until(panel);
    assert.doesNotMatch(panel().textContent, /服務影響需另行評估/);
    assert.ok(button("查詢服務影響"));
    button("查詢服務影響").click();
  };
  window.eval(app);
  await until(() => button("核定此版本"));
  return { window, calls, panel, button, open };
}

test("the actual confirmation requests only the chosen revision, then shows versioned references", async t => {
  const pending = Promise.withResolvers();
  const ui = await mount(t, () => pending.promise);
  await ui.open();
  await until(() => ui.panel().textContent.includes("查詢服務影響中"));
  assert.deepEqual(ui.calls.map(c => c.method), ["GET", "GET"]);
  const preview = ui.calls[1];
  assert.equal(preview.url.pathname, `${list}/${row.id}/service-impact`);
  assert.deepEqual(Object.fromEntries(preview.url.searchParams), {
    expected_version: "7", expected_portfolio_ref: row.portfolio_ref,
    expected_source_snapshot_sha256: row.source_snapshot_sha256,
  });
  assert.ok(preview.headers.get("Authorization") === "synthetic-first");
  assert.equal(preview.headers.has("Idempotency-Key"), false);
  assert.equal(preview.cache, "no-store");
  assert.equal(preview.body, undefined);
  pending.resolve(Response.json(known()));
  await until(() => ui.panel().textContent.includes(application));
  const text = ui.panel().textContent;
  for (const field of ["既有服務 1 件", "待簽申辦 1 件", service, "v4", application, "v2", "來源版本 v9", "台北時間", "有效至"]) {
    assert.ok(text.includes(field), field);
  }
  assert.doesNotMatch(text, /服務影響已核定|已恢復服務/);
  assert.equal(ui.calls.length, 2);
});

const noLinks = record => ({
  ...known(record), pending_decisions: ["change_classification", "new_subscription_handling"],
  active_services: empty, pending_applications: empty, preview_sha256: "e".repeat(64),
});
const problem = status => Response.json({
  status, code: "impact_error", detail: "private provider detail", correlation_id: "impact-" + status,
}, { status });

function assertNoEvidence(ui) {
  const text = ui.panel().textContent;
  assert.ok(!text.includes(service) && !text.includes(application));
  assert.doesNotMatch(text, /既有服務 \d+ 件|待簽申辦 \d+ 件|來源版本 v|private provider detail/);
}

test("unknown explains the evidence gap without counts, only verified empty lists show zero", async t => {
  let result;
  const ui = await mount(t, () => Response.json(result));
  for (const [reason, label] of [
    ["unavailable", "暫時無法取得"], ["expired", "已過期"], ["incomplete", "不完整"], ["unverified", "無法驗證關聯資料"],
  ]) {
    result = { ...noLinks(), status: "unknown", reason, association_snapshot: null, active_services: null,
      pending_applications: null, pending_deliveries: null, non_resumable_services: null, preview_sha256: null };
    if (!ui.panel()) await ui.open();
    else ui.button("查詢服務影響").click();
    await until(() => ui.panel().textContent.includes(label));
    assert.match(ui.panel().textContent, /服務影響未知/);
    assertNoEvidence(ui);
  }
  result = noLinks();
  ui.button("查詢服務影響").click();
  await until(() => ui.panel().textContent.includes("既有服務 0 件"));
  assert.match(ui.panel().textContent, /待簽申辦 0 件/);
  assert.equal(ui.calls.length, 6);
  assert.ok(ui.calls.every(c => c.method === "GET" && !c.url.searchParams.has("expected_preview_sha256")));
});

test("other tenant, wrong source, partial or expired evidence never discloses references or zero", async t => {
  let result;
  const ui = await mount(t, () => Response.json(result));
  const source = known().association_snapshot;
  const patches = [
    { tenant_id: "another" }, { record_id: "another" }, { portfolio_ref: "model-b" },
    { version: 6 }, { snapshot_version: 2 }, { published_listing_version: null },
    { source_snapshot_sha256: "b".repeat(64) }, { preview_sha256: null },
    { association_snapshot: { ...source, complete: false } },
    { association_snapshot: { ...source, valid_until: new Date(Date.now() - 1).toISOString() } },
    { association_snapshot: { ...source, observed_at: new Date(Date.now() + 30000).toISOString() } },
    { active_services: { count: 0, items: known().active_services.items } },
    { pending_applications: { count: 1, items: [{ id: "not-a-reference", version: 1 }] } },
    { pending_applications: null }, { pending_deliveries: null },
    { pending_deliveries: { count: 1, items: [{ id: application, version: 1 }] } },
    { non_resumable_services: { count: 1, items: [{ id: service, version: 1, reason: "unknown" }] } }, { status: "unknown", reason: "expired" },
    { pending_decisions: ["unknown_action"] }, { pending_decisions: [] },
    { association_snapshot: { ...source, observed_at: "2026-02-30T12:00:00.000000Z" } },
  ];
  for (const patch of patches) {
    result = { ...known(), ...patch };
    await ui.open();
    await until(() => ui.panel().textContent.includes("服務影響未知"));
    assertNoEvidence(ui);
    ui.button("取消").click();
    await until(() => !ui.panel());
  }
  assert.equal(ui.calls.length, 1 + patches.length);
  assert.ok(ui.calls.every(c => c.method === "GET"));
});

for (const [condition, response] of [
  ["partial HTTP response", () => Response.json(noLinks(), { status: 206 })],
  ["missing new subscription decision", () => Response.json({ ...noLinks(), pending_decisions: ["change_classification"] })],
  ["duplicate decision", () => Response.json({ ...known(), pending_decisions: [...known().pending_decisions, "change_classification"] })],
  ["missing decision for active services", () => Response.json({
    ...known(), pending_decisions: ["change_classification", "new_subscription_handling", "pending_application_handling"],
  })],
]) {
  test(`incomplete preview with ${condition} cannot prove counts`, async t => {
    const ui = await mount(t, response);
    await ui.open();
    await until(() => ui.panel().querySelector("time, [role=alert]"));
    assertNoEvidence(ui);
    assert.match(ui.panel().textContent, /服務影響未知/);
    assert.deepEqual(ui.calls.map(c => c.method), ["GET", "GET"]);
  });
}

test("a repeated digest with changed references cannot confirm the displayed preview", async t => {
  const initial = known();
  const changed = structuredClone(initial);
  changed.active_services.items[0].version++;
  const ui = await mount(t, call => Response.json(call.url.searchParams.has("expected_preview_sha256") ? changed : initial));
  let prompts = 0;
  ui.window.prompt = () => { prompts++; return null; };
  await ui.open();
  await until(() => ui.panel().textContent.includes(service));
  ui.button("確認核定此版本").click();
  await until(() => prompts || ui.panel()?.querySelector("[role=alert]"));
  assert.equal(prompts, 0);
  assertNoEvidence(ui);
  assert.match(ui.panel().textContent, /服務影響未知/);
  assert.deepEqual(ui.calls.map(c => c.method), ["GET", "GET", "GET"]);
});

test("a visible snapshot expires without a new read or any business command", async t => {
  const ui = await mount(t, () => {
    const value = known();
    value.association_snapshot.valid_until = new Date(Date.now() + 500).toISOString();
    return Response.json(value);
  });
  await ui.open();
  await until(() => ui.panel().textContent.includes(service));
  await until(() => ui.panel().textContent.includes("已過期"));
  assertNoEvidence(ui);
  assert.deepEqual(ui.calls.map(c => c.method), ["GET", "GET"]);
});

test("recheck removes old evidence immediately and never submits on revocation, drift or failure", async t => {
  let pending;
  const ui = await mount(t, call => {
    if (!call.url.searchParams.has("expected_preview_sha256")) return Response.json(known());
    return pending.promise;
  });
  let prompts = 0;
  ui.window.prompt = () => { prompts++; return "test"; };
  for (const [status, label] of [[403, "確認權限"], [404, "確認權限"], [412, "已變更"], [503, "服務影響未知"],
    [200, "服務影響未知"], [0, "服務影響未知"]]) {
    pending = Promise.withResolvers();
    await ui.open();
    await until(() => ui.panel().textContent.includes(service));
    const confirm = ui.button("確認核定此版本");
    confirm.click();
    confirm.click();
    await until(() => ui.panel().textContent.includes("查詢服務影響中"));
    assertNoEvidence(ui);
    assert.ok(confirm.disabled);
    const recheck = ui.calls.at(-1);
    assert.equal(recheck.url.searchParams.get("expected_preview_sha256"), digest);
    if (!status) pending.reject(new TypeError("network"));
    else pending.resolve(status === 200 ? Response.json(noLinks()) : problem(status));
    await until(() => ui.panel().textContent.includes(label));
    assertNoEvidence(ui);
    assert.equal(prompts, 0);
    ui.button("取消").click();
    await until(() => !ui.panel());
  }
  assert.equal(ui.calls.length, 13);
  assert.ok(ui.calls.every(c => c.method === "GET"));
});

test("the explicit recheck sends the previous digest, then a new query starts without stale evidence", async t => {
  const responses = [Response.json(known()), problem(412), Response.json(noLinks())];
  const ui = await mount(t, () => responses.shift());
  await ui.open();
  await until(() => ui.panel().textContent.includes(service));
  ui.button("重新查證服務影響").click();
  await until(() => ui.panel().textContent.includes("impact-412"));
  assertNoEvidence(ui);
  ui.button("查詢服務影響").click();
  await until(() => ui.panel().textContent.includes("待簽申辦 0 件"));
  assert.deepEqual(ui.calls.slice(1).map(c => c.url.searchParams.get("expected_preview_sha256")), [null, digest, null]);
  assert.ok(ui.calls.every(c => c.method === "GET"));
});

test("revoked actions during a read invalidate the entire selection before a list rerender", async t => {
  const pending = Promise.withResolvers();
  const selected = { ...row, allowed_actions: [...row.allowed_actions] };
  const ui = await mount(t, () => pending.promise, () => ({
    ok: true, json: async () => ({ items: [selected] }),
  }));
  await ui.open();
  await until(() => ui.calls.length === 2);
  selected.allowed_actions.length = 0;
  pending.resolve(Response.json(known()));
  await until(() => !ui.panel());
  assert.ok(!ui.button("核定此版本"));
  assert.deepEqual(ui.calls.map(c => c.method), ["GET", "GET"]);
});

for (const change of ["identity", "revision", "cancel"]) {
  test(`late successful verification cannot submit or replace the next preview after ${change} change`, async t => {
    let selected = row;
    let reads = 0;
    const pending = Promise.withResolvers();
    const ui = await mount(t, () => {
      reads++;
      if (reads === 1) return Response.json(known());
      if (reads === 2) return pending.promise; // The provider ignores abort.
      return Response.json(noLinks(selected));
    }, () => Response.json({ items: [selected] }));
    let prompts = 0;
    ui.window.prompt = () => { prompts++; return "test"; };
    await ui.open();
    await until(() => ui.panel().textContent.includes(service));
    ui.button("確認核定此版本").click();
    await until(() => reads === 2);
    const old = ui.calls.at(-1);
    if (change === "identity") {
      const control = ui.window.document.querySelector(".identity select");
      control.value = "second";
      control.dispatchEvent(new ui.window.Event("change", { bubbles: true }));
    } else if (change === "revision") {
      selected = { ...row, version: 8, snapshot_version: 4, source_snapshot_sha256: "b".repeat(64) };
      ui.window.document.querySelector(".catalog-header button").click();
    } else {
      ui.button("取消").click();
    }
    await until(() => !ui.panel() && ui.button("核定此版本") && (change === "cancel" || ui.calls.length === 4));
    assert.ok(old.signal.aborted);
    await ui.open();
    await until(() => ui.panel().textContent.includes("既有服務 0 件"));
    const latest = ui.calls.at(-1);
    assert.ok(latest.headers.get("Authorization") === (change === "identity" ? "synthetic-second" : "synthetic-first"));
    assert.equal(latest.url.searchParams.get("expected_version"), String(selected.version));
    assert.equal(latest.url.searchParams.get("expected_source_snapshot_sha256"), selected.source_snapshot_sha256);
    assert.equal(latest.url.searchParams.has("expected_preview_sha256"), false);
    pending.resolve(Response.json(known()));
    await delay(20);
    assert.equal(prompts, 0);
    assert.equal(reads, 3);
    assert.match(ui.panel().textContent, /既有服務 0 件/);
    assert.ok(!ui.panel().textContent.includes(service));
    assert.ok(ui.calls.every(c => c.method === "GET"));
  });
}

for (const access of ["known", "denied"]) {
  test(`explicit review with ${access} preview keeps If-Match, one evidence upload and one command`, async t => {
    const ui = await mount(t, call => {
      if (call.url.pathname === "/internal/platform/world/assets") return Response.json({ asset_id: "proof" });
      if (call.url.pathname === `${list}/${row.id}/reviews`) return Response.json({ ...row, version: 8 });
      return access === "known" ? Response.json(value) : problem(403);
    });
    const value = known();
    let prompts = 0;
    ui.window.prompt = () => { prompts++; return "check"; };
    await ui.open();
    await until(() => ui.panel().textContent.includes(access === "known" ? service : "impact-403"));
    if (access === "denied") assertNoEvidence(ui);
    assert.equal(prompts, 0);
    assert.equal(ui.calls.length, 2);
    const confirm = ui.button("確認核定此版本");
    confirm.click();
    confirm.click();
    await until(() => !ui.panel() && ui.calls.at(-1).url.pathname === list);
    assert.equal(prompts, 0);
    const queries = ui.calls.filter(c => c.url.pathname.endsWith("/service-impact"));
    assert.deepEqual(queries.map(c => c.url.searchParams.get("expected_preview_sha256")),
      access === "known" ? [null, digest] : [null]);
    const writes = ui.calls.filter(c => c.method !== "GET");
    assert.deepEqual(writes.map(c => [c.method, c.url.pathname]), [
      ["POST", "/internal/platform/world/assets"], ["POST", `${list}/${row.id}/reviews`],
    ]);
    assert.equal(writes[1].headers.get("If-Match"), '"7"');
    assert.match(writes[1].headers.get("Idempotency-Key"), /^review_portfolio_catalog:[a-f0-9-]+$/);
    assert.deepEqual(JSON.parse(writes[1].body), {
      action: "compliance_approved", reason_code: "catalog_review_completed", evidence_ref: "proof",
      // The decision records which affected services the reviewer saw.
      ...(access === "known" && { service_impact_sha256: digest }),
    });
  });
}
