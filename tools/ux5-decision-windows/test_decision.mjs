import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  EXPECTED_PRODUCT_SHA,
  SCHEMA,
  SCOPES,
  WITHDRAWAL_TRIGGER_MECHANISM,
  canonicalHash,
  expectedUtcFromTaipei,
  hasOriginalId,
  hasOriginalVersion,
  matchesTaipeiDisplay,
  utcIso,
  validateDueAtRequest,
  validateEvidenceBundle,
} from "./decision.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const RUN_PY = resolve(HERE, "run_decision.py");
const TOOL_SHA = "1111111111111111111111111111111111111111";

// Minimal syntactically valid 1440x900 PNG header + footer matching run_decision.py checks.
const PNG_1440_900 = Buffer.concat([
  Buffer.from("89504e470d0a1a0a0000000d49484452000005a000000384", "hex"),
  Buffer.from("0806000000", "hex"),
  Buffer.from("0000000049454e44ae426082", "hex"),
]);
const PNG_SHA = createHash("sha256").update(PNG_1440_900).digest("hex");

function sha256(buf) {
  return createHash("sha256").update(buf).digest("hex");
}

function makePassedItem(id, images) {
  const before = `${id}-before.png`;
  const after = `${id}-after.png`;
  images[before] = PNG_SHA;
  images[after] = PNG_SHA;
  const isWithdrawn = id === "S05.2.source_withdrawn";
  const isAwaiting = id === "S05.2.awaiting_source";
  const eventId = "00000000-0000-4000-8000-000000000001";
  const caseId = "00000000-0000-4000-8000-000000000002";
  const assertions = [
    { source: "api", description: isWithdrawn ? "POST 409 withdrawn" : "POST 200", expected: isWithdrawn ? "409" : "200", actual: isWithdrawn ? "409" : "200", passed: true },
    {
      source: "dom",
      description: "status text",
      expected: isWithdrawn ? "已撤回 / 來源已撤銷" : "待選研究",
      actual: isWithdrawn ? "已撤回 / 來源已撤銷" : "待選研究",
      passed: true,
    },
  ];
  if (isAwaiting) {
    assertions.push({
      source: "api",
      description: "request_evidence sends UTC Z due_at matching Taipei input",
      expected: "2026-12-26T18:54:00.000Z",
      actual: "2026-12-26T18:54:00.000Z",
      passed: true,
    });
  }
  return {
    id,
    status: "passed",
    roles_used: isWithdrawn ? ["research-supervisor"] : ["analyst"],
    ui_interactions: isWithdrawn
      ? [
          { type: "select", target: "combobox:選擇操作=take" },
          { type: "click", target: "button:確認送出" },
        ]
      : [{ type: "click", target: "button:確認送出" }],
    assertions,
    viewport_checks: [
      {
        label: "brief",
        in_viewport: true,
        viewport: { width: 1440, height: 900 },
        box: { x: 40, y: 120, width: 600, height: 80 },
      },
    ],
    http_responses: [
      {
        method: "POST",
        path: "/api/v1/decision-cases/1/actions",
        status: isWithdrawn ? 409 : 200,
        if_match: '"1"',
        ...(isWithdrawn ? {} : { etag: '"2"' }),
      },
    ],
    original_ids: { event_id: eventId, case_id: caseId, event_version: 1, version: 2 },
    synthetic_source_trigger: isWithdrawn
      ? {
          mechanism: WITHDRAWAL_TRIGGER_MECHANISM,
          state: "withdrawn",
          event_id: eventId,
          event_version: 1,
          source_version: 2,
          source_time: "2026-12-25T15:00:00Z",
          closure_operation: "POST /api/v1/decision-cases/{id}/actions (action=take -> 409 DECISION_SOURCE_WITHDRAWN)",
          note: "合成來源觸發測試資料",
        }
      : null,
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

function makeBundle(scope, mutateItems = null) {
  const images = {};
  const items = SCOPES[scope].map(id => makePassedItem(id, images));
  if (mutateItems) mutateItems(items, images);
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

function writeEvidenceDir(bundle, extraPngs = []) {
  const dir = mkdtempSync(join(tmpdir(), "ux5-dec-test-"));
  for (const name of Object.keys(bundle.images)) {
    writeFileSync(join(dir, name), PNG_1440_900);
  }
  for (const [name, buf] of extraPngs) {
    writeFileSync(join(dir, name), buf);
  }
  const decisionRaw = Buffer.from(JSON.stringify(bundle, null, 2), "utf8");
  writeFileSync(join(dir, "decision.json"), decisionRaw);
  const counts = { total: 0, passed: 0, failed: 0, not_run: 0 };
  for (const item of bundle.items) {
    counts.total += 1;
    counts[item.status] += 1;
  }
  const receipt = {
    schema: SCHEMA,
    product_sha: bundle.product_sha,
    tool_sha: bundle.tool_sha,
    scope: bundle.scope,
    run_id: bundle.run_id,
    attempt: bundle.attempt,
    fixture_session_id: bundle.fixture_session_id,
    decision_file: "decision.json",
    decision_sha256: sha256(decisionRaw),
    images: bundle.images,
    counts,
    visual_review_required: true,
    acceptance: "pending",
  };
  const receiptRaw = Buffer.from(JSON.stringify(receipt, null, 2), "utf8");
  writeFileSync(join(dir, "receipt.json"), receiptRaw);
  return { dir, receiptSha: sha256(receiptRaw) };
}

function runPyVerify(dir, receiptSha, scope, { productSha = EXPECTED_PRODUCT_SHA, toolSha = TOOL_SHA, allowFailures = false } = {}) {
  const args = ["-B", RUN_PY, "--verify", "--output", dir, "--product-sha", productSha, "--tool-sha", toolSha, "--scope", scope, "--sha256", receiptSha];
  if (allowFailures) args.push("--allow-item-failures");
  try {
    const out = execFileSync("python3", args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
    return { code: 0, stdout: out, stderr: "" };
  } catch (err) {
    return { code: err.status ?? 1, stdout: err.stdout || "", stderr: err.stderr || "" };
  }
}

test("canonicalHash matches Python modules.pantheon_intake canonical_hash rules", () => {
  const sample = { z: "合成測試", a: [{ d: 2, b: 1 }], m: null };
  const pyOut = execFileSync(
    "python3",
    [
      "-B",
      "-c",
      "import hashlib, json, sys; v=json.loads(sys.argv[1]); print(hashlib.sha256(json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest())",
      JSON.stringify(sample),
    ],
    { encoding: "utf8" },
  ).trim();
  assert.equal(canonicalHash(sample), pyOut);
});

test("hasOriginalId and hasOriginalVersion reject UUID-only *_version_id keys", () => {
  assert.equal(hasOriginalId({ event_id: "e1" }), true);
  assert.equal(hasOriginalId({ case_id: "c1" }), true);
  assert.equal(hasOriginalId({ report_id: "r1" }), false);
  assert.equal(hasOriginalVersion({ report_version_id: "00000000-0000-4000-8000-000000000001" }), false);
  assert.equal(hasOriginalVersion({ version: 0 }), false);
  assert.equal(hasOriginalVersion({ version: "1" }), false);
  assert.equal(hasOriginalVersion({ event_version: 1 }), true);
  assert.equal(hasOriginalVersion({ version: 2 }), true);
});

test("valid s05-1-reviewable and full bundles pass JS and Python verification", () => {
  for (const scope of ["s05-1-reviewable", "full"]) {
    const bundle = makeBundle(scope);
    assert.deepEqual(validateEvidenceBundle(bundle, scope), []);
    const { dir, receiptSha } = writeEvidenceDir(bundle);
    try {
      const res = runPyVerify(dir, receiptSha, scope);
      assert.equal(res.code, 0, res.stderr);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

test("rejects missing item, duplicate item, wrong product_sha, and invalid tool_sha", () => {
  const missing = makeBundle("full", items => { items.pop(); });
  assert.ok(validateEvidenceBundle(missing, "full").some(e => e.includes("missing id")));

  const dup = makeBundle("s05-1-reviewable", items => { items.push(structuredClone(items[0])); });
  assert.ok(validateEvidenceBundle(dup, "s05-1-reviewable").some(e => e.includes("duplicate id")));

  const badProd = makeBundle("s05-1-reviewable");
  badProd.product_sha = "0".repeat(40);
  assert.ok(validateEvidenceBundle(badProd, "s05-1-reviewable").some(e => e.includes("wrong product_sha")));

  const badTool = makeBundle("s05-1-reviewable");
  badTool.tool_sha = "not-a-sha";
  assert.ok(validateEvidenceBundle(badTool, "s05-1-reviewable").some(e => e.includes("invalid tool_sha")));

  for (const [bundle, scope, re, opts] of [
    [missing, "full", /missing item ids/, {}],
    [dup, "s05-1-reviewable", /duplicate item id/, {}],
    [badProd, "s05-1-reviewable", /product_sha mismatch/, { productSha: badProd.product_sha }],
    [badTool, "s05-1-reviewable", /invalid tool_sha/, { toolSha: badTool.tool_sha }],
    [makeBundle("s05-1-reviewable"), "s05-1-reviewable", /receipt tool_sha mismatch/, { toolSha: "2".repeat(40) }],
  ]) {
    const { dir, receiptSha } = writeEvidenceDir(bundle);
    try {
      const res = runPyVerify(dir, receiptSha, scope, opts);
      assert.notEqual(res.code, 0);
      assert.match(res.stderr, re);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

test("rejects screenshot digest mismatch and extra unreferenced PNG (cross-run splicing)", () => {
  const badDigest = makeBundle("s05-1-reviewable", items => {
    items[0].screenshots.after.sha256 = "f".repeat(64);
  });
  assert.ok(validateEvidenceBundle(badDigest, "s05-1-reviewable").some(e => e.includes("digest mismatch")));

  const badDigestWrite = writeEvidenceDir(badDigest);
  try {
    const res = runPyVerify(badDigestWrite.dir, badDigestWrite.receiptSha, "s05-1-reviewable");
    assert.notEqual(res.code, 0);
    assert.match(res.stderr, /digest mismatch/);
  } finally {
    rmSync(badDigestWrite.dir, { recursive: true, force: true });
  }

  const tamperedBundle = makeBundle("s05-1-reviewable");
  const tamperedWrite = writeEvidenceDir(tamperedBundle);
  try {
    const targetName = tamperedBundle.items[0].screenshots.after.file;
    const tamperedPng = Buffer.concat([
      Buffer.from("89504e470d0a1a0a0000000d49484452000005a000000384", "hex"),
      Buffer.from("0806000001", "hex"),
      Buffer.from("0000000049454e44ae426082", "hex"),
    ]);
    writeFileSync(join(tamperedWrite.dir, targetName), tamperedPng);
    const res = runPyVerify(tamperedWrite.dir, tamperedWrite.receiptSha, "s05-1-reviewable");
    assert.notEqual(res.code, 0);
    assert.match(res.stderr, /digest mismatch on disk/);
  } finally {
    rmSync(tamperedWrite.dir, { recursive: true, force: true });
  }

  const bundle = makeBundle("s05-1-reviewable");
  const { dir, receiptSha } = writeEvidenceDir(bundle, [["spliced.png", PNG_1440_900]]);
  try {
    const res = runPyVerify(dir, receiptSha, "s05-1-reviewable");
    assert.notEqual(res.code, 0);
    assert.match(res.stderr, /unreferenced PNG/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("rejects API-only passed, missing role/id/version/http_responses, and off-viewport checks", () => {
  const apiOnly = makeBundle("s05-1-reviewable", items => {
    items[0].assertions = [{ source: "api", description: "only api", expected: "200", actual: "200", passed: true }];
  });
  assert.ok(validateEvidenceBundle(apiOnly, "s05-1-reviewable").some(e => e.includes("DOM assertion")));

  const noRole = makeBundle("s05-1-reviewable", items => { items[0].roles_used = []; });
  assert.ok(validateEvidenceBundle(noRole, "s05-1-reviewable").some(e => e.includes("roles_used")));

  const noId = makeBundle("s05-1-reviewable", items => { items[0].original_ids = { version: 1 }; });
  assert.ok(validateEvidenceBundle(noId, "s05-1-reviewable").some(e => e.includes("event_id or case_id")));

  const uuidOnlyVer = makeBundle("s05-1-reviewable", items => {
    items[0].original_ids = { event_id: "e1", report_version_id: "00000000-0000-4000-8000-000000000001" };
  });
  assert.ok(validateEvidenceBundle(uuidOnlyVer, "s05-1-reviewable").some(e => e.includes("original version")));

  const noHttp = makeBundle("s05-1-reviewable", items => { items[0].http_responses = []; });
  assert.ok(validateEvidenceBundle(noHttp, "s05-1-reviewable").some(e => e.includes("http_responses")));

  const offVp = makeBundle("s05-1-reviewable", items => {
    items[0].viewport_checks[0].box.y = 880;
    items[0].viewport_checks[0].box.height = 100;
  });
  assert.ok(validateEvidenceBundle(offVp, "s05-1-reviewable").some(e => e.includes("outside 1440x900")));

  const badVpShot = makeBundle("s05-1-reviewable", items => {
    items[0].viewport_checks[0].screenshot = "nonexistent.png";
  });
  assert.ok(validateEvidenceBundle(badVpShot, "s05-1-reviewable").some(e => e.includes("screenshot invalid or missing")));
  assert.equal(SCOPES.full.at(-1), "S05.2.source_withdrawn");
});

test("enforces not_run reason/prerequisites and failed item behavior", () => {
  const badNotRun = makeBundle("s05-1-reviewable", items => {
    items[0].status = "not_run";
    items[0].not_run_reason = "";
    items[0].missing_prerequisites = [];
  });
  assert.ok(validateEvidenceBundle(badNotRun, "s05-1-reviewable").some(e => e.includes("not_run_reason")));

  const badFailed = makeBundle("s05-1-reviewable", items => {
    items[0].status = "failed";
    items[0].first_failure_assertion = "";
    items[0].defect_classification = "unknown";
  });
  const failErrs = validateEvidenceBundle(badFailed, "s05-1-reviewable");
  assert.ok(failErrs.some(e => e.includes("first_failure_assertion")));
  assert.ok(failErrs.some(e => e.includes("defect_classification")));

  const validFailed = makeBundle("s05-1-reviewable", items => {
    items[0].status = "failed";
    items[0].first_failure_assertion = "DOM text mismatch";
    items[0].defect_classification = "product";
  });
  assert.deepEqual(validateEvidenceBundle(validFailed, "s05-1-reviewable"), []);
  const { dir, receiptSha } = writeEvidenceDir(validFailed);
  try {
    assert.notEqual(runPyVerify(dir, receiptSha, "s05-1-reviewable").code, 0);
    assert.equal(runPyVerify(dir, receiptSha, "s05-1-reviewable", { allowFailures: true }).code, 0);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("utcIso emits UTC Z timestamps and never +08:00", () => {
  const value = utcIso(48);
  assert.match(value, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/);
  assert.ok(!value.includes("+08:00"));
});

test("EXPECTED_PRODUCT_SHA pins PR 587 merge SHA and rejects historical Phase 1 SHA", () => {
  assert.equal(EXPECTED_PRODUCT_SHA, "5af322fbb05a061fa95d67bbf01f0302f9c6b218");
  // Historical Phase 1 PRODUCT_SHA (pre-PR #587) must be rejected by both JS and Python verifiers.
  const historicalSha = "5c92bb0dbfc2e2fd26f251af58ea3d458e212257";
  const staleBundle = makeBundle("s05-1-reviewable");
  staleBundle.product_sha = historicalSha;
  assert.ok(validateEvidenceBundle(staleBundle, "s05-1-reviewable").some(e => e.includes("wrong product_sha")));
  const { dir, receiptSha } = writeEvidenceDir(staleBundle);
  try {
    const res = runPyVerify(dir, receiptSha, "s05-1-reviewable", { productSha: historicalSha });
    assert.notEqual(res.code, 0);
    assert.match(res.stderr, /product_sha mismatch/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("due_at UTC Z validation and Taipei display matching enforce exact timezone semantics", () => {
  assert.equal(expectedUtcFromTaipei("2026-12-27T02:54"), "2026-12-26T18:54:00.000Z");
  assert.equal(expectedUtcFromTaipei("2026-12-27T14:05"), "2026-12-27T06:05:00.000Z");
  assert.equal(expectedUtcFromTaipei("bad"), "");

  assert.equal(validateDueAtRequest("2026-12-26T18:54:00.000Z", "2026-12-27T02:54"), true);
  assert.equal(validateDueAtRequest("2026-12-26T18:54:00Z", "2026-12-27T02:54"), true);
  assert.equal(validateDueAtRequest("2026-12-27T02:54:00+08:00", "2026-12-27T02:54"), false);
  assert.equal(validateDueAtRequest("2026-12-26T18:55:00.000Z", "2026-12-27T02:54"), false);
  assert.equal(validateDueAtRequest(null, "2026-12-27T02:54"), false);

  assert.equal(matchesTaipeiDisplay("要求回覆時間 2026年12月27日 凌晨2:54:00", "2026-12-27T02:54"), true);
  assert.equal(matchesTaipeiDisplay("要求回覆 2026年12月27日 下午2:05:00", "2026-12-27T14:05"), true);
  assert.equal(matchesTaipeiDisplay("要求回覆 2026年12月27日 上午12:05:00", "2026-12-27T00:05"), true);
  assert.equal(matchesTaipeiDisplay("要求回覆 2026年12月27日 中午12:05:00", "2026-12-27T12:05"), true);
  assert.equal(matchesTaipeiDisplay("要求回覆 2026-12-26T18:54:00.000Z", "2026-12-27T02:54"), false);
  assert.equal(matchesTaipeiDisplay("要求回覆 2026年12月27日 下午2:54:00", "2026-12-27T02:54"), false);
  assert.equal(matchesTaipeiDisplay("要求回覆時間 未提供", "2026-12-27T02:54"), false);
});

test("S05.2.awaiting_source rejects passed record with +08:00 due_at instead of UTC Z", () => {
  const offsetBundle = makeBundle("full", items => {
    const awaiting = items.find(i => i.id === "S05.2.awaiting_source");
    awaiting.assertions = awaiting.assertions.map(a =>
      a.source === "api" && a.actual === "2026-12-26T18:54:00.000Z"
        ? { ...a, actual: "2026-12-27T02:54:00+08:00" }
        : a,
    );
  });
  assert.ok(validateEvidenceBundle(offsetBundle, "full").some(e => e.includes("UTC Z due_at")));
  const { dir, receiptSha } = writeEvidenceDir(offsetBundle);
  try {
    const res = runPyVerify(dir, receiptSha, "full");
    assert.notEqual(res.code, 0);
    assert.match(res.stderr, /UTC Z due_at/);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("S05.2.source_withdrawn rejects missing/invalid synthetic trigger, manual decline, and missing closure HTTP", () => {
  const makeWithdrawnBundle = mutator => makeBundle("full", items => {
    const target = items.find(i => i.id === "S05.2.source_withdrawn");
    mutator(target);
  });

  const cases = [
    ["missing trigger", i => { i.synthetic_source_trigger = null; }, /requires synthetic_source_trigger/],
    ["wrong mechanism", i => { i.synthetic_source_trigger.mechanism = "direct_db_write"; }, /mechanism must be/],
    ["wrong state", i => { i.synthetic_source_trigger.state = "declined"; }, /state must be withdrawn/],
    ["mismatched event_id", i => { i.synthetic_source_trigger.event_id = "00000000-0000-4000-8000-999999999998"; }, /event_id must match/],
    ["non-UTC source_time", i => { i.synthetic_source_trigger.source_time = "2026-12-25T23:00:00+08:00"; }, /UTC Z/],
    ["manual decline interaction", i => { i.ui_interactions.push({ type: "select", target: "combobox:選擇操作=decline" }); }, /manual decline cannot substitute/],
    ["missing formal closure HTTP", i => { i.http_responses = [{ method: "GET", path: "/api/v1/decision-cases/1", status: 200 }]; }, /formal closure HTTP evidence/],
  ];

  for (const [label, mutate, re] of cases) {
    const bundle = makeWithdrawnBundle(mutate);
    const jsErrors = validateEvidenceBundle(bundle, "full");
    assert.ok(jsErrors.some(e => re.test(e)), `JS should reject ${label}, got: ${jsErrors.join("; ")}`);
    const { dir, receiptSha } = writeEvidenceDir(bundle);
    try {
      const pyRes = runPyVerify(dir, receiptSha, "full");
      assert.notEqual(pyRes.code, 0, `Python should reject ${label}`);
      assert.match(pyRes.stderr, re, `Python stderr mismatch for ${label}`);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

test("S05.2.awaiting_source failed with POST 422 fails strict verify and passes integrity-only verify", () => {
  const bundle = makeBundle("full", items => {
    const awaiting = items.find(i => i.id === "S05.2.awaiting_source");
    awaiting.status = "failed";
    awaiting.defect_classification = "product";
    awaiting.first_failure_assertion = "request_evidence UI submit rejected (422 DECISION_SCHEMA_INVALID due_at)";
    awaiting.http_responses = [
      { method: "POST", path: "/api/v1/decision-events", status: 202 },
      { method: "POST", path: "/api/v1/decision-cases/1/actions", status: 422, if_match: '"2"' },
    ];
    awaiting.assertions.push({
      source: "api",
      description: "request_evidence returns 200",
      expected: "200",
      actual: "422",
      passed: false,
    });
  });
  assert.deepEqual(validateEvidenceBundle(bundle, "full"), []);
  const { dir, receiptSha } = writeEvidenceDir(bundle);
  try {
    const strictRes = runPyVerify(dir, receiptSha, "full");
    assert.notEqual(strictRes.code, 0);
    assert.match(strictRes.stderr, /1 failed item/);
    const integrityRes = runPyVerify(dir, receiptSha, "full", { allowFailures: true });
    assert.equal(integrityRes.code, 0, integrityRes.stderr);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("_serve apply_withdrawn_condition and process_source_notice_file enforce exact scope", () => {
  const apiSrc = resolve(HERE, "../../apps/api/src");
  const script = `
import json, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])

import run_decision as rd

class FakeAuthority:
    def __init__(self):
        self.records = {"keep": "unchanged"}
        self.conditions = {}

auth = FakeAuthority()
now = datetime(2026, 12, 25, 16, 0, 0, tzinfo=timezone.utc)
good_req = {
    "tenant_id": rd.EXPECTED_TENANT_ID,
    "portfolio": {
        "kind": "model",
        "portfolio_ref": "MODEL-SYN-01",
        "owner_ref": "INVESTMENT-COMPANY-SYN",
        "agent_ref": "AGENT-SYN-MODEL",
        "pool_ref": "POOL-SYN-01",
    },
    "event_id": "11111111-1111-4111-8111-111111111111",
    "event_version": 1,
    "state": "withdrawn",
    "source_version": 2,
}

with tempfile.TemporaryDirectory() as tmp:
    tdir = Path(tmp)
    trig = tdir / "withdraw-request.json"
    ack = tdir / "withdraw-ack.json"

    # Negative cases: must leave conditions empty and ack ok=False
    bad_cases = [
        {**good_req, "tenant_id": "00000000-0000-4000-8000-000000000000"},
        {**good_req, "state": "expired"},
        {**good_req, "portfolio": {"kind": "model"}},
    ]
    for bad in bad_cases:
        try:
            rd.apply_withdrawn_condition(auth, bad, now=now)
            raise AssertionError("expected ValueError for bad request")
        except ValueError:
            pass
        trig.write_text(json.dumps(bad), encoding="utf-8")
        assert rd.process_source_notice_file(auth, trig, ack) is True
        assert not trig.exists()
        ack_data = json.loads(ack.read_text(encoding="utf-8"))
        assert ack_data["ok"] is False
        assert auth.conditions == {}

    # Positive case
    trig.write_text(json.dumps(good_req), encoding="utf-8")
    assert rd.process_source_notice_file(auth, trig, ack) is True
    assert not trig.exists()
    ack_data = json.loads(ack.read_text(encoding="utf-8"))
    assert ack_data["ok"] is True
    assert ack_data["state"] == "withdrawn"
    assert ack_data["source_version"] == 2
    assert ack_data["source_time"].endswith("Z")
    assert auth.records == {"keep": "unchanged"}
    assert len(auth.conditions) == 1
    cond = next(iter(auth.conditions.values()))
    assert cond.state == "withdrawn"
    assert cond.version == 2
    assert cond.source_time <= datetime.now(timezone.utc)
    assert cond.key.event_id == good_req["event_id"]
    print("OK")
`;
  const out = execFileSync("python3", ["-B", "-c", script, apiSrc, HERE], { encoding: "utf8" }).trim();
  assert.equal(out, "OK");
});
