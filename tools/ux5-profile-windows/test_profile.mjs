import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  CORRECTION_ADAPTER_NAME,
  CORRECTION_PROVIDER_MECHANISM,
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TENANT_ID,
  SCHEMA,
  SCOPES,
  hasOriginalId,
  hasOriginalVersion,
  validateEvidenceBundle,
} from "./profile.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const RUN_PY = resolve(HERE, "run_profile.py");
const TOOL_SHA = "2222222222222222222222222222222222222222";

// Minimal syntactically valid 1440x900 PNG header + footer matching run_profile.py checks.
const PNG_1440_900 = Buffer.concat([
  Buffer.from("89504e470d0a1a0a0000000d49484452000005a000000384", "hex"),
  Buffer.from("0806000000", "hex"),
  Buffer.from("0000000049454e44ae426082", "hex"),
]);
const PNG_BAD_SIZE = Buffer.concat([
  Buffer.from("89504e470d0a1a0a0000000d494844520000040000000300", "hex"),
  Buffer.from("0806000000", "hex"),
  Buffer.from("0000000049454e44ae426082", "hex"),
]);
const PNG_SHA = createHash("sha256").update(PNG_1440_900).digest("hex");

function sha256(buf) {
  return createHash("sha256").update(buf).digest("hex");
}

function makeItem(id, images) {
  const before = `${id}-before.png`;
  const after = `${id}-after.png`;
  images[before] = PNG_SHA;

  const customerId = "10000000-0000-4000-8000-000000000001";
  const rid = "20000000-0000-4000-8000-000000000002";
  const caseId = "30000000-0000-4000-8000-000000000003";

  if (id === "S00.2.restricted_processing") {
    return {
      id,
      status: "not_run",
      roles_used: ["cms-operator"],
      ui_interactions: [],
      assertions: [
        { source: "dom", description: "customer status is prospect, not blocked", expected: "客戶狀態 prospect", actual: "客戶狀態 prospect", passed: true },
      ],
      viewport_checks: [
        { label: "customer-header", screenshot: before, in_viewport: true, viewport: { width: 1440, height: 900 }, box: { x: 40, y: 80, width: 600, height: 120 } },
      ],
      http_responses: [{ method: "GET", path: `/api/v1/customers/${customerId}/360`, status: 200, actor: "cms-operator" }],
      original_ids: { customer_id: customerId, version: 1 },
      synthetic_provider_trigger: null,
      screenshots: { before: { file: before, sha256: PNG_SHA }, after: null, failure: null, extra: [] },
      first_failure_assertion: null,
      defect_classification: null,
      not_run_reason: "畫面顯示「客戶狀態 prospect」，無正式 HTTP 或事件入口可將客戶狀態設為 restricted/blocked",
      missing_prerequisites: ["將客戶設為 restricted/blocked 的正式 API 或事件消費入口（目前 repo 僅有讀取與篩選邏輯）"],
    };
  }
  images[after] = PNG_SHA;

  let httpResponses = [
    {
      method: "POST",
      path: `/api/v1/legendflow/registrations/${rid}/reviews`,
      status: 201,
      actor: "cms-operator",
      if_match: '"1"',
      request_body: { conclusion: "accepted" },
    },
  ];
  let domActual = "已完成核對・固定核對第 1 版";
  let trigger = null;

  if (id === "S01.1.version_updated") {
    httpResponses = [
      {
        method: "POST",
        path: `/api/v1/legendflow/registrations/${rid}/reviews`,
        status: 412,
        actor: "cms-operator",
        if_match: '"1"',
        request_body: { conclusion: "not_accepted", item_codes: ["horizon"], reason_code: "期限與用途不一致" },
      },
    ];
    domActual = "網站已有新版，本次結果尚未送出";
  } else if (id === "S01.2.pending_submit" || id === "S01.2.open_request_exists") {
    httpResponses = [
      {
        method: "POST",
        path: `/api/v1/legendflow/registrations/${rid}/correction-requests`,
        status: 202,
        actor: "cms-operator",
        if_match: '"1"',
        request_body: { requested_fields: ["horizon"], reason_code: "請確認期限" },
      },
    ];
    domActual = id === "S01.2.pending_submit" ? "網站通知已送出" : "補充原要求";
  } else if (id === "S01.2.notification_pending") {
    httpResponses = [
      {
        method: "POST",
        path: `/api/v1/legendflow/registrations/${rid}/correction-requests`,
        status: 202,
        actor: "cms-operator",
        if_match: '"1"',
        request_body: { requested_fields: ["horizon"], reason_code: "請確認通知待查期限" },
      },
    ];
    domActual = "通知結果待查。請查詢原筆，核對網站回執。";
    trigger = {
      mechanism: CORRECTION_PROVIDER_MECHANISM,
      adapter: CORRECTION_ADAPTER_NAME,
      failure_mode: "timeout",
      note: "合成 provider 逾時，未寄出任何通知",
    };
  } else if (id === "S01.2.identity_unresolved") {
    httpResponses = [
      {
        method: "POST",
        path: `/api/v1/customer-merges/${caseId}/decision`,
        status: 200,
        actor: "cms-supervisor",
        if_match: '"1"',
        request_body: { decision: "request_changes", reason_code: "仍無法確認本人" },
      },
    ];
    domActual = "身分待釐清，等待本人驗證依據";
  }

  return {
    id,
    status: "passed",
    roles_used: id === "S01.2.identity_unresolved" ? ["cms-supervisor", "cms-operator"] : ["cms-operator"],
    ui_interactions: [{ type: "click", target: "button:完成本次核對" }],
    assertions: [
      { source: "dom", description: "status text", expected: domActual, actual: domActual, passed: true },
    ],
    viewport_checks: [
      { label: "main-panel", screenshot: before, in_viewport: true, viewport: { width: 1440, height: 900 }, box: { x: 20, y: 80, width: 600, height: 120 } },
    ],
    http_responses: httpResponses,
    original_ids: { customer_id: customerId, registration_id: rid, version: 1 },
    synthetic_provider_trigger: trigger,
    screenshots: {
      before: { file: before, sha256: PNG_SHA },
      after: { file: after, sha256: PNG_SHA },
      failure: null,
      extra: [],
    },
    first_failure_assertion: null,
    defect_classification: null,
    not_run_reason: null,
    missing_prerequisites: [],
  };
}

function makeBundle(scope, mutate = null) {
  const images = {};
  const items = SCOPES[scope].map(id => makeItem(id, images));
  if (mutate) mutate(items, images);
  return {
    schema: SCHEMA,
    product_sha: EXPECTED_PRODUCT_SHA,
    tool_sha: TOOL_SHA,
    scope,
    run_id: "test-run-1",
    attempt: "1",
    fixture_session_id: "00000000-0000-4000-8000-999999999999",
    browser: { brand: "Microsoft Edge", version: "130.0.0.0" },
    items,
    images,
  };
}

function writeEvidenceDir(bundle, { extraPngs = [], overridePngs = {}, receiptOverride = null } = {}) {
  const dir = mkdtempSync(join(tmpdir(), "ux5-prof-test-"));
  for (const name of Object.keys(bundle.images)) {
    writeFileSync(join(dir, name), overridePngs[name] ?? PNG_1440_900);
  }
  for (const [name, buf] of extraPngs) {
    writeFileSync(join(dir, name), buf);
  }
  const profileRaw = Buffer.from(JSON.stringify(bundle, null, 2), "utf8");
  writeFileSync(join(dir, "profile.json"), profileRaw);
  const counts = { total: 0, passed: 0, failed: 0, not_run: 0 };
  for (const item of bundle.items) {
    counts.total += 1;
    counts[item.status] += 1;
  }
  const receipt = {
    schema: SCHEMA,
    product_sha: EXPECTED_PRODUCT_SHA,
    tool_sha: TOOL_SHA,
    scope: bundle.scope,
    run_id: bundle.run_id,
    attempt: bundle.attempt,
    fixture_session_id: bundle.fixture_session_id,
    tenant_id: EXPECTED_TENANT_ID,
    profile_file: "profile.json",
    profile_sha256: sha256(profileRaw),
    images: bundle.images,
    counts,
    visual_review_required: true,
    acceptance: "pending",
    ...(receiptOverride ?? {}),
  };
  const receiptRaw = Buffer.from(JSON.stringify(receipt, null, 2), "utf8");
  writeFileSync(join(dir, "receipt.json"), receiptRaw);
  return { dir, receiptSha: sha256(receiptRaw) };
}

function runPyVerify(dir, receiptSha, scope, { productSha = EXPECTED_PRODUCT_SHA, toolSha = TOOL_SHA, allowFailures = false } = {}) {
  const args = [
    "-B", RUN_PY, "--verify",
    "--output", dir,
    "--product-sha", productSha,
    "--tool-sha", toolSha,
    "--scope", scope,
    "--sha256", receiptSha,
  ];
  if (allowFailures) args.push("--allow-item-failures");
  const res = spawnSync("python3", args, { encoding: "utf8" });
  return { code: res.status ?? 2, stdout: res.stdout ?? "", stderr: res.stderr ?? "" };
}

test("valid s01-1-reviewable and full (14 items) bundles pass JS and Python verifiers", () => {
  for (const scope of ["s01-1-reviewable", "full"]) {
    const bundle = makeBundle(scope);
    assert.deepEqual(validateEvidenceBundle(bundle, scope), [], `JS failed for ${scope}`);
    const { dir, receiptSha } = writeEvidenceDir(bundle);
    try {
      const py = runPyVerify(dir, receiptSha, scope);
      assert.equal(py.code, 0, `${scope}: ${py.stderr}`);
      const parsed = JSON.parse(py.stdout.trim());
      assert.equal(parsed.verified, true);
      assert.equal(parsed.counts.total, SCOPES[scope].length);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

test("hasOriginalId and hasOriginalVersion reject missing or *_version_id keys", () => {
  assert.equal(hasOriginalId({}), false);
  assert.equal(hasOriginalId({ customer_id: "" }), false);
  assert.equal(hasOriginalId({ customer_id: "c-1" }), true);
  assert.equal(hasOriginalId({ registration_id: "r-1" }), true);
  assert.equal(hasOriginalVersion({ package_version_id: "uuid" }), false);
  assert.equal(hasOriginalVersion({ version: "1" }), false);
  assert.equal(hasOriginalVersion({ version: 0 }), false);
  assert.equal(hasOriginalVersion({ version: 1 }), true);
  assert.equal(hasOriginalVersion({ registration_version: 2 }), true);
});

test("negative bundle mutations fail both JS and Python verifiers", () => {
  const cases = [
    ["missing item", (items) => { items.pop(); }, /missing item id/],
    ["duplicate item", (items) => { items.push({ ...items[0] }); }, /duplicate item id/],
    ["unexpected item", (items) => { items.push({ ...items[0], id: "S99.unknown" }); }, /unexpected or missing item id/],
    ["API-only passed", (items) => { items[0].assertions = [{ source: "api", description: "ok", passed: true }]; }, /DOM assertion/],
    ["passed missing roles_used", (items) => { items[0].roles_used = []; }, /roles_used/],
    ["passed missing customer/registration id", (items) => { items[0].original_ids = { version: 1 }; }, /customer_id or registration_id/],
    ["passed missing integer version", (items) => { items[0].original_ids = { customer_id: "c-1", package_version_id: "uuid" }; }, /integer version/],
    ["passed missing http_responses", (items) => { items[0].http_responses = []; }, /http_responses/],
    ["UI write missing request_body", (items) => { delete items[0].http_responses[0].request_body; }, /request_body/],
    ["versioned write missing if_match", (items) => { delete items[0].http_responses[0].if_match; }, /If-Match/],
    ["sync-investigations write missing if_match", (items) => {
      const target = items.find(i => i.id === "S01.1.unreadable_document");
      target.http_responses = [{
        method: "POST",
        path: "/api/v1/legendflow/registrations/20000000-0000-4000-8000-000000000002/sync-investigations",
        status: 201,
        actor: "cms-operator",
        request_body: { reason_code: "local_original_unverified" },
      }];
    }, /If-Match/],
    ["unexpected 422 write marked passed", (items) => { items.find(i => i.id === "S01.2.pending_submit").http_responses[0].status = 422; }, /unexpected write failure|POST \/correction-requests/],
    ["viewport out of 1440x900", (items) => { items[0].viewport_checks[0].box = { x: 10, y: 850, width: 400, height: 120 }; }, /outside 1440x900/],
    ["viewport in_viewport false", (items) => { items[0].viewport_checks[0].in_viewport = false; }, /not in viewport/],
    ["not_run missing reason", (items) => { items.find(i => i.id === "S00.2.restricted_processing").not_run_reason = ""; }, /not_run_reason/],
    ["not_run missing prereqs", (items) => { items.find(i => i.id === "S00.2.restricted_processing").missing_prerequisites = []; }, /missing_prerequisites/],
    ["identity_unresolved auto-merge approve forbidden", (items) => { items.find(i => i.id === "S01.2.identity_unresolved").http_responses[0].request_body.decision = "approve"; }, /auto-merge forbidden/],
    ["notification_pending missing trigger", (items) => { items.find(i => i.id === "S01.2.notification_pending").synthetic_provider_trigger = null; }, /synthetic_provider_trigger/],
    ["notification_pending missing DOM text", (items) => { items.find(i => i.id === "S01.2.notification_pending").assertions[0].actual = "已送出"; }, /通知結果待查/],
    ["screenshot digest mismatch in images map", (items, images) => { images["S01.1.reviewable-before.png"] = "f".repeat(64); }, /digest mismatch/],
  ];

  for (const [label, mutate, re] of cases) {
    const bundle = makeBundle("full", mutate);
    const jsErrors = validateEvidenceBundle(bundle, "full");
    assert.ok(jsErrors.some(e => re.test(e)), `JS should reject ${label}, got: ${jsErrors.join("; ")}`);
    const { dir, receiptSha } = writeEvidenceDir(bundle);
    try {
      const py = runPyVerify(dir, receiptSha, "full");
      assert.notEqual(py.code, 0, `Python should reject ${label}`);
      assert.match(py.stderr, re, `Python stderr mismatch for ${label}`);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

test("wrong SHA, tampered PNG, bad PNG size, unreferenced PNG and cross-run splicing fail Python verifier", () => {
  const bundle = makeBundle("s01-1-reviewable");
  const base = writeEvidenceDir(bundle);
  try {
    assert.notEqual(runPyVerify(base.dir, "0".repeat(64), "s01-1-reviewable").code, 0);
    assert.notEqual(runPyVerify(base.dir, base.receiptSha, "s01-1-reviewable", { productSha: "1".repeat(40) }).code, 0);
    assert.notEqual(runPyVerify(base.dir, base.receiptSha, "s01-1-reviewable", { toolSha: "3".repeat(40) }).code, 0);
  } finally {
    rmSync(base.dir, { recursive: true, force: true });
  }

  const tampered = writeEvidenceDir(bundle, {
    overridePngs: { "S01.1.reviewable-before.png": Buffer.concat([PNG_1440_900, Buffer.from("x")]) },
  });
  try {
    const py = runPyVerify(tampered.dir, tampered.receiptSha, "s01-1-reviewable");
    assert.notEqual(py.code, 0);
    assert.match(py.stderr, /PNG truncated|digest mismatch/);
  } finally {
    rmSync(tampered.dir, { recursive: true, force: true });
  }

  const wrongSize = writeEvidenceDir(bundle, {
    overridePngs: { "S01.1.reviewable-before.png": PNG_BAD_SIZE },
  });
  try {
    const py = runPyVerify(wrongSize.dir, wrongSize.receiptSha, "s01-1-reviewable");
    assert.notEqual(py.code, 0);
    assert.match(py.stderr, /not 1440x900/);
  } finally {
    rmSync(wrongSize.dir, { recursive: true, force: true });
  }

  const spliced = writeEvidenceDir(bundle, {
    extraPngs: [["stray-from-other-run.png", PNG_1440_900]],
  });
  try {
    const py = runPyVerify(spliced.dir, spliced.receiptSha, "s01-1-reviewable");
    assert.notEqual(py.code, 0);
    assert.match(py.stderr, /unreferenced PNG/);
  } finally {
    rmSync(spliced.dir, { recursive: true, force: true });
  }

  const crossSession = writeEvidenceDir(bundle, {
    receiptOverride: { fixture_session_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" },
  });
  try {
    const py = runPyVerify(crossSession.dir, crossSession.receiptSha, "s01-1-reviewable");
    assert.notEqual(py.code, 0);
    assert.match(py.stderr, /cross-run mismatch on fixture_session_id/);
  } finally {
    rmSync(crossSession.dir, { recursive: true, force: true });
  }
});

test("failed item causes strict verify to fail and --allow-item-failures to succeed", () => {
  const bundle = makeBundle("s01-1-reviewable", (items) => {
    const item = items[0];
    item.status = "failed";
    item.defect_classification = "product";
    item.first_failure_assertion = "POST /reviews returned 422 instead of 201";
    item.http_responses[0].status = 422;
    item.assertions[0].passed = false;
  });
  assert.deepEqual(validateEvidenceBundle(bundle, "s01-1-reviewable"), []);
  const { dir, receiptSha } = writeEvidenceDir(bundle);
  try {
    const strict = runPyVerify(dir, receiptSha, "s01-1-reviewable");
    assert.notEqual(strict.code, 0);
    assert.match(strict.stderr, /1 failed item/);
    const integrity = runPyVerify(dir, receiptSha, "s01-1-reviewable", { allowFailures: true });
    assert.equal(integrity.code, 0, integrity.stderr);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("apply_correction_adapter_mode and process_correction_mode_file validate tenant and mode", () => {
  const script = `
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import run_profile as rp

class FakeAdapter:
    is_fake = True
    def __init__(self):
        self.failure_mode = None

adapter = FakeAdapter()
with tempfile.TemporaryDirectory() as tmp:
    tdir = Path(tmp)
    req = tdir / "correction-mode-request.json"
    ack = tdir / "correction-mode-ack.json"

    for bad in (
        {"tenant_id": "00000000-0000-4000-8000-000000000000", "failure_mode": "timeout"},
        {"tenant_id": rp.EXPECTED_TENANT_ID, "failure_mode": "drop_db"},
        {"tenant_id": rp.EXPECTED_TENANT_ID},
    ):
        req.write_text(json.dumps(bad), encoding="utf-8")
        assert rp.process_correction_mode_file(adapter, req, ack) is True
        assert not req.exists()
        assert json.loads(ack.read_text(encoding="utf-8"))["ok"] is False
        assert adapter.failure_mode is None

    req.write_text(json.dumps({"tenant_id": rp.EXPECTED_TENANT_ID, "failure_mode": "timeout"}), encoding="utf-8")
    assert rp.process_correction_mode_file(adapter, req, ack) is True
    assert adapter.failure_mode == "timeout"
    assert json.loads(ack.read_text(encoding="utf-8"))["ok"] is True

    req.write_text(json.dumps({"tenant_id": rp.EXPECTED_TENANT_ID, "failure_mode": None}), encoding="utf-8")
    assert rp.process_correction_mode_file(adapter, req, ack) is True
    assert adapter.failure_mode is None
    print("OK")
`;
  const out = execFileSync("python3", ["-B", "-c", script, HERE], { encoding: "utf8" }).trim();
  assert.equal(out, "OK");
});
